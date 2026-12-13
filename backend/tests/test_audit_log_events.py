"""Автоматичний запис подій у системний журнал (AuditLog).

Покрито події із завдання: вхід, невдалий вхід і блокування облікового запису,
зміна пароля, створення/зміна/видалення користувачів і товарів, імпорт товарів,
проведення та скасування накладних, виконання кроків завдання комірника.

Кожен тест робить дію через API та читає нові рядки audit_log напряму з БД
(id більший за позначку, зроблену перед дією), тож тести не залежать один від одного.
"""
from __future__ import annotations

import json
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update

from app.core.db import async_session_maker
from app.core.enums import AuditEntityType, AuditEventType, UserStatus
from app.logs.models import AuditLog
from app.users.models import User
from app.utils.rate_limit import login_rate_limiter
from app.routers.auth import ACCOUNT_LOCKOUT_ATTEMPTS, account_lockout_limiter
from tests.utils import (
    ADMIN,
    API,
    MANAGER,
    auth,
    create_category,
    create_product,
    create_recipient,
    create_supplier,
    create_warehouse_with_shelves,
    login,
    post_and_put_away,
    put_away_task,
    unique,
)

E = AuditEventType
T = AuditEntityType
INBOUND = f"{API}/inbound-orders"
OUTBOUND = f"{API}/outbound-orders"
SHELVES = [
    {"code": "A-1", "width": "2", "length": "1", "height": "1", "max_weight": "500"},
    {"code": "A-2", "width": "2", "length": "1", "height": "1", "max_weight": "500"},
]
PASSWORD = "Tester12345"


@pytest.fixture(autouse=True)
def reset_login_limiters():
    """Лічильники невдалих входів - глобальні й живуть між тестами; id користувачів повторюються."""
    account_lockout_limiter._attempts.clear()
    login_rate_limiter._attempts.clear()
    yield
    account_lockout_limiter._attempts.clear()
    login_rate_limiter._attempts.clear()


# ---------------------------------------------------------------------------
# Допоміжні функції
# ---------------------------------------------------------------------------

async def _mark() -> int:
    async with async_session_maker() as session:
        return await session.scalar(select(AuditLog.id).order_by(AuditLog.id.desc()).limit(1)) or 0


async def _logs(mark: int, action: E | None = None, **equals) -> list[AuditLog]:
    stmt = select(AuditLog).where(AuditLog.id > mark).order_by(AuditLog.id)
    if action is not None:
        stmt = stmt.where(AuditLog.action == action)
    for column, value in equals.items():
        stmt = stmt.where(getattr(AuditLog, column) == value)
    async with async_session_maker() as session:
        return list((await session.scalars(stmt)).all())


async def _single(mark: int, action: E, **equals) -> AuditLog:
    rows = await _logs(mark, action, **equals)
    assert len(rows) == 1, f"очікувався 1 запис {action.value}, знайдено {len(rows)}"
    return rows[0]


def _dump(rows: list[AuditLog]) -> str:
    return json.dumps(
        [{"action": r.action.value, "details": r.details, "ua": r.user_agent} for r in rows],
        ensure_ascii=False,
    )


async def _set_status(user_id: int, status: UserStatus) -> None:
    async with async_session_maker() as session:
        await session.execute(update(User).where(User.id == user_id).values(status=status))
        await session.commit()


def _user_payload(**overrides) -> dict:
    payload = {
        "first_name": "Тест",
        "last_name": "Тестовий",
        "user_email": f"{unique('audit')}@prostock.ua",
        "password": PASSWORD,
        "role": "storekeeper",
        "warehouse_id": 1,
    }
    payload.update(overrides)
    return payload


async def _new_user(client: AsyncClient, admin_token: str, **overrides) -> dict:
    payload = _user_payload(**overrides)
    response = await client.post(f"{API}/users", headers=auth(admin_token), json=payload)
    assert response.status_code == 201, response.text
    return {"id": response.json()["user_id"], "email": payload["user_email"], "password": payload["password"]}


async def _admin(client: AsyncClient) -> tuple[str, int]:
    response = await client.post(f"{API}/auth/login", json={"email": ADMIN[0], "password": ADMIN[1]})
    assert response.status_code == 200, response.text
    return response.json()["access_token"], response.json()["user"]["user_id"]


