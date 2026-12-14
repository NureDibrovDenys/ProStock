"""Зміна власного пароля: POST /api/v1/auth/change-password.

Доповнює test_auth.py (там базові сценарії). Тут:
- неправильний поточний пароль: нічого не змінюється, сесії живі, спроби лічаться;
- складність нового пароля: межі (8 символів, 72 байти), кирилиця, пробіли;
- валідація тіла запиту;
- вхід зі старим і новим паролем (також після кількох змін поспіль);
- завершення всіх інших сесій (access і refresh), інші користувачі не зачіпаються;
- заборона змінювати власний пароль через PATCH /users/{id} для всіх ролей;
- скидання пароля адміністратором теж анулює сесії користувача;
- контракт відповіді, заголовки, аудит, паралельні запити.
"""
from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, update

from app.core.db import async_session_maker
from app.core.enums import AuditEventType, UserStatus
from app.core.password_policy import validate_password_strength
from app.logs.models import AuditLog
from app.main import app
from app.routers.auth import account_lockout_limiter
from app.users.models import RefreshToken, User
from app.utils.rate_limit import login_rate_limiter
from app.utils.security import verify_password
from tests.utils import ADMIN, API, auth, login

CHANGE = f"{API}/auth/change-password"
OLD = "OldPassword123"
NEW = "NewPassword456"


@pytest.fixture(autouse=True)
def reset_limiters():
    for limiter in (login_rate_limiter, account_lockout_limiter):
        limiter._attempts.clear()
    yield
    for limiter in (login_rate_limiter, account_lockout_limiter):
        limiter._attempts.clear()


# ---------------------------------------------------------------------------
# Допоміжні функції
# ---------------------------------------------------------------------------

async def _create_user(client: AsyncClient, role: str = "administrator") -> dict:
    admin_token = await login(client, ADMIN)
    email = f"pw-{uuid4().hex[:12]}@prostock.com"
    payload = {
        "user_email": email, "first_name": "Password", "last_name": "Tester",
        "password": OLD, "role": role, "status": "active",
    }
    if role == "storekeeper":
        payload["warehouse_id"] = 1
    response = await client.post(f"{API}/users", headers=auth(admin_token), json=payload)
    assert response.status_code == 201, response.text
    return {"id": response.json()["user_id"], "email": email, "password": OLD}


def _other_device() -> AsyncClient:
    """Окремий клієнт із власним cookie-jar - це «інший пристрій»."""
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _login(client: AsyncClient, email: str, password: str):
    return await client.post(f"{API}/auth/login", json={"email": email, "password": password})


async def _change(client: AsyncClient, token: str, current: str, new: str):
    return await client.post(CHANGE, headers=auth(token), json={"current_password": current, "new_password": new})


def _all_keys(node) -> set[str]:
    if isinstance(node, dict):
        return set(node) | {k for value in node.values() for k in _all_keys(value)}
    if isinstance(node, list):
        return {k for value in node for k in _all_keys(value)}
    return set()


async def _active_refresh_tokens(user_id: int) -> int:
    async with async_session_maker() as session:
        return await session.scalar(
            select(func.count()).select_from(RefreshToken).where(
                RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None),
            )
        )


async def _password_changed_events(user_id: int) -> int:
    async with async_session_maker() as session:
        return await session.scalar(
            select(func.count()).select_from(AuditLog).where(
                AuditLog.action == AuditEventType.PASSWORD_CHANGED, AuditLog.entity_id == user_id,
            )
        )


async def _assert_password_unchanged(client: AsyncClient, user: dict, token: str, tokens_before: int):
    """Пароль, сесії та аудит після відхиленої зміни лишились як були."""
    assert (await client.get(f"{API}/auth/me", headers=auth(token))).status_code == 200
    assert (await _login(client, user["email"], user["password"])).status_code == 200
    assert await _active_refresh_tokens(user["id"]) >= tokens_before    # нічого не відкликано
    assert await _password_changed_events(user["id"]) == 0


# ---------------------------------------------------------------------------
# Неправильний поточний пароль
# ---------------------------------------------------------------------------

async def test_wrong_current_password_changes_nothing(client: AsyncClient):
    user = await _create_user(client)
    token = await login(client, (user["email"], OLD))
    tokens = await _active_refresh_tokens(user["id"])

    response = await _change(client, token, "WrongPassword123", NEW)

    assert response.status_code == 400
    assert response.json()["detail"] == "Неправильний поточний пароль"
    await _assert_password_unchanged(client, user, token, tokens)
    async with _other_device() as device:
        assert (await _login(device, user["email"], NEW)).status_code == 401


