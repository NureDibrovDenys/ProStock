"""Життєвий цикл прихідної накладної при розміщенні скануванням.

Чернетка →(проведення) В обробці →(завдання) Сформовано завдання →(останній крок) Завершено.
Проведену, але ще не розміщену накладну можна лише скасувати; статуси, що
відображають рух товару, вручну не ставляться.
"""
from __future__ import annotations

from decimal import Decimal

from httpx import AsyncClient
from sqlalchemy import update

from app.core.db import async_session_maker
from app.core.enums import TaskStatus
from app.tasks.models import WarehouseTask
from tests.utils import (
    ADMIN,
    API,
    auth,
    create_category,
    create_product,
    create_supplier,
    create_warehouse_with_racks,
    login,
    put_away_task,
    unique,
)

INBOUND = f"{API}/inbound-orders"
TASKS = f"{API}/tasks"
STOCK = f"{API}/stock"

# Полиця 2 м³ / 500 кг; коробка 0,05 м³ / 10 кг: на полицю влазить 40 шт.
SHELF = {"width": "2", "length": "1", "height": "1", "max_weight": "500"}
BOX = {"width": 0.5, "length": 0.5, "height": 0.2, "weight": 10.0, "unit_of_measure": "box"}


async def _fixture(client: AsyncClient, token: str) -> dict:
    warehouse = await create_warehouse_with_racks(
        [{"code": "A", "shelves": [dict(SHELF, code="A-1"), dict(SHELF, code="A-2")]}]
    )
    category_id = await create_category(client, token)
    return {
        **warehouse,
        "shelf_ids": warehouse["racks"][0]["shelf_ids"],
        "product_id": await create_product(client, token, category_id, name="Коробка", **BOX),
        "supplier_id": await create_supplier(client, token),
    }


async def _order(client: AsyncClient, token: str, fixture: dict, quantity: str) -> str:
    created = await client.post(
        INBOUND,
        headers=auth(token),
        json={
            "supplier_id": fixture["supplier_id"],
            "warehouse_id": fixture["warehouse_id"],
            "invoice_number": unique("INV"),
            "expected_delivery_date": "2026-12-01T00:00:00Z",
            "items": [{"product_id": fixture["product_id"], "quantity": quantity, "package_type": "box"}],
        },
    )
    assert created.status_code == 201, created.text
    return f"{INBOUND}/{created.json()['inbound_order_id']}"


async def _status(client: AsyncClient, token: str, url: str) -> str:
    return (await client.get(url, headers=auth(token))).json()["order_status"]


async def _post(client: AsyncClient, token: str, url: str) -> dict:
    posted = await client.post(f"{url}/post", headers=auth(token))
    assert posted.status_code == 200, posted.text
    return posted.json()


async def _task(client: AsyncClient, token: str, url: str) -> dict:
    created = await client.post(f"{url}/tasks", headers=auth(token), json={})
    assert created.status_code == 201, created.text
    return created.json()


async def _available(client: AsyncClient, token: str, fixture: dict) -> Decimal:
    response = await client.get(
        STOCK,
        headers=auth(token),
        params={"warehouse_id": fixture["warehouse_id"], "product_ids": fixture["product_id"]},
    )
    rows = response.json()
    return Decimal(rows[0]["available"]) if rows else Decimal("0")


async def _free_m3(client: AsyncClient, token: str, fixture: dict) -> Decimal:
    response = await client.post(
        f"{INBOUND}/capacity-check",
        headers=auth(token),
        params={"warehouse_id": fixture["warehouse_id"]},
        json=[{"product_id": fixture["product_id"], "quantity": "1", "package_type": "box"}],
    )
    assert response.status_code == 200, response.text
    return Decimal(str(response.json()["free_m3"]))


# ── Статуси ─────────────────────────────────────────────────────────────────