async def _bad_login(client: AsyncClient, email: str, password: str = "WrongPass123"):
    return await client.post(f"{API}/auth/login", json={"email": email, "password": password})


# ---------------------------------------------------------------------------
# Вхід
# ---------------------------------------------------------------------------

async def test_successful_login_is_logged_with_client_metadata(client: AsyncClient):
    token, _ = await _admin(client)
    user = await _new_user(client, token)
    mark = await _mark()

    response = await client.post(
        f"{API}/auth/login",
        json={"email": user["email"], "password": user["password"]},
        headers={"User-Agent": "AuditTest/1.0", "X-Forwarded-For": "203.0.113.7"},
    )

    assert response.status_code == 200
    row = await _single(mark, E.LOGIN_SUCCESS)
    assert (row.user_id, row.entity_type, row.entity_id) == (user["id"], T.USER, user["id"])
    assert row.details == {"email": user["email"], "role": "storekeeper"}
    assert row.ip_address == "203.0.113.7"
    assert row.user_agent == "AuditTest/1.0"
    assert row.created_at is not None
    assert user["password"] not in _dump([row])


async def test_successful_login_without_proxy_header_records_client_address(client: AsyncClient):
    mark = await _mark()

    await client.post(f"{API}/auth/login", json={"email": ADMIN[0], "password": ADMIN[1]})

    row = (await _logs(mark, E.LOGIN_SUCCESS))[-1]
    assert row.ip_address, "IP-адреса клієнта має бути записана"


async def test_login_success_does_not_create_failure_records(client: AsyncClient):
    mark = await _mark()

    await _admin(client)

    assert await _logs(mark, E.LOGIN_FAILED) == []
    assert await _logs(mark, E.ACCOUNT_BLOCKED) == []


async def test_failed_login_with_wrong_password_is_logged_without_password(client: AsyncClient):
    token, _ = await _admin(client)
    user = await _new_user(client, token)
    mark = await _mark()

    response = await _bad_login(client, user["email"], "TopSecretWrong1")

    assert response.status_code == 401
    row = await _single(mark, E.LOGIN_FAILED)
    assert (row.user_id, row.entity_type, row.entity_id) == (user["id"], T.USER, user["id"])
    assert row.details == {"email": user["email"], "reason": "invalid_credentials"}
    assert "TopSecretWrong1" not in _dump([row])


async def test_failed_login_for_unknown_email_is_logged_without_user(client: AsyncClient):
    mark = await _mark()
    email = f"{unique('ghost')}@prostock.ua"

    response = await _bad_login(client, email)

    assert response.status_code == 401
    row = await _single(mark, E.LOGIN_FAILED)
    assert row.user_id is None and row.entity_type is None and row.entity_id is None
    assert row.details == {"email": email, "reason": "user_not_found"}


@pytest.mark.parametrize("status", [UserStatus.BLOCKED, UserStatus.INACTIVE])
async def test_login_of_non_active_user_is_rejected_and_logged(client: AsyncClient, status: UserStatus):
    token, _ = await _admin(client)
    user = await _new_user(client, token)
    await _set_status(user["id"], status)
    mark = await _mark()

    response = await _bad_login(client, user["email"], user["password"])   # пароль правильний

    assert response.status_code == 403
    row = await _single(mark, E.LOGIN_FAILED)
    assert row.user_id == user["id"]
    assert row.details["reason"] == f"status_{status.value}"
    assert await _logs(mark, E.LOGIN_SUCCESS) == []


# ---------------------------------------------------------------------------
# Блокування облікового запису
# ---------------------------------------------------------------------------

