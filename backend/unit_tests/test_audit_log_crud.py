"""Системний журнал дій: модель, маскування даних, diff, метадані клієнта (без БД)."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy import BigInteger, DateTime, String
from sqlalchemy.dialects.postgresql import JSONB

import app.users.models  # noqa: F401  (реєстрація User для mapper-ів SQLAlchemy)
from app.core.enums import AuditEntityType, AuditEventType, RoleName
from app.core.rbac import ADMIN_ROLES, AUDIT_LOG_READ_ROLES, permissions_for
from app.logs import crud
from app.logs.models import AuditLog


def fake_request(headers: dict[str, str] | None = None, client_host: str | None = "10.0.0.5"):
    """Мінімальна заміна starlette.Request: потрібні лише headers і client."""
    return SimpleNamespace(
        headers={k.lower(): v for k, v in (headers or {}).items()},
        client=SimpleNamespace(host=client_host) if client_host else None,
    )


# ---------------------------------------------------------------------------
# Модель
# ---------------------------------------------------------------------------

def test_model_table_and_columns():
    table = AuditLog.__table__
    assert table.name == "audit_log"
    assert set(table.c.keys()) == {
        "audit_log_id", "user_id", "action", "entity_type", "entity_id",
        "details", "ip_address", "user_agent", "created_at",
    }
    assert isinstance(table.c.audit_log_id.type, BigInteger) and table.c.audit_log_id.primary_key
    assert isinstance(table.c.details.type, JSONB)
    assert isinstance(table.c.created_at.type, DateTime) and table.c.created_at.type.timezone
    assert table.c.ip_address.type.length == 45          # вміщує IPv6
    assert table.c.user_agent.type.length == 255
    assert isinstance(table.c.user_agent.type, String)


def test_model_nullability():
    cols = AuditLog.__table__.c
    assert cols.action.nullable is False
    assert cols.created_at.nullable is False
    assert cols.created_at.server_default is not None
    for name in ("user_id", "entity_type", "entity_id", "details", "ip_address", "user_agent"):
        assert cols[name].nullable is True, name


def test_user_fk_keeps_log_when_user_is_deleted():
    fk = next(iter(AuditLog.__table__.c.user_id.foreign_keys))
    assert fk.target_fullname == "user.user_id"
    assert fk.ondelete == "SET NULL"


def test_model_indexes():
    indexes = {index.name: [c.name for c in index.columns] for index in AuditLog.__table__.indexes}
    assert indexes["ix_audit_log_entity"] == ["entity_type", "entity_id"]
    assert indexes["ix_audit_log_user_created"] == ["user_id", "created_at"]
    assert indexes["ix_audit_log_created_at_action"] == ["created_at", "action"]
    assert "ix_audit_log_user_id" in indexes


def test_enum_columns_are_not_native_and_fit_column_length():
    """Імена enum-ів лягають у VARCHAR; довше за колонку значення зламало б запис."""
    for column, enum_cls in ((AuditLog.__table__.c.action, AuditEventType),
                             (AuditLog.__table__.c.entity_type, AuditEntityType)):
        assert column.type.native_enum is False
        assert column.type.length >= max(len(member.name) for member in enum_cls)


def test_repr_contains_identifying_fields():
    entry = AuditLog(id=5, action=AuditEventType.LOGIN_SUCCESS, user_id=3)
    text = repr(entry)
    assert "id=5" in text and "LOGIN_SUCCESS" in text and "user_id=3" in text


# ---------------------------------------------------------------------------
# Перелік подій із завдання
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "value",
    [
        "login_success", "login_failed", "account_blocked", "password_changed",
        "user_created", "user_updated", "user_deleted",
        "product_created", "product_updated", "product_deleted", "products_imported",
        "order_posted", "order_cancelled", "task_step_completed",
    ],
)
def test_required_event_types_exist(value):
    assert AuditEventType(value).value == value


def test_required_entity_types_exist():
    assert {e.value for e in AuditEntityType} >= {
        "user", "product", "inbound_order", "outbound_order", "warehouse_task_step",
    }


def test_event_values_are_unique_strings():
    values = [e.value for e in AuditEventType]
    assert len(values) == len(set(values))
    assert all(isinstance(v, str) for v in values)


# ---------------------------------------------------------------------------
# RBAC
# ---------------------------------------------------------------------------

def test_only_admin_roles_can_read_audit_log():
    assert AUDIT_LOG_READ_ROLES == ADMIN_ROLES
    assert RoleName.WAREHOUSE_MANAGER not in AUDIT_LOG_READ_ROLES
    assert RoleName.WORKER not in AUDIT_LOG_READ_ROLES
    assert RoleName.GUEST not in AUDIT_LOG_READ_ROLES
    assert RoleName.ROOT in AUDIT_LOG_READ_ROLES and RoleName.ADMIN in AUDIT_LOG_READ_ROLES


def test_permissions_payload_exposes_audit_log_read():
    assert permissions_for(RoleName.ROOT)["audit_log_read"] is True
    assert permissions_for(RoleName.ADMIN)["audit_log_read"] is True
    assert permissions_for(RoleName.WAREHOUSE_MANAGER)["audit_log_read"] is False
    assert permissions_for(RoleName.WORKER)["audit_log_read"] is False
    assert permissions_for(RoleName.GUEST)["audit_log_read"] is False


# ---------------------------------------------------------------------------
# Маскування чутливих даних
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "key",
    ["password", "Password", "NEW_PASSWORD", "current_password", "old_password",
     "password_hash", "token", "access_token", "refresh_token", "token_hash", "secret", "Authorization"],
)
def test_sensitive_keys_are_masked(key):
    assert crud._sanitize_details({key: "super-secret"}) == {key: "***REDACTED***"}


def test_masking_is_recursive_and_keeps_other_values():
    data = {
        "email": "a@b.c",
        "nested": {"password": "x", "level2": [{"token": "t", "sku": "S-1"}]},
        "count": 3,
    }
    result = crud._sanitize_details(data)
    assert result == {
        "email": "a@b.c",
        "nested": {"password": "***REDACTED***", "level2": [{"token": "***REDACTED***", "sku": "S-1"}]},
        "count": 3,
    }


def test_masking_does_not_mutate_input():
    data = {"password": "x", "inner": {"token": "y"}}
    crud._sanitize_details(data)
    assert data == {"password": "x", "inner": {"token": "y"}}


def test_excessive_depth_is_truncated():
    deep: dict = {}
    cursor = deep
    for _ in range(10):
        cursor["a"] = {}
        cursor = cursor["a"]

    result = crud._sanitize_details(deep)

    node, depth = result, 0
    while isinstance(node, dict):
        node = node["a"]
        depth += 1
    assert node == "[TRUNCATED]"
    assert depth <= 7


def test_long_lists_are_capped_at_100_items():
    assert len(crud._sanitize_details({"items": list(range(500))})["items"]) == 100


def test_tuples_become_lists_and_scalars_pass_through():
    assert crud._sanitize_details({"t": (1, 2)}) == {"t": [1, 2]}
    assert crud._sanitize_details(None) is None
    assert crud._sanitize_details("text") == "text"


# ---------------------------------------------------------------------------
# diff для оновлень
# ---------------------------------------------------------------------------

def test_build_diff_returns_only_changed_fields():
    diff = crud.build_diff(
        {"name": "A", "weight": "1", "unit": "pcs"},
        {"name": "B", "weight": "1", "unit": "pcs"},
    )
    assert diff == {"name": {"before": "A", "after": "B"}}


def test_build_diff_empty_when_nothing_changed():
    assert crud.build_diff({"a": 1, "b": None}, {"a": 1, "b": None}) == {}


def test_build_diff_handles_added_and_removed_keys():
    diff = crud.build_diff({"a": 1}, {"b": 2})
    assert diff == {"a": {"before": 1, "after": None}, "b": {"before": None, "after": 2}}


def test_build_diff_never_contains_secrets():
    diff = crud.build_diff({"password_hash": "old", "name": "A"}, {"password_hash": "new", "name": "A"})
    assert diff == {}


# ---------------------------------------------------------------------------
# Метадані клієнта
# ---------------------------------------------------------------------------

def test_no_request_gives_no_metadata():
    assert crud.extract_client_metadata(None) == (None, None)


def test_ip_falls_back_to_client_host():
    ip, ua = crud.extract_client_metadata(fake_request({"user-agent": "pytest"}))
    assert (ip, ua) == ("10.0.0.5", "pytest")


def test_forwarded_for_uses_first_valid_ip():
    request = fake_request({"x-forwarded-for": "203.0.113.7, 10.1.1.1"})
    assert crud.extract_client_metadata(request)[0] == "203.0.113.7"


def test_invalid_forwarded_for_is_ignored():
    request = fake_request({"x-forwarded-for": "<script>alert(1)</script>"})
    assert crud.extract_client_metadata(request)[0] == "10.0.0.5"


def test_ipv6_is_supported_and_fits_column():
    ip = crud.extract_client_metadata(fake_request({"x-forwarded-for": "2001:db8::ff00:42:8329"}))[0]
    assert ip == "2001:db8::ff00:42:8329"
    assert len(ip) <= 45


def test_user_agent_control_characters_are_stripped_and_length_limited():
    dirty = "Mozilla\x00/5.0\r\nX-Injected: 1\x1b[31m" + "a" * 400
    ua = crud.extract_client_metadata(fake_request({"user-agent": dirty}))[1]
    assert ua.isprintable()
    assert "\n" not in ua and "\r" not in ua and "\x00" not in ua
    assert len(ua) <= 255


def test_missing_client_and_headers_gives_empty_metadata():
    assert crud.extract_client_metadata(fake_request(client_host=None)) == (None, None)


def test_like_escape_neutralises_wildcards():
    assert crud._escape_like("50%_off\\") == "50\\%\\_off\\\\"


# ---------------------------------------------------------------------------
# create_audit_log
# ---------------------------------------------------------------------------

def fake_session():
    session = Mock()
    session.add = Mock()
    session.flush = AsyncMock()
    session.commit = AsyncMock()
    return session


@pytest.mark.asyncio
async def test_create_flushes_without_commit_by_default():
    session = fake_session()

    entry = await crud.create_audit_log(session, action=AuditEventType.LOGIN_SUCCESS, user_id=1)

    session.add.assert_called_once_with(entry)
    session.flush.assert_awaited_once()
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_create_commits_when_requested():
    session = fake_session()

    await crud.create_audit_log(session, action=AuditEventType.ORDER_POSTED, commit=True)

    session.commit.assert_awaited_once()
    session.flush.assert_not_awaited()


@pytest.mark.asyncio
async def test_create_populates_fields_masks_details_and_reads_request():
    session = fake_session()
    request = fake_request({"user-agent": "UA/1.0", "x-forwarded-for": "198.51.100.9"})

    entry = await crud.create_audit_log(
        session,
        action=AuditEventType.PASSWORD_CHANGED,
        user_id=7,
        entity_type=AuditEntityType.USER,
        entity_id=7,
        details={"email": "u@x.ua", "new_password": "Secret123"},
        request=request,
    )

    assert (entry.user_id, entry.entity_type, entry.entity_id) == (7, AuditEntityType.USER, 7)
    assert entry.details == {"email": "u@x.ua", "new_password": "***REDACTED***"}
    assert (entry.ip_address, entry.user_agent) == ("198.51.100.9", "UA/1.0")


@pytest.mark.asyncio
async def test_create_allows_anonymous_event_without_details():
    entry = await crud.create_audit_log(fake_session(), action=AuditEventType.LOGIN_FAILED)

    assert entry.user_id is None and entry.details is None
    assert entry.ip_address is None and entry.user_agent is None
