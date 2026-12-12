"""Міграція ef6efb3a4e32: створення таблиці audit_log.

Тест працює на окремій тимчасовій базі (prostock_audit_migration), яку сам створює
і видаляє, тому тестову БД і дані розробки не чіпає. Для цього користувач БД
повинен мати право CREATEDB (у docker-compose це суперкористувач).

Перевіряємо: єдину голову міграцій, upgrade з порожньої бази до head, структуру
таблиці, збіг із моделлю AuditLog, роботу downgrade/upgrade туди й назад.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import asyncpg
import pytest
import pytest_asyncio
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect

from app.core.config import settings
from app.core.db import Base
from app.core.enums import AuditEntityType, AuditEventType

BACKEND_DIR = Path(__file__).resolve().parents[1]
REVISION = "ef6efb3a4e32"
PARENT_REVISION = "f3a4b5c6d7e8"
MIGRATION_DB = "prostock_audit_migration"


def _connect_kwargs(database: str) -> dict:
    return dict(
        user=settings.DB_USER,
        password=settings.DB_PASSWORD.get_secret_value(),
        host=settings.DB_HOST,
        port=int(settings.DB_PORT),
        database=database,
    )


def _sync_url() -> str:
    return (
        f"postgresql+psycopg2://{settings.DB_USER}:{settings.DB_PASSWORD.get_secret_value()}"
        f"@{settings.DB_HOST}:{settings.DB_PORT}/{MIGRATION_DB}"
    )


def alembic(*args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "DB_NAME": MIGRATION_DB}
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND_DIR, env=env, capture_output=True, text=True, timeout=300,
    )


def _table_names() -> set[str]:
    try:
        engine = create_engine(_sync_url())
    except ModuleNotFoundError:
        pytest.skip("psycopg2 не встановлено - структуру таблиці перевірити нічим")
    with engine.connect() as connection:
        return set(inspect(connection).get_table_names())


@pytest_asyncio.fixture(scope="module", loop_scope="session")
async def migrated_db():
    """Порожня база, доведена міграціями до head."""
    admin = await asyncpg.connect(**_connect_kwargs("postgres"))
    try:
        await admin.execute(f'DROP DATABASE IF EXISTS "{MIGRATION_DB}" WITH (FORCE)')
        await admin.execute(f'CREATE DATABASE "{MIGRATION_DB}"')
    finally:
        await admin.close()

    result = alembic("upgrade", "head")
    assert result.returncode == 0, result.stderr[-2000:]
    yield

    admin = await asyncpg.connect(**_connect_kwargs("postgres"))
    try:
        await admin.execute(f'DROP DATABASE IF EXISTS "{MIGRATION_DB}" WITH (FORCE)')
    finally:
        await admin.close()


@pytest.fixture
def inspector(migrated_db):
    pytest.importorskip("psycopg2")
    engine = create_engine(_sync_url())
    with engine.connect() as connection:
        yield inspect(connection)
    engine.dispose()


# ---------------------------------------------------------------------------
# Ланцюжок міграцій
# ---------------------------------------------------------------------------

def test_migration_history_has_single_head_and_expected_parent():
    script = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini")))

    heads = script.get_heads()
    assert len(heads) == 1, f"очікувалась одна голова, отримано {heads}"
    ancestors = {rev.revision for rev in script.iterate_revisions(heads[0], "base")}
    assert REVISION in ancestors, f"{REVISION} не входить в історію голови {heads[0]}"
    assert script.get_revision(REVISION).down_revision == PARENT_REVISION


# ---------------------------------------------------------------------------
# Структура після upgrade
# ---------------------------------------------------------------------------

async def test_upgrade_creates_audit_log_table(inspector):
    assert "audit_log" in inspector.get_table_names()


async def test_columns_types_and_nullability(inspector):
    columns = {c["name"]: c for c in inspector.get_columns("audit_log")}

    assert set(columns) == {
        "audit_log_id", "user_id", "action", "entity_type", "entity_id",
        "details", "ip_address", "user_agent", "created_at",
    }
    assert columns["audit_log_id"]["nullable"] is False
    assert columns["action"]["nullable"] is False
    assert columns["created_at"]["nullable"] is False
    for name in ("user_id", "entity_type", "entity_id", "details", "ip_address", "user_agent"):
        assert columns[name]["nullable"] is True, name

    assert type(columns["details"]["type"]).__name__ == "JSONB"
    assert columns["ip_address"]["type"].length == 45
    assert columns["user_agent"]["type"].length == 255
    assert "now()" in str(columns["created_at"]["default"]).lower()
    assert columns["created_at"]["type"].timezone is True


async def test_action_and_entity_columns_fit_every_enum_value(inspector):
    columns = {c["name"]: c for c in inspector.get_columns("audit_log")}

    assert columns["action"]["type"].length >= max(len(e.name) for e in AuditEventType)
    assert columns["entity_type"]["type"].length >= max(len(e.name) for e in AuditEntityType)


async def test_primary_key_and_foreign_key(inspector):
    assert inspector.get_pk_constraint("audit_log")["constrained_columns"] == ["audit_log_id"]

    fks = inspector.get_foreign_keys("audit_log")
    assert len(fks) == 1
    assert fks[0]["constrained_columns"] == ["user_id"]
    assert fks[0]["referred_table"] == "user"
    assert fks[0]["referred_columns"] == ["user_id"]
    assert fks[0]["options"].get("ondelete") == "SET NULL"


async def test_indexes_are_created(inspector):
    indexes = {i["name"]: i["column_names"] for i in inspector.get_indexes("audit_log")}

    assert indexes["ix_audit_log_user_id"] == ["user_id"]
    assert indexes["ix_audit_log_entity"] == ["entity_type", "entity_id"]
    assert indexes["ix_audit_log_user_created"][0] == "user_id"
    assert indexes["ix_audit_log_created_at_action"][-1] == "action"


async def test_model_and_migration_have_no_drift(migrated_db):
    pytest.importorskip("psycopg2")
    engine = create_engine(_sync_url())
    try:
        with engine.connect() as connection:
            context = MigrationContext.configure(connection, opts={"compare_type": True})
            diffs = compare_metadata(context, Base.metadata)
    finally:
        engine.dispose()

    audit_diffs = [d for d in diffs if "audit_log" in repr(d)]
    assert audit_diffs == [], audit_diffs


# ---------------------------------------------------------------------------
# downgrade / upgrade
# ---------------------------------------------------------------------------

async def test_downgrade_removes_table_and_upgrade_restores_it(migrated_db):
    pytest.importorskip("psycopg2")

    down = alembic("downgrade", PARENT_REVISION)
    assert down.returncode == 0, down.stderr[-2000:]
    assert "audit_log" not in _table_names()

    up = alembic("upgrade", "head")
    assert up.returncode == 0, up.stderr[-2000:]
    assert "audit_log" in _table_names()


async def test_upgrade_is_idempotent_at_head(migrated_db):
    again = alembic("upgrade", "head")

    assert again.returncode == 0, again.stderr[-2000:]
    head = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini"))).get_current_head()
    assert alembic("current").stdout.count(head) == 1