async def test_wrong_current_password_is_reported_before_new_password_problems(client: AsyncClient):
    user = await _create_user(client)
    token = await login(client, (user["email"], OLD))

    weak = await _change(client, token, "WrongPassword123", "weak")
    same_as_wrong = await _change(client, token, "WrongPassword123", "WrongPassword123")

    assert weak.status_code == 400 and same_as_wrong.status_code == 400


@pytest.mark.parametrize("current", ["", " ", OLD.lower(), OLD + " ", " " + OLD])
async def test_current_password_must_match_exactly(client: AsyncClient, current: str):
    user = await _create_user(client)
    token = await login(client, (user["email"], OLD))

    response = await _change(client, token, current, NEW)

    assert response.status_code in (400, 422)
    assert (await _login(client, user["email"], OLD)).status_code == 200


async def test_failed_attempts_are_rate_limited_per_user(client: AsyncClient, monkeypatch):
    victim = await _create_user(client)
    bystander = await _create_user(client)
    victim_token = await login(client, (victim["email"], OLD))
    async with _other_device() as device:
        bystander_token = await login(device, (bystander["email"], OLD))
        monkeypatch.setattr(login_rate_limiter, "max_attempts", 3)

        for _ in range(3):
            assert (await _change(client, victim_token, "WrongPassword123", NEW)).status_code == 400
        blocked = await _change(client, victim_token, OLD, NEW)       # навіть правильний пароль
        other_user = await _change(device, bystander_token, OLD, NEW)

        assert blocked.status_code == 429 and int(blocked.headers["retry-after"]) > 0
        assert other_user.status_code == 200, "ліміт діє для кожного користувача окремо"
    assert (await _login(client, victim["email"], OLD)).status_code == 200, "вхід лімітом зміни пароля не блокується"


async def test_successful_change_resets_failure_counter(client: AsyncClient, monkeypatch):
    user = await _create_user(client)
    token = await login(client, (user["email"], OLD))
    monkeypatch.setattr(login_rate_limiter, "max_attempts", 3)
    for _ in range(2):
        await _change(client, token, "WrongPassword123", NEW)

    ok = await _change(client, token, OLD, NEW)
    assert ok.status_code == 200
    new_token = ok.json()["access_token"]

    for _ in range(2):
        assert (await _change(client, new_token, "WrongPassword123", "Another789pass")).status_code == 400


# ---------------------------------------------------------------------------
# Складність нового пароля
# ---------------------------------------------------------------------------

WEAK_PASSWORDS = {
    "7 символів": "Abcde1x",
    "без цифри": "Abcdefgh",
    "без великої": "abcdefg1",
    "без малої": "ABCDEFG1",
    "лише цифри": "12345678",
    "лише пробіли": " " * 12,
    "кирилиця без цифри": "Парольбезцифри",
    "кирилиця без великої": "парольбез1",
    "73 байти ASCII": "Aa1" + "x" * 70,
    "37 кириличних літер (74 байти)": "Аб1" + "в" * 34,
    "понад 128 символів": "Aa1" + "x" * 130,
    "7 символів, з емодзі": "😀😀😀😀Aa1",
}


@pytest.mark.parametrize("new_password", list(WEAK_PASSWORDS.values()), ids=list(WEAK_PASSWORDS))
async def test_weak_new_password_is_rejected_without_side_effects(client: AsyncClient, new_password: str):
    user = await _create_user(client)
    token = await login(client, (user["email"], OLD))
    tokens = await _active_refresh_tokens(user["id"])

    response = await _change(client, token, OLD, new_password)

    assert response.status_code == 422, response.text
    assert isinstance(response.json()["detail"], str) and response.json()["detail"]
    await _assert_password_unchanged(client, user, token, tokens)
    async with _other_device() as device:
        assert (await _login(device, user["email"], new_password)).status_code in (401, 422)