async def test_order_status_follows_posting_task_and_put_away(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    url = await _order(client, token, fixture, "50")
    assert await _status(client, token, url) == "draft"

    posted = await _post(client, token, url)
    assert posted["order_status"] == "in_progress"
    assert await _available(client, token, fixture) == Decimal("0")

    task = await _task(client, token, url)
    assert await _status(client, token, url) == "ready"
    # 50 коробок не влазять на одну полицю: два LPN - два кроки, кожен зі своєю полицею
    assert sorted(Decimal(s["planned_quantity"]) for s in task["steps"]) == [Decimal("10"), Decimal("40")]
    assert {s["target_shelf_id"] for s in task["steps"]} == set(fixture["shelf_ids"])
    assert all(s["lpn_qr"] and s["lpn_status"] == "planned" for s in task["steps"])

    first = task["steps"][0]
    step_url = f"{TASKS}/{task['task_id']}/steps/{first['step_id']}"
    assert (await client.post(f"{step_url}/scan", headers=auth(token), json={"qr": first["target_shelf_qr"]})).status_code == 200
    assert (await client.post(f"{step_url}/complete", headers=auth(token), json={})).status_code == 200
    # Один крок із двох: товар частково на полицях, накладна ще не завершена
    assert await _available(client, token, fixture) == Decimal(first["planned_quantity"])
    assert await _status(client, token, url) == "ready"

    await put_away_task(client, token, task)
    assert await _status(client, token, url) == "completed"
    assert await _available(client, token, fixture) == Decimal("50")


async def test_system_statuses_cannot_be_set_manually(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    url = await _order(client, token, fixture, "5")

    for status in ("in_progress", "ready", "completed"):
        response = await client.patch(url, headers=auth(token), json={"order_status": status})
        assert response.status_code == 422, (status, response.text)
    assert await _status(client, token, url) == "draft"


async def test_posted_order_cannot_be_edited_only_canceled(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    url = await _order(client, token, fixture, "5")
    await _post(client, token, url)

    edits = [
        {"items": [{"product_id": fixture["product_id"], "quantity": "6", "package_type": "box"}]},
        {"order_status": "draft"},
        {"invoice_number": unique("INV")},
    ]
    for payload in edits:
        response = await client.patch(url, headers=auth(token), json=payload)
        assert response.status_code == 409, (payload, response.text)
    assert await _status(client, token, url) == "in_progress"


# ── Скасування ──────────────────────────────────────────────────────────────


async def test_canceling_posted_order_releases_reservation(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    free_before = await _free_m3(client, token, fixture)

    url = await _order(client, token, fixture, "10")
    await _post(client, token, url)
    assert await _free_m3(client, token, fixture) == free_before - Decimal("0.5")

    canceled = await client.patch(url, headers=auth(token), json={"order_status": "canceled"})
    assert canceled.status_code == 200, canceled.text
    assert canceled.json()["order_status"] == "canceled"

    assert await _free_m3(client, token, fixture) == free_before
    lpn = (await client.get(f"{url}/lpn-containers", headers=auth(token))).json()
    assert [c["status"] for c in lpn] == ["canceled"]
    # Скасовану накладну не можна ні провести, ні сформувати з неї завдання
    assert (await client.post(f"{url}/post", headers=auth(token))).status_code == 409
    assert (await client.post(f"{url}/tasks", headers=auth(token), json={})).status_code == 409


async def test_canceling_order_cancels_its_task(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    url = await _order(client, token, fixture, "10")
    await _post(client, token, url)
    task = await _task(client, token, url)

    canceled = await client.patch(url, headers=auth(token), json={"order_status": "canceled"})
    assert canceled.status_code == 200, canceled.text

    details = (await client.get(f"{TASKS}/{task['task_id']}", headers=auth(token))).json()
    assert details["task_status"] == "canceled"
    assert {s["step_status"] for s in details["steps"]} == {"canceled"}
    queue = (await client.get(TASKS, headers=auth(token), params={"warehouse_id": fixture["warehouse_id"]})).json()
    assert task["task_id"] not in {item["task_id"] for item in queue["items"]}


async def test_order_with_goods_on_shelf_cannot_be_canceled(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    url = await _order(client, token, fixture, "50")
    await _post(client, token, url)
    task = await _task(client, token, url)

    step = task["steps"][0]
    step_url = f"{TASKS}/{task['task_id']}/steps/{step['step_id']}"
    await client.post(f"{step_url}/scan", headers=auth(token), json={"qr": step["target_shelf_qr"]})
    assert (await client.post(f"{step_url}/complete", headers=auth(token), json={})).status_code == 200

    response = await client.patch(url, headers=auth(token), json={"order_status": "canceled"})
    assert response.status_code == 409, response.text
    assert "розміщені" in response.json()["detail"]
    assert await _status(client, token, url) == "ready"


# ── Завдання ────────────────────────────────────────────────────────────────


async def test_task_can_be_recreated_after_cancel(client: AsyncClient):
    """Скасоване завдання не блокує нове (індекс активного завдання враховує CANCELED)."""
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    url = await _order(client, token, fixture, "5")
    await _post(client, token, url)
    first = await _task(client, token, url)

    async with async_session_maker() as session:
        await session.execute(
            update(WarehouseTask)
            .where(WarehouseTask.id == first["task_id"])
            .values(task_status=TaskStatus.CANCELED)
        )
        await session.commit()

    second = await _task(client, token, url)
    assert second["task_id"] != first["task_id"]
    assert len(second["steps"]) == 1


async def test_partial_quantity_is_rejected(client: AsyncClient):
    """Поки кладемо рівно вміст контейнера; розбіжність - через «Проблема з кроком»."""
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    url = await _order(client, token, fixture, "5")
    await _post(client, token, url)
    task = await _task(client, token, url)
    step = task["steps"][0]
    step_url = f"{TASKS}/{task['task_id']}/steps/{step['step_id']}"
    await client.post(f"{step_url}/scan", headers=auth(token), json={"qr": step["target_shelf_qr"]})

    response = await client.post(f"{step_url}/complete", headers=auth(token), json={"actual_quantity": 3})

    assert response.status_code == 409, response.text
    assert await _available(client, token, fixture) == Decimal("0")