async def test_account_is_blocked_after_max_failed_attempts_and_event_is_logged(client: AsyncClient):
    token, _ = await _admin(client)
    user = await _new_user(client, token)
    mark = await _mark()

    statuses = [(await _bad_login(client, user["email"])).status_code for _ in range(ACCOUNT_LOCKOUT_ATTEMPTS)]

    assert statuses == [401] * ACCOUNT_LOCKOUT_ATTEMPTS
    failed = await _logs(mark, E.LOGIN_FAILED)
    blocked = await _single(mark, E.ACCOUNT_BLOCKED)
    assert len(failed) == ACCOUNT_LOCKOUT_ATTEMPTS
    assert (blocked.user_id, blocked.entity_type, blocked.entity_id) == (user["id"], T.USER, user["id"])
    assert blocked.details == {
        "email": user["email"],
        "reason": "max_failed_login_attempts_exceeded",
        "max_attempts": ACCOUNT_LOCKOUT_ATTEMPTS,
    }
    assert blocked.id > max(row.id for row in failed), "блокування записується після останньої невдалої спроби"
    async with async_session_maker() as session:
        assert (await session.get(User, user["id"])).status == UserStatus.BLOCKED


async def test_blocked_account_cannot_login_with_correct_password_and_attempt_is_logged(client: AsyncClient):
    token, _ = await _admin(client)
    user = await _new_user(client, token)
    for _ in range(ACCOUNT_LOCKOUT_ATTEMPTS):
        await _bad_login(client, user["email"])
    mark = await _mark()

    response = await _bad_login(client, user["email"], user["password"])

    assert response.status_code == 403
    row = await _single(mark, E.LOGIN_FAILED)
    assert row.details["reason"] == "status_blocked"
    assert await _logs(mark, E.ACCOUNT_BLOCKED) == [], "повторного блокування бути не повинно"


async def test_attempts_below_limit_do_not_block(client: AsyncClient):
    token, _ = await _admin(client)
    user = await _new_user(client, token)
    mark = await _mark()

    for _ in range(ACCOUNT_LOCKOUT_ATTEMPTS - 1):
        await _bad_login(client, user["email"])

    assert await _logs(mark, E.ACCOUNT_BLOCKED) == []
    ok = await _bad_login(client, user["email"], user["password"])
    assert ok.status_code == 200


async def test_successful_login_resets_failure_counter(client: AsyncClient):
    token, _ = await _admin(client)
    user = await _new_user(client, token)
    mark = await _mark()

    for _ in range(ACCOUNT_LOCKOUT_ATTEMPTS - 1):
        await _bad_login(client, user["email"])
    assert (await _bad_login(client, user["email"], user["password"])).status_code == 200
    for _ in range(ACCOUNT_LOCKOUT_ATTEMPTS - 1):
        await _bad_login(client, user["email"])

    assert await _logs(mark, E.ACCOUNT_BLOCKED) == []
    assert len(await _logs(mark, E.LOGIN_FAILED)) == 2 * (ACCOUNT_LOCKOUT_ATTEMPTS - 1)


async def test_failures_for_unknown_email_never_create_block_event(client: AsyncClient):
    mark = await _mark()
    email = f"{unique('ghost')}@prostock.ua"

    for _ in range(ACCOUNT_LOCKOUT_ATTEMPTS + 2):
        await _bad_login(client, email)

    assert await _logs(mark, E.ACCOUNT_BLOCKED) == []
    assert len(await _logs(mark, E.LOGIN_FAILED)) == ACCOUNT_LOCKOUT_ATTEMPTS + 2


# ---------------------------------------------------------------------------
# Зміна пароля
# ---------------------------------------------------------------------------

async def test_self_service_password_change_is_logged_without_passwords(client: AsyncClient):
    admin_token, _ = await _admin(client)
    user = await _new_user(client, admin_token)
    user_token = await login(client, (user["email"], user["password"]))
    mark = await _mark()

    response = await client.post(
        f"{API}/auth/change-password",
        headers=auth(user_token),
        json={"current_password": user["password"], "new_password": "BrandNewPass456"},
    )

    assert response.status_code == 200, response.text
    row = await _single(mark, E.PASSWORD_CHANGED)
    assert row.user_id == user["id"]
    assert row.entity_type == T.USER
    assert row.details == {"email": user["email"], "method": "self_service"}
    assert user["password"] not in _dump([row]) and "BrandNewPass456" not in _dump([row])


async def test_self_service_password_change_log_points_to_the_user(client: AsyncClient):
    """Запис має бути знаходимим за сутністю: entity_id - користувач, чий пароль змінено."""
    admin_token, _ = await _admin(client)
    user = await _new_user(client, admin_token)
    user_token = await login(client, (user["email"], user["password"]))
    mark = await _mark()

    await client.post(
        f"{API}/auth/change-password",
        headers=auth(user_token),
        json={"current_password": user["password"], "new_password": "BrandNewPass456"},
    )

    row = await _single(mark, E.PASSWORD_CHANGED)
    assert row.entity_id == user["id"]