@pytest.mark.parametrize(
    "new_password",
    [
        "Abcdef1x",                       # рівно 8 символів
        "Aa1" + "x" * 69,                 # рівно 72 байти
        "Аб1" + "в" * 33,                 # кирилиця, 71 байт
        "Пароль123",                      # кирилиця: велика, мала, цифра
        "Pass word 1!",                   # пробіли та спецсимволи
        " Abcdef12",                      # ведучий пробіл не обрізається
        "Abcdef12 ",
    ],
    ids=["8-chars", "72-bytes", "cyrillic-71-bytes", "cyrillic", "spaces-symbols", "leading-space", "trailing-space"],
)
async def test_valid_new_password_works_exactly_as_typed(client: AsyncClient, new_password: str):
    user = await _create_user(client)
    token = await login(client, (user["email"], OLD))

    response = await _change(client, token, OLD, new_password)

    assert response.status_code == 200, response.text
    async with _other_device() as device:
        assert (await _login(device, user["email"], new_password)).status_code == 200
        assert (await _login(device, user["email"], new_password.strip())).status_code == (
            200 if new_password == new_password.strip() else 401
        )
        assert (await _login(device, user["email"], OLD)).status_code == 401


async def test_new_password_equal_to_current_is_rejected_without_side_effects(client: AsyncClient):
    user = await _create_user(client)
    token = await login(client, (user["email"], OLD))
    tokens = await _active_refresh_tokens(user["id"])

    response = await _change(client, token, OLD, OLD)

    assert response.status_code == 400
    await _assert_password_unchanged(client, user, token, tokens)


@pytest.mark.parametrize("new_password", ["Aa1bcdef", "Пароль123", "Abcdef1x", "Aa1" + "x" * 69, "aaaaaaaa", "Ab1", "", "A" * 80])
def test_policy_function_matches_endpoint_contract(new_password: str):
    """Правила в password_policy - єдине джерело для /users і /auth/change-password."""
    try:
        validate_password_strength(new_password)
        valid = True
    except ValueError:
        valid = False
    assert valid == (
        8 <= len(new_password) <= 128
        and len(new_password.encode()) <= 72
        and any(c.isupper() for c in new_password)
        and any(c.islower() for c in new_password)
        and any(c.isdigit() for c in new_password)
    )


# ---------------------------------------------------------------------------
# Валідація тіла запиту й доступ
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "body",
    [
        {},
        {"current_password": OLD},
        {"new_password": NEW},
        {"current_password": None, "new_password": NEW},
        {"current_password": OLD, "new_password": None},
        {"current_password": 123456, "new_password": NEW},
        {"current_password": OLD, "new_password": NEW, "confirm_password": NEW},   # extra = forbid
    ],
    ids=["empty", "no-new", "no-current", "null-current", "null-new", "int-current", "extra-field"],
)
async def test_malformed_body_is_rejected(client: AsyncClient, body: dict):
    token = await login(client, ADMIN)

    response = await client.post(CHANGE, headers=auth(token), json=body)

    assert response.status_code == 422


async def test_requires_valid_authentication(client: AsyncClient):
    body = {"current_password": OLD, "new_password": NEW}

    assert (await client.post(CHANGE, json=body)).status_code == 401
    assert (await client.post(CHANGE, headers=auth("not.a.token"), json=body)).status_code == 401


async def test_blocked_user_cannot_change_password(client: AsyncClient):
    user = await _create_user(client)
    token = await login(client, (user["email"], OLD))
    async with async_session_maker() as session:
        await session.execute(update(User).where(User.id == user["id"]).values(status=UserStatus.BLOCKED))
        await session.commit()

    response = await _change(client, token, OLD, NEW)

    assert response.status_code in (401, 403)
    async with async_session_maker() as session:
        stored = await session.scalar(select(User.password_hash).where(User.id == user["id"]))
    assert verify_password(OLD, stored) and not verify_password(NEW, stored)


# ---------------------------------------------------------------------------
# Вхід зі старим і новим паролем
# ---------------------------------------------------------------------------

async def test_old_password_stops_working_and_new_password_starts(client: AsyncClient):
    user = await _create_user(client)
    token = await login(client, (user["email"], OLD))

    assert (await _change(client, token, OLD, NEW)).status_code == 200

    async with _other_device() as device:
        old = await _login(device, user["email"], OLD)
        new = await _login(device, user["email"], NEW)
        assert old.status_code == 401
        assert new.status_code == 200
        assert (await device.get(f"{API}/auth/me", headers=auth(new.json()["access_token"]))).json()["user_email"] == user["email"]


async def test_failed_login_with_old_password_is_audited(client: AsyncClient):
    user = await _create_user(client)
    token = await login(client, (user["email"], OLD))
    await _change(client, token, OLD, NEW)

    await _login(client, user["email"], OLD)

    async with async_session_maker() as session:
        row = (await session.scalars(
            select(AuditLog).where(AuditLog.action == AuditEventType.LOGIN_FAILED, AuditLog.entity_id == user["id"])
            .order_by(AuditLog.id.desc())
        )).first()
    assert row is not None and row.details["reason"] == "invalid_credentials"


