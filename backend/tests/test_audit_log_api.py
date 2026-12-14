"""Перегляд системного журналу: GET /api/v1/logs/audit та /api/v1/logs/movements.

Рядки журналу створюються напряму в БД із відомими датами, тому фільтри й сортування
перевіряються детерміновано. Усі запити звужені за user_id тестового користувача,
щоб рядки інших тестів не заважали.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from httpx import AsyncClient

from app.core.db import async_session_maker
from app.core.enums import AuditEntityType, AuditEventType
from app.logs.models import AuditLog
from tests.test_audit_log_events import _admin, _fixture, _inbound, _new_user
from tests.utils import ADMIN, API, MANAGER, WORKER, auth, login, post_and_put_away, unique

LOGS = f"{API}/logs/audit"
MOVEMENTS = f"{API}/logs/movements"
BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)
E, T = AuditEventType, AuditEntityType


def _iso(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


@pytest.fixture
async def seeded(client: AsyncClient) -> dict:
    """Користувач і 5 записів журналу з різними подіями, по одному на добу."""
    token, _ = await _admin(client)
    actor = await _new_user(client, token)
    marker = unique("MK").replace("_", "").replace("-", "")
    spec = [
        (E.LOGIN_SUCCESS, T.USER, actor["id"], {"email": actor["email"]}),
        (E.LOGIN_FAILED, T.USER, actor["id"], {"email": f"{marker}@seeded.ua", "reason": "invalid_credentials"}),
        (E.ORDER_POSTED, T.INBOUND_ORDER, 8_100_001, {"invoice_number": f"INV{marker}", "lpn_count": 2}),
        (E.PRODUCT_CREATED, T.PRODUCT, 8_100_002, {"sku_code": f"SKU{marker}", "name": "Товар"}),
        (E.TASK_STEP_COMPLETED, T.WAREHOUSE_TASK_STEP, 8_100_003, {"lpn_qr": f"LPN{marker}", "quantity": "5"}),
    ]
    async with async_session_maker() as session:
        for day, (action, entity, entity_id, details) in enumerate(spec, start=1):
            session.add(AuditLog(
                user_id=actor["id"], action=action, entity_type=entity, entity_id=entity_id,
                details=details, ip_address="198.51.100.1", user_agent="seed",
                created_at=BASE + timedelta(days=day),
            ))
        await session.commit()
    return {"token": token, "actor": actor, "marker": marker, "days": [BASE + timedelta(days=d) for d in range(1, 6)]}


async def _get(client: AsyncClient, seeded: dict, **params):
    params = {"user_id": seeded["actor"]["id"], **params}
    return await client.get(LOGS, headers=auth(seeded["token"]), params=params)


# ---------------------------------------------------------------------------
# Доступ
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("url", [LOGS, MOVEMENTS])
async def test_only_administrators_can_read_logs(client: AsyncClient, url: str):
    admin = await login(client, ADMIN)
    manager = await login(client, MANAGER)
    worker = await login(client, WORKER)

    assert (await client.get(url, headers=auth(admin))).status_code == 200
    assert (await client.get(url, headers=auth(manager))).status_code == 403
    assert (await client.get(url, headers=auth(worker))).status_code == 403
    assert (await client.get(url)).status_code == 401


async def test_logs_are_read_only(client: AsyncClient):
    token = await login(client, ADMIN)

    for method in ("post", "put", "patch", "delete"):
        response = await getattr(client, method)(LOGS, headers=auth(token))
        assert response.status_code in (404, 405), f"{method} {response.status_code}"


# ---------------------------------------------------------------------------
# Формат відповіді
# ---------------------------------------------------------------------------

async def test_item_shape_and_user_block(client: AsyncClient, seeded: dict):
    response = await _get(client, seeded)

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"items", "total", "page", "page_size", "pages"}
    assert (body["total"], body["page"], body["page_size"], body["pages"]) == (5, 1, 20, 1)
    item = body["items"][0]
    assert set(item) == {
        "audit_log_id", "action", "entity_type", "entity_id", "details",
        "ip_address", "user_agent", "created_at", "user",
    }
    assert item["action"] == "task_step_completed" and item["entity_type"] == "warehouse_task_step"
    assert item["user"] == {
        "user_id": seeded["actor"]["id"], "user_email": seeded["actor"]["email"],
        "first_name": "Тест", "last_name": "Тестовий",
    }


async def test_records_are_sorted_newest_first(client: AsyncClient, seeded: dict):
    items = (await _get(client, seeded)).json()["items"]

    assert [i["action"] for i in items] == [
        "task_step_completed", "product_created", "order_posted", "login_failed", "login_success",
    ]


async def test_record_without_user_has_null_user_block(client: AsyncClient):
    token = await login(client, ADMIN)
    entity_id = 8_200_000 + int(datetime.now().timestamp()) % 100_000
    async with async_session_maker() as session:
        session.add(AuditLog(action=E.LOGIN_FAILED, details={"email": "nobody@x.ua"}, entity_id=entity_id))
        await session.commit()

    items = (await client.get(LOGS, headers=auth(token), params={"entity_id": entity_id})).json()["items"]

    assert len(items) == 1 and items[0]["user"] is None and items[0]["entity_type"] is None


# ---------------------------------------------------------------------------
# Фільтри
# ---------------------------------------------------------------------------

async def test_filter_by_action(client: AsyncClient, seeded: dict):
    body = (await _get(client, seeded, action="order_posted")).json()

    assert body["total"] == 1 and body["items"][0]["entity_id"] == 8_100_001


async def test_filter_by_entity_type_and_id(client: AsyncClient, seeded: dict):
    by_type = (await _get(client, seeded, entity_type="product")).json()
    by_entity = (await _get(client, seeded, entity_type="inbound_order", entity_id=8_100_001)).json()
    miss = (await _get(client, seeded, entity_type="inbound_order", entity_id=8_100_002)).json()

    assert [i["action"] for i in by_type["items"]] == ["product_created"]
    assert by_entity["total"] == 1
    assert miss["total"] == 0


async def test_filter_by_user(client: AsyncClient, seeded: dict):
    other = await _new_user(client, seeded["token"])

    mine = (await _get(client, seeded)).json()["total"]
    theirs = (await client.get(LOGS, headers=auth(seeded["token"]), params={"user_id": other["id"]})).json()["total"]

    assert mine == 5 and theirs == 0


async def test_date_range_is_inclusive(client: AsyncClient, seeded: dict):
    days = seeded["days"]

    since = (await _get(client, seeded, date_from=_iso(days[2]))).json()
    until = (await _get(client, seeded, date_to=_iso(days[1]))).json()
    window = (await _get(client, seeded, date_from=_iso(days[1]), date_to=_iso(days[3]))).json()

    assert since["total"] == 3                       # дні 3, 4, 5
    assert until["total"] == 2                       # дні 1, 2
    assert [i["action"] for i in window["items"]] == ["product_created", "order_posted", "login_failed"]


async def test_filters_combine_with_and(client: AsyncClient, seeded: dict):
    body = (await _get(client, seeded, action="login_failed", date_from=_iso(seeded["days"][3]))).json()

    assert body["total"] == 0


# ---------------------------------------------------------------------------
# Пошук
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "needle, expected_action",
    [
        ("{email}", "login_success"),            # email користувача
        ("{marker}@seeded", "login_failed"),     # email у details (невдалий вхід)
        ("INV{marker}", "order_posted"),         # номер накладної
        ("SKU{marker}", "product_created"),      # артикул
        ("LPN{marker}", "task_step_completed"),  # LPN
    ],
)
async def test_search_covers_email_invoice_sku_and_lpn(client: AsyncClient, seeded: dict, needle, expected_action):
    term = needle.format(email=seeded["actor"]["email"], marker=seeded["marker"])

    items = (await _get(client, seeded, search=term)).json()["items"]

    assert expected_action in [i["action"] for i in items]


async def test_search_by_user_name_is_case_insensitive(client: AsyncClient, seeded: dict):
    body = (await _get(client, seeded, search="тЕСТОВИЙ")).json()

    assert body["total"] == 5


async def test_search_without_matches_returns_empty_page(client: AsyncClient, seeded: dict):
    body = (await _get(client, seeded, search=f"nomatch{seeded['marker']}")).json()

    assert body["total"] == 0 and body["items"] == [] and body["pages"] == 1


@pytest.mark.parametrize("term", ["%", "a%z", "\\"])
async def test_search_treats_wildcards_literally(client: AsyncClient, seeded: dict, term: str):
    """LIKE-символи екрануються: «%» не повинен збігатися з усім."""
    body = (await _get(client, seeded, search=term)).json()

    assert body["total"] == 0


async def test_search_is_safe_against_sql_injection(client: AsyncClient, seeded: dict):
    response = await _get(client, seeded, search="'; DROP TABLE audit_log; --")

    assert response.status_code == 200 and response.json()["total"] == 0
    assert (await _get(client, seeded)).json()["total"] == 5


# ---------------------------------------------------------------------------
# Пагінація та валідація
# ---------------------------------------------------------------------------

async def test_pagination(client: AsyncClient, seeded: dict):
    first = (await _get(client, seeded, page_size=2, page=1)).json()
    last = (await _get(client, seeded, page_size=2, page=3)).json()
    beyond = (await _get(client, seeded, page_size=2, page=4)).json()

    assert (first["total"], first["pages"], len(first["items"])) == (5, 3, 2)
    assert (last["page"], len(last["items"]), last["items"][0]["action"]) == (3, 1, "login_success")
    assert beyond["items"] == [] and beyond["total"] == 5
    first_ids = {i["audit_log_id"] for i in first["items"]}
    assert first_ids.isdisjoint({i["audit_log_id"] for i in last["items"]})


@pytest.mark.parametrize(
    "params",
    [
        {"page": 0}, {"page_size": 0}, {"page_size": 101}, {"user_id": 0}, {"entity_id": 0},
        {"action": "no_such_action"}, {"entity_type": "no_such_entity"},
        {"date_from": "not-a-date"}, {"search": ""}, {"search": "x" * 101},
    ],
)
async def test_invalid_query_parameters_are_rejected(client: AsyncClient, params: dict):
    token = await login(client, ADMIN)

    response = await client.get(LOGS, headers=auth(token), params=params)

    assert response.status_code == 422


# ---------------------------------------------------------------------------
# Журнал рухів
# ---------------------------------------------------------------------------

async def test_movement_log_lists_putaway_with_filters(client: AsyncClient):
    token, _ = await _admin(client)
    fx = await _fixture(client, token)
    order = await _inbound(client, token, fx, "10")
    await post_and_put_away(client, token, order["inbound_order_id"])

    response = await client.get(
        MOVEMENTS, headers=auth(token),
        params={"warehouse_id": fx["warehouse_id"], "product_id": fx["product_id"]},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] >= 1
    item = body["items"][0]
    assert {
        "movement_id", "sku_code", "quantity", "movement_type", "order_id",
        "source_shelf_id", "source_shelf_code", "source_rack_code",
        "destination_shelf_id", "destination_shelf_code", "destination_rack_code",
    } <= set(item)
    # розміщення: товар прийшов на полицю, полиці-джерела немає
    assert item["destination_shelf_id"] is not None and item["destination_shelf_code"]
    assert item["source_shelf_id"] is None
    assert all(i["warehouse_id"] == fx["warehouse_id"] and i["product_id"] == fx["product_id"] for i in body["items"])
    assert (await client.get(
        MOVEMENTS, headers=auth(token), params={"order_id": 999_999_999},
    )).json()["total"] == 0