async def test_rejected_password_change_is_not_logged_as_changed(client: AsyncClient):
    admin_token, _ = await _admin(client)
    user = await _new_user(client, admin_token)
    user_token = await login(client, (user["email"], user["password"]))
    mark = await _mark()

    response = await client.post(
        f"{API}/auth/change-password",
        headers=auth(user_token),
        json={"current_password": "WrongCurrent123", "new_password": "BrandNewPass456"},
    )

    assert response.status_code == 400
    assert await _logs(mark, E.PASSWORD_CHANGED) == []


async def test_admin_password_reset_is_logged_for_the_target_user(client: AsyncClient):
    admin_token, admin_id = await _admin(client)
    user = await _new_user(client, admin_token)
    mark = await _mark()

    response = await client.patch(
        f"{API}/users/{user['id']}", headers=auth(admin_token), json={"password": "ResetByAdmin789"},
    )

    assert response.status_code == 200, response.text
    row = await _single(mark, E.PASSWORD_CHANGED)
    assert (row.user_id, row.entity_type, row.entity_id) == (admin_id, T.USER, user["id"])
    assert row.details == {"target_email": user["email"], "method": "admin_reset"}
    assert "ResetByAdmin789" not in _dump([row])


# ---------------------------------------------------------------------------
# Користувачі
# ---------------------------------------------------------------------------

async def test_user_creation_is_logged_without_password(client: AsyncClient):
    token, admin_id = await _admin(client)
    mark = await _mark()

    user = await _new_user(client, token)

    row = await _single(mark, E.USER_CREATED)
    assert (row.user_id, row.entity_type, row.entity_id) == (admin_id, T.USER, user["id"])
    assert row.details == {"user_email": user["email"], "role": "storekeeper", "warehouse_id": 1}
    assert PASSWORD not in _dump([row])
    assert row.user_agent is not None


async def test_rejected_user_creation_is_not_logged(client: AsyncClient):
    token, _ = await _admin(client)
    user = await _new_user(client, token)
    mark = await _mark()

    duplicate = await client.post(
        f"{API}/users", headers=auth(token), json=_user_payload(user_email=user["email"]),
    )
    manager_token = await login(client, MANAGER)
    forbidden = await client.post(f"{API}/users", headers=auth(manager_token), json=_user_payload())

    assert duplicate.status_code >= 400 and forbidden.status_code == 403
    assert await _logs(mark, E.USER_CREATED) == []


async def test_user_update_logs_only_changed_fields(client: AsyncClient):
    token, admin_id = await _admin(client)
    user = await _new_user(client, token)
    mark = await _mark()

    response = await client.patch(
        f"{API}/users/{user['id']}", headers=auth(token),
        json={"first_name": "Нове", "last_name": "Тестовий", "role": "warehouse_manager"},
    )

    assert response.status_code == 200, response.text
    row = await _single(mark, E.USER_UPDATED)
    assert (row.user_id, row.entity_type, row.entity_id) == (admin_id, T.USER, user["id"])
    assert row.details["user_email"] == user["email"]
    assert row.details["changes"] == {
        "first_name": {"before": "Тест", "after": "Нове"},
        "role": {"before": "storekeeper", "after": "warehouse_manager"},
    }


async def test_user_update_without_real_changes_is_not_logged(client: AsyncClient):
    token, _ = await _admin(client)
    user = await _new_user(client, token)
    mark = await _mark()

    response = await client.patch(f"{API}/users/{user['id']}", headers=auth(token), json={"first_name": "Тест"})

    assert response.status_code == 200
    assert await _logs(mark, E.USER_UPDATED) == []


async def test_status_change_is_logged_in_user_update(client: AsyncClient):
    token, _ = await _admin(client)
    user = await _new_user(client, token)
    mark = await _mark()

    await client.patch(f"{API}/users/{user['id']}", headers=auth(token), json={"status": "blocked"})

    row = await _single(mark, E.USER_UPDATED)
    assert row.details["changes"]["status"] == {"before": "active", "after": "blocked"}