async def test_consecutive_changes_each_invalidate_the_previous_password(client: AsyncClient):
    user = await _create_user(client)
    passwords = [OLD, "SecondPass111a", "ThirdPass222b"]
    token = await login(client, (user["email"], passwords[0]))

    for current, new in zip(passwords, passwords[1:]):
        response = await _change(client, token, current, new)
        assert response.status_code == 200, response.text
        token = response.json()["access_token"]

    async with _other_device() as device:
        assert (await _login(device, user["email"], passwords[0])).status_code == 401
        assert (await _login(device, user["email"], passwords[1])).status_code == 401
        assert (await _login(device, user["email"], passwords[2])).status_code == 200


async def test_password_is_stored_only_as_a_hash(client: AsyncClient):
    user = await _create_user(client)
    token = await login(client, (user["email"], OLD))
    async with async_session_maker() as session:
        before = await session.scalar(select(User.password_hash).where(User.id == user["id"]))

    await _change(client, token, OLD, NEW)

    async with async_session_maker() as session:
        after = await session.scalar(select(User.password_hash).where(User.id == user["id"]))
    assert after != before and NEW not in after
    assert verify_password(NEW, after) and not verify_password(OLD, after)


# ---------------------------------------------------------------------------
# Завершення інших сесій
# ---------------------------------------------------------------------------

async def test_all_other_sessions_are_terminated_and_only_current_survives(client: AsyncClient):
    user = await _create_user(client)
    token = await login(client, (user["email"], OLD))
    async with _other_device() as phone, _other_device() as tablet:
        phone_token = await login(phone, (user["email"], OLD))
        tablet_token = await login(tablet, (user["email"], OLD))
        assert await _active_refresh_tokens(user["id"]) >= 3

        response = await _change(client, token, OLD, NEW)

        assert response.status_code == 200, response.text
        for device, old_token in ((phone, phone_token), (tablet, tablet_token)):
            assert (await device.get(f"{API}/auth/me", headers=auth(old_token))).status_code == 401
            assert (await device.post(f"{API}/auth/refresh")).status_code == 401
    assert await _active_refresh_tokens(user["id"]) == 1, "лишається лише нова сесія"
    refreshed = await client.post(f"{API}/auth/refresh")
    assert refreshed.status_code == 200
    me = await client.get(f"{API}/auth/me", headers=auth(refreshed.json()["access_token"]))
    assert me.status_code == 200


async def test_token_used_for_the_change_is_replaced_by_a_new_one(client: AsyncClient):
    user = await _create_user(client)
    token = await login(client, (user["email"], OLD))

    response = await _change(client, token, OLD, NEW)

    new_token = response.json()["access_token"]
    assert new_token != token
    assert (await client.get(f"{API}/auth/me", headers=auth(token))).status_code == 401
    assert (await client.get(f"{API}/auth/me", headers=auth(new_token))).status_code == 200


async def test_other_users_sessions_are_not_affected(client: AsyncClient):
    user = await _create_user(client)
    neighbour = await _create_user(client)
    token = await login(client, (user["email"], OLD))
    async with _other_device() as device:
        neighbour_token = await login(device, (neighbour["email"], OLD))
        neighbour_tokens = await _active_refresh_tokens(neighbour["id"])

        await _change(client, token, OLD, NEW)

        assert (await device.get(f"{API}/auth/me", headers=auth(neighbour_token))).status_code == 200
        assert (await device.post(f"{API}/auth/refresh")).status_code == 200
    assert await _active_refresh_tokens(neighbour["id"]) >= neighbour_tokens


async def test_rejected_change_does_not_terminate_other_sessions(client: AsyncClient):
    user = await _create_user(client)
    token = await login(client, (user["email"], OLD))
    async with _other_device() as device:
        other_token = await login(device, (user["email"], OLD))

        await _change(client, token, "WrongPassword123", NEW)
        await _change(client, token, OLD, "weak")

        assert (await device.get(f"{API}/auth/me", headers=auth(other_token))).status_code == 200
        assert (await device.post(f"{API}/auth/refresh")).status_code == 200


