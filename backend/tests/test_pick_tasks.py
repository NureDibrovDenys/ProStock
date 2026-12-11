"""Завдання на відбір за вихідною накладною: створення, скани, виконання."""

from __future__ import annotations

from decimal import Decimal

import pytest
from httpx import AsyncClient

from tests.utils import (
    ADMIN,
    API,
    MANAGER,
    WORKER,
    auth,
    create_category,
    create_product,
    create_recipient,
    create_supplier,
    create_warehouse_with_shelves,
    login,
    post_and_put_away,
    unique,
)

INBOUND = f"{API}/inbound-orders"
OUTBOUND = f"{API}/outbound-orders"
TASKS = f"{API}/tasks"


async def _fixture(client: AsyncClient, token: str) -> dict:
    warehouse = await create_warehouse_with_shelves()
    category_id = await create_category(client, token)
    product_id = await create_product(client, token, category_id)
    return {
        **warehouse,
        "product_id": product_id,
        "supplier_id": await create_supplier(client, token),
        "recipient_id": await create_recipient(client, token),
    }


async def _stock_in(client: AsyncClient, token: str, fixture: dict, quantity: str) -> None:
    response = await client.post(
        INBOUND,
        headers=auth(token),
        json={
            "supplier_id": fixture["supplier_id"],
            "warehouse_id": fixture["warehouse_id"],
            "invoice_number": unique("INV"),
            "expected_delivery_date": "2026-12-01T00:00:00Z",
            "items": [
                {
                    "product_id": fixture["product_id"],
                    "quantity": quantity,
                    "package_type": "box",
                }
            ],
        },
    )
    assert response.status_code == 201, response.text
    await post_and_put_away(client, token, response.json()["inbound_order_id"])


async def _outbound(client: AsyncClient, token: str, fixture: dict, quantity: str) -> int:
    response = await client.post(
        OUTBOUND,
        headers=auth(token),
        json={
            "recipient_id": fixture["recipient_id"],
            "warehouse_id": fixture["warehouse_id"],
            "planned_shipment_date": "2026-12-05T00:00:00Z",
            "invoice_number": unique("OUT"),
            "items": [
                {
                    "product_id": fixture["product_id"],
                    "quantity": quantity,
                    "package_type": "box",
                }
            ],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["outbound_order_id"]


async def _create_task(client: AsyncClient, token: str, order_id: int) -> dict:
    created = await client.post(
        f"{OUTBOUND}/{order_id}/tasks", headers=auth(token), json={}
    )
    assert created.status_code == 201, created.text
    return created.json()


async def test_pick_task_built_from_lpn_stock(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    await _stock_in(client, token, fixture, "10")
    order_id = await _outbound(client, token, fixture, "6")

    task = await _create_task(client, token, order_id)

    assert task["task_type"] == "picking"
    assert task["inbound_order_id"] is None
    assert task["outbound_order_id"] == order_id
    assert task["invoice_number"].startswith("OUT")
    assert len(task["steps"]) == 1
    step = task["steps"][0]
    assert Decimal(step["planned_quantity"]) == Decimal("6")
    assert step["lpn_qr"]
    assert step["target_shelf_id"] == fixture["shelf_ids"][0]


async def test_outbound_order_gets_single_active_task(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    await _stock_in(client, token, fixture, "10")
    order_id = await _outbound(client, token, fixture, "4")

    await _create_task(client, token, order_id)
    duplicate = await client.post(
        f"{OUTBOUND}/{order_id}/tasks", headers=auth(token), json={}
    )
    assert duplicate.status_code == 422, duplicate.text

    found = await client.get(f"{OUTBOUND}/{order_id}/task", headers=auth(token))
    assert found.status_code == 200, found.text
    assert found.json()["outbound_order_id"] == order_id


async def test_scan_order_and_full_pick_flow(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    await _stock_in(client, token, fixture, "10")
    order_id = await _outbound(client, token, fixture, "6")
    task = await _create_task(client, token, order_id)
    step = task["steps"][0]

    started = await client.post(f"{TASKS}/{task['task_id']}/start", headers=auth(token))
    assert started.status_code == 200, started.text
    step = started.json()["steps"][0]
    base = f"{TASKS}/{task['task_id']}/steps/{step['step_id']}"

    # LPN до полиці сканувати не можна.
    too_early = await client.post(f"{base}/scan", headers=auth(token), json={"qr": step["lpn_qr"]})
    assert too_early.status_code == 409, too_early.text

    # Чужа полиця - помилка.
    wrong = await client.post(f"{base}/scan", headers=auth(token), json={"qr": "NOPE-1"})
    assert wrong.status_code in (404, 409, 422), wrong.text

    shelf = await client.post(
        f"{base}/scan", headers=auth(token), json={"qr": step["target_shelf_qr"]}
    )
    assert shelf.status_code == 200, shelf.text

    lpn = await client.post(f"{base}/scan", headers=auth(token), json={"qr": step["lpn_qr"]})
    assert lpn.status_code == 200, lpn.text

    completed = await client.post(f"{base}/complete", headers=auth(token), json={})
    assert completed.status_code == 200, completed.text
    finished = completed.json()
    assert finished["task_status"] == "completed"
    assert finished["steps"][0]["step_status"] == "completed"

    order = await client.get(f"{OUTBOUND}/{order_id}", headers=auth(token))
    assert order.status_code == 200, order.text
    assert order.json()["order_status"] == "completed"

    stock = await client.get(
        f"{API}/stock",
        headers=auth(token),
        params={"warehouse_id": fixture["warehouse_id"]},
    )
    assert stock.status_code == 200, stock.text
    quantities = {row["product_id"]: Decimal(row["available"]) for row in stock.json()}
    assert quantities[fixture["product_id"]] == Decimal("4.000")


async def test_complete_requires_scans(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    await _stock_in(client, token, fixture, "10")
    order_id = await _outbound(client, token, fixture, "6")
    task = await _create_task(client, token, order_id)
    step = task["steps"][0]
    base = f"{TASKS}/{task['task_id']}/steps/{step['step_id']}"
    await client.post(f"{TASKS}/{task['task_id']}/start", headers=auth(token))

    premature = await client.post(f"{base}/complete", headers=auth(token), json={})
    assert premature.status_code == 409, premature.text


async def test_pick_cannot_exceed_stock(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    await _stock_in(client, token, fixture, "3")
    order_id = await _outbound(client, token, fixture, "5")

    response = await client.post(
        f"{OUTBOUND}/{order_id}/tasks", headers=auth(token), json={}
    )
    assert response.status_code == 422, response.text


async def test_manager_can_create_pick_task(client: AsyncClient) -> None:
    admin_token = await login(client, ADMIN)
    fixture = await _fixture(client, admin_token)
    await _stock_in(client, admin_token, fixture, "10")
    order_id = await _outbound(client, admin_token, fixture, "4")

    manager_token = await login(client, MANAGER)
    response = await client.post(
        f"{OUTBOUND}/{order_id}/tasks", headers=auth(manager_token), json={}
    )
    assert response.status_code == 201, response.text


async def test_worker_cannot_create_pick_task(client: AsyncClient) -> None:
    admin_token = await login(client, ADMIN)
    fixture = await _fixture(client, admin_token)
    await _stock_in(client, admin_token, fixture, "10")
    order_id = await _outbound(client, admin_token, fixture, "4")

    worker_token = await login(client, WORKER)
    response = await client.post(
        f"{OUTBOUND}/{order_id}/tasks", headers=auth(worker_token), json={}
    )
    assert response.status_code == 403, response.text