async def test_manager_warehouse_assignment_logs_manager_previous_warehouse(client: AsyncClient):
    token, admin_id = await _admin(client)
    first = (await create_warehouse_with_shelves(SHELVES))["warehouse_id"]
    second = (await create_warehouse_with_shelves(SHELVES))["warehouse_id"]
    manager = await _new_user(client, token, role="warehouse_manager", warehouse_id=None)

    for warehouse_id in (first, second):
        response = await client.put(
            f"{API}/users/{manager['id']}/warehouse", headers=auth(token), json={"warehouse_id": warehouse_id},
        )
        assert response.status_code == 200, response.text
    mark_rows = await _logs(0, E.USER_UPDATED, entity_id=manager["id"])

    assert len(mark_rows) >= 2
    first_change, second_change = mark_rows[-2].details["changes"], mark_rows[-1].details["changes"]
    assert first_change["warehouse_id"] == {"before": None, "after": first}
    # «до» - склад керівника перед зміною, а не склад адміністратора, який виконує дію
    assert second_change["warehouse_id"] == {"before": first, "after": second}
    assert mark_rows[-1].user_id == admin_id


async def test_user_deletion_is_logged_and_log_survives(client: AsyncClient):
    token, admin_id = await _admin(client)
    user = await _new_user(client, token, role="warehouse_manager", warehouse_id=None)
    mark = await _mark()

    response = await client.delete(f"{API}/users/{user['id']}", headers=auth(token))

    assert response.status_code == 204, response.text
    row = await _single(mark, E.USER_DELETED)
    assert (row.user_id, row.entity_type, row.entity_id) == (admin_id, T.USER, user["id"])
    assert row.details["user_email"] == user["email"]
    assert row.details["role"] == "warehouse_manager"


async def test_events_about_deleted_user_keep_rows_with_null_user(client: AsyncClient):
    """FK ON DELETE SET NULL: видалення користувача не знищує історію його дій."""
    token, _ = await _admin(client)
    user = await _new_user(client, token)
    await login(client, (user["email"], user["password"]))
    rows = await _logs(0, E.LOGIN_SUCCESS, user_id=user["id"])
    assert rows

    async with async_session_maker() as session:
        from sqlalchemy import delete
        from app.users.models import RefreshToken
        await session.execute(delete(RefreshToken).where(RefreshToken.user_id == user["id"]))
        await session.execute(delete(User).where(User.id == user["id"]))
        await session.commit()

    kept = [r for r in await _logs(0, E.LOGIN_SUCCESS) if r.id in {x.id for x in rows}]
    assert len(kept) == len(rows)
    assert all(r.user_id is None for r in kept)
    assert all(r.details["email"] == user["email"] for r in kept), "email зберігається у details"


# ---------------------------------------------------------------------------
# Товари
# ---------------------------------------------------------------------------

async def test_product_creation_is_logged(client: AsyncClient):
    token, admin_id = await _admin(client)
    category_id = await create_category(client, token)
    mark = await _mark()

    product_id = await create_product(client, token, category_id, sku_code=unique("SKU"))

    row = await _single(mark, E.PRODUCT_CREATED)
    assert (row.user_id, row.entity_type, row.entity_id) == (admin_id, T.PRODUCT, product_id)
    assert row.details["category_id"] == category_id
    assert row.details["sku_code"].startswith("SKU") and row.details["name"]
    assert row.ip_address and row.user_agent


async def test_product_update_logs_diff_only(client: AsyncClient):
    token, admin_id = await _admin(client)
    category_id = await create_category(client, token)
    product_id = await create_product(client, token, category_id, name="Стара назва", weight=0.5)
    mark = await _mark()

    response = await client.patch(
        f"{API}/products/{product_id}", headers=auth(token), json={"name": "Нова назва", "weight": 0.75},
    )

    assert response.status_code == 200, response.text
    row = await _single(mark, E.PRODUCT_UPDATED)
    assert (row.user_id, row.entity_id) == (admin_id, product_id)
    assert row.details["changes"]["name"] == {"before": "Стара назва", "after": "Нова назва"}
    assert set(row.details["changes"]) == {"name", "weight"}
    assert Decimal(row.details["changes"]["weight"]["after"]) == Decimal("0.75")