async def test_admin_password_reset_also_terminates_user_sessions(client: AsyncClient):
    user = await _create_user(client, role="storekeeper")
    admin_token = await login(client, ADMIN)
    async with _other_device() as device:
        user_token = await login(device, (user["email"], OLD))

        reset = await client.patch(f"{API}/users/{user['id']}", headers=auth(admin_token), json={"password": "ResetByAdmin789"})

        assert reset.status_code == 200, reset.text
        assert (await device.get(f"{API}/auth/me", headers=auth(user_token))).status_code == 401
        assert (await device.post(f"{API}/auth/refresh")).status_code == 401
        assert (await _login(device, user["email"], OLD)).status_code == 401
        assert (await _login(device, user["email"], "ResetByAdmin789")).status_code == 200
    assert (await client.get(f"{API}/auth/me", headers=auth(admin_token))).status_code == 200


# ---------------------------------------------------------------------------
# PATCH /users/{id} не змінює власний пароль
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("role", ["administrator", "warehouse_manager", "storekeeper"])
async def test_own_password_cannot_be_changed_via_users_patch(client: AsyncClient, role: str):
    user = await _create_user(client, role=role)
    token = await login(client, (user["email"], OLD))

    response = await client.patch(f"{API}/users/{user['id']}", headers=auth(token), json={"password": NEW})

    assert response.status_code == 403
    if role == "administrator":      # менеджеру й комірнику відмовляє загальна перевірка прав
        assert "change-password" in response.json()["detail"]
    async with _other_device() as device:
        assert (await _login(device, user["email"], OLD)).status_code == 200
        assert (await _login(device, user["email"], NEW)).status_code == 401
    assert await _password_changed_events(user["id"]) == 0


async def test_users_patch_password_together_with_other_fields_is_also_forbidden(client: AsyncClient):
    user = await _create_user(client)
    token = await login(client, (user["email"], OLD))

    response = await client.patch(
        f"{API}/users/{user['id']}", headers=auth(token), json={"first_name": "Змінене", "password": NEW},
    )

    assert response.status_code == 403
    me = await client.get(f"{API}/auth/me", headers=auth(token))
    assert me.json()["first_name"] == "Password", "частково застосованих змін немає"


# ---------------------------------------------------------------------------
# Контракт відповіді, аудит, паралельність
# ---------------------------------------------------------------------------

async def test_response_contract_and_security_headers(client: AsyncClient):
    user = await _create_user(client, role="storekeeper")
    token = await login(client, (user["email"], OLD))

    response = await _change(client, token, OLD, NEW)

    assert response.status_code == 200
    body = response.json()
    assert {"access_token", "token_type", "expires_in", "user"} <= set(body)
    assert body["token_type"] == "bearer" and body["expires_in"] > 0
    assert body["user"]["user_email"] == user["email"] and body["user"]["role"] == "storekeeper"
    assert not any("password" in key or "hash" in key for key in _all_keys(body)), "секрети у відповідь не потрапляють"
    assert "no-store" in response.headers.get("cache-control", "")
    cookie = response.headers.get("set-cookie", "")
    assert "prostock_refresh=" in cookie and "httponly" in cookie.lower()


async def test_only_successful_change_is_audited(client: AsyncClient):
    user = await _create_user(client)
    token = await login(client, (user["email"], OLD))

    await _change(client, token, "WrongPassword123", NEW)
    await _change(client, token, OLD, "weak")
    await _change(client, token, OLD, OLD)
    assert await _password_changed_events(user["id"]) == 0

    assert (await _change(client, token, OLD, NEW)).status_code == 200
    assert await _password_changed_events(user["id"]) == 1


async def test_parallel_changes_with_same_current_password_apply_only_once(client: AsyncClient):
    user = await _create_user(client)
    token = await login(client, (user["email"], OLD))

    first, second = await asyncio.gather(
        _change(client, token, OLD, "ParallelOne111a"),
        _change(client, token, OLD, "ParallelTwo222b"),
    )

    # Другий запит: 400 (пароль уже змінено, «поточний» хибний) або 401 (старий токен
    # уже недійсний), залежно від того, хто першим зафіксував транзакцію.
    assert sorted([first.status_code, second.status_code])[0] == 200
    assert sorted([first.status_code, second.status_code])[1] in (400, 401)
    winner = "ParallelOne111a" if first.status_code == 200 else "ParallelTwo222b"
    loser = "ParallelTwo222b" if winner == "ParallelOne111a" else "ParallelOne111a"
    async with _other_device() as device:
        assert (await _login(device, user["email"], winner)).status_code == 200
        assert (await _login(device, user["email"], loser)).status_code == 401
    assert await _password_changed_events(user["id"]) == 1