async def test_product_update_without_changes_is_not_logged(client: AsyncClient):
    token, _ = await _admin(client)
    category_id = await create_category(client, token)
    product_id = await create_product(client, token, category_id, name="Без змін")
    mark = await _mark()

    response = await client.patch(f"{API}/products/{product_id}", headers=auth(token), json={"name": "Без змін"})

    assert response.status_code == 200
    assert await _logs(mark, E.PRODUCT_UPDATED) == []


async def test_product_deletion_is_logged_with_sku_and_name(client: AsyncClient):
    token, admin_id = await _admin(client)
    category_id = await create_category(client, token)
    sku = unique("DEL")
    product_id = await create_product(client, token, category_id, sku_code=sku, name="Видалюваний")
    mark = await _mark()

    response = await client.delete(f"{API}/products/{product_id}", headers=auth(token))

    assert response.status_code == 204, response.text
    row = await _single(mark, E.PRODUCT_DELETED)
    assert (row.user_id, row.entity_type, row.entity_id) == (admin_id, T.PRODUCT, product_id)
    assert row.details == {"sku_code": sku, "name": "Видалюваний"}


async def test_deleting_missing_product_is_not_logged(client: AsyncClient):
    token, _ = await _admin(client)
    mark = await _mark()

    response = await client.delete(f"{API}/products/999999999", headers=auth(token))

    assert response.status_code == 404
    assert await _logs(mark, E.PRODUCT_DELETED) == []


async def test_product_import_is_logged_with_report_counters(client: AsyncClient):
    token, admin_id = await _admin(client)
    marker = unique("IMP")
    content = (
        "sku_code;name;category;unit_of_measure;width;length;height;weight;min_stock_level\n"
        f"{marker}-1;Товар 1;Категорія {marker};шт;0,1;0,2;0,3;1,5;4\n"
        f"{marker}-2;Товар 2;Категорія {marker};kg;0,2;0,2;0,2;2;5\n"
        f"{marker}-BAD;Зламаний;Категорія {marker};pcs;abc;1;1;1;\n"
    ).encode()
    mark = await _mark()

    response = await client.post(
        f"{API}/products/import", headers=auth(token), files={"file": (f"{marker}.csv", content, "text/csv")},
    )

    assert response.status_code == 200, response.text
    row = await _single(mark, E.PRODUCTS_IMPORTED)
    assert (row.user_id, row.entity_type, row.entity_id) == (admin_id, T.PRODUCT, None)
    assert row.details == {"filename": f"{marker}.csv", "created": 2, "updated": 0, "failed": 1}


# ---------------------------------------------------------------------------
# Накладні
# ---------------------------------------------------------------------------

async def _fixture(client: AsyncClient, token: str) -> dict:
    warehouse = await create_warehouse_with_shelves(SHELVES)
    category_id = await create_category(client, token)
    return {
        **warehouse,
        "product_id": await create_product(
            client, token, category_id, name="Цукор, 1 кг", width=0.2, length=0.2, height=0.1, weight=1.0,
        ),
        "supplier_id": await create_supplier(client, token),
        "recipient_id": await create_recipient(client, token),
    }


async def _inbound(client: AsyncClient, token: str, fx: dict, quantity: str = "10") -> dict:
    response = await client.post(
        INBOUND, headers=auth(token),
        json={
            "supplier_id": fx["supplier_id"], "warehouse_id": fx["warehouse_id"],
            "invoice_number": unique("INV"), "expected_delivery_date": "2026-12-01T00:00:00Z",
            "items": [{"product_id": fx["product_id"], "quantity": quantity, "package_type": "box"}],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _outbound(client: AsyncClient, token: str, fx: dict, quantity: str = "5") -> dict:
    response = await client.post(
        OUTBOUND, headers=auth(token),
        json={
            "recipient_id": fx["recipient_id"], "warehouse_id": fx["warehouse_id"],
            "planned_shipment_date": "2026-12-02T00:00:00Z",
            "items": [{"product_id": fx["product_id"], "quantity": quantity, "package_type": "box"}],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_inbound_posting_is_logged(client: AsyncClient):
    token, admin_id = await _admin(client)
    fx = await _fixture(client, token)
    order = await _inbound(client, token, fx, "10")
    mark = await _mark()

    response = await client.post(f"{INBOUND}/{order['inbound_order_id']}/post", headers=auth(token))

    assert response.status_code == 200, response.text
    row = await _single(mark, E.ORDER_POSTED)
    assert (row.user_id, row.entity_type, row.entity_id) == (admin_id, T.INBOUND_ORDER, order["inbound_order_id"])
    assert row.details == {
        "invoice_number": order["invoice_number"],
        "warehouse_id": fx["warehouse_id"],
        "lpn_count": len(response.json()["placements"]),
    }


async def test_repeated_or_rejected_posting_is_not_logged_twice(client: AsyncClient):
    token, _ = await _admin(client)
    fx = await _fixture(client, token)
    order = await _inbound(client, token, fx, "10")
    url = f"{INBOUND}/{order['inbound_order_id']}/post"
    assert (await client.post(url, headers=auth(token))).status_code == 200
    mark = await _mark()

    again = await client.post(url, headers=auth(token))

    assert again.status_code == 409
    assert await _logs(mark, E.ORDER_POSTED) == []


async def test_inbound_posting_without_capacity_is_not_logged(client: AsyncClient):
    token, _ = await _admin(client)
    fx = await _fixture(client, token)
    order = await _inbound(client, token, fx, "100000")
    mark = await _mark()

    response = await client.post(f"{INBOUND}/{order['inbound_order_id']}/post", headers=auth(token))

    assert response.status_code == 409
    assert await _logs(mark, E.ORDER_POSTED) == []


async def test_cancelling_posted_inbound_order_is_logged(client: AsyncClient):
    token, admin_id = await _admin(client)
    fx = await _fixture(client, token)
    order = await _inbound(client, token, fx, "10")
    order_id = order["inbound_order_id"]
    posted_response = await client.post(f"{INBOUND}/{order_id}/post", headers=auth(token),)
    assert posted_response.status_code == 200
    containers_count = len(posted_response.json()["placements"])
    mark = await _mark()

    response = await client.patch(f"{INBOUND}/{order_id}", headers=auth(token), json={"order_status": "canceled"})

    assert response.status_code == 200, response.text
    row = await _single(mark, E.ORDER_CANCELLED)
    assert (row.user_id, row.entity_type, row.entity_id) == (admin_id, T.INBOUND_ORDER, order_id)
    assert row.details == {"invoice_number": order["invoice_number"], "warehouse_id": fx["warehouse_id"], "canceled_containers": containers_count,}


async def test_cancelling_draft_inbound_order_is_logged(client: AsyncClient):
    token, admin_id = await _admin(client)
    fx = await _fixture(client, token)
    order = await _inbound(client, token, fx, "10")
    mark = await _mark()

    response = await client.patch(
        f"{INBOUND}/{order['inbound_order_id']}", headers=auth(token), json={"order_status": "canceled"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["order_status"] == "canceled"
    row = await _single(mark, E.ORDER_CANCELLED)
    assert (row.user_id, row.entity_type, row.entity_id) == (admin_id, T.INBOUND_ORDER, order["inbound_order_id"])


async def test_outbound_posting_is_logged(client: AsyncClient):
    token, admin_id = await _admin(client)
    fx = await _fixture(client, token)
    stock_order = await _inbound(client, token, fx, "20")
    await post_and_put_away(client, token, stock_order["inbound_order_id"])
    order = await _outbound(client, token, fx, "5")
    mark = await _mark()

    response = await client.post(f"{OUTBOUND}/{order['outbound_order_id']}/post", headers=auth(token))

    assert response.status_code == 200, response.text
    row = await _single(mark, E.ORDER_POSTED)
    assert (row.user_id, row.entity_type, row.entity_id) == (admin_id, T.OUTBOUND_ORDER, order["outbound_order_id"])
    assert row.details == {
        "invoice_number": order["invoice_number"], "warehouse_id": fx["warehouse_id"], "items_count": 1,
    }


async def test_outbound_posting_without_stock_is_not_logged(client: AsyncClient):
    token, _ = await _admin(client)
    fx = await _fixture(client, token)
    order = await _outbound(client, token, fx, "5")    # на складі нічого немає
    mark = await _mark()

    response = await client.post(f"{OUTBOUND}/{order['outbound_order_id']}/post", headers=auth(token))

    assert response.status_code == 409
    assert await _logs(mark, E.ORDER_POSTED) == []


async def test_cancelling_draft_outbound_order_is_logged(client: AsyncClient):
    token, admin_id = await _admin(client)
    fx = await _fixture(client, token)
    order = await _outbound(client, token, fx, "5")
    mark = await _mark()

    response = await client.patch(
        f"{OUTBOUND}/{order['outbound_order_id']}", headers=auth(token), json={"order_status": "canceled"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["order_status"] == "canceled"
    row = await _single(mark, E.ORDER_CANCELLED)
    assert (row.user_id, row.entity_type, row.entity_id) == (admin_id, T.OUTBOUND_ORDER, order["outbound_order_id"])


# ---------------------------------------------------------------------------
# Кроки завдання комірника
# ---------------------------------------------------------------------------

async def _task_after_posting(client: AsyncClient, token: str) -> tuple[dict, dict]:
    fx = await _fixture(client, token)
    order = await _inbound(client, token, fx, "20")
    order_id = order["inbound_order_id"]
    assert (await client.post(f"{INBOUND}/{order_id}/post", headers=auth(token))).status_code == 200
    created = await client.post(f"{INBOUND}/{order_id}/tasks", headers=auth(token), json={})
    assert created.status_code == 201, created.text
    return created.json(), order


async def test_every_completed_step_is_logged(client: AsyncClient):
    token, admin_id = await _admin(client)
    task, order = await _task_after_posting(client, token)
    mark = await _mark()

    done = await put_away_task(client, token, task)

    steps = done["steps"]
    rows = await _logs(mark, E.TASK_STEP_COMPLETED)
    assert len(steps) >= 1 and len(rows) == len(steps)
    assert {r.entity_id for r in rows} == {s["step_id"] for s in steps}
    for row in rows:
        step = next(s for s in steps if s["step_id"] == row.entity_id)
        assert (row.user_id, row.entity_type) == (admin_id, T.WAREHOUSE_TASK_STEP)
        assert row.details["task_id"] == task["task_id"]
        assert row.details["inbound_order_id"] == order["inbound_order_id"]
        assert row.details["lpn_qr"] == step["lpn_qr"]
        assert row.details["target_shelf_id"] is not None
        assert row.details["sku_code"]
    assert rows[-1].details["task_status"] == "completed"
    assert rows[0].details["task_status"] in {"in_progress", "completed"}


async def test_step_that_was_not_completed_is_not_logged(client: AsyncClient):
    token, _ = await _admin(client)
    task, _ = await _task_after_posting(client, token)
    started = await client.post(f"{API}/tasks/{task['task_id']}/start", headers=auth(token))
    step = started.json()["steps"][0]
    mark = await _mark()

    response = await client.post(
        f"{API}/tasks/{task['task_id']}/steps/{step['step_id']}/complete", headers=auth(token), json={},
    )     # без сканування LPN і полиці

    assert response.status_code != 200
    assert await _logs(mark, E.TASK_STEP_COMPLETED) == []


# ---------------------------------------------------------------------------
# Загальні властивості
# ---------------------------------------------------------------------------

async def test_log_records_never_contain_secrets(client: AsyncClient):
    token, _ = await _admin(client)
    mark = await _mark()
    user = await _new_user(client, token)
    user_token = await login(client, (user["email"], user["password"]))
    await _bad_login(client, user["email"], "LeakedWrong111")
    await client.post(
        f"{API}/auth/change-password", headers=auth(user_token),
        json={"current_password": user["password"], "new_password": "LeakedNew222a"},
    )
    await client.patch(f"{API}/users/{user['id']}", headers=auth(token), json={"password": "LeakedReset333a"})

    dump = _dump(await _logs(mark))

    for secret in (user["password"], "LeakedWrong111", "LeakedNew222a", "LeakedReset333a"):
        assert secret not in dump
    assert "access_token" not in dump and "refresh" not in dump.lower()
