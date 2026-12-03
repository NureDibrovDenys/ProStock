"""Створення завдання з проведеної накладної: відсутність дублів і коректний облік залишків.

Залишок з'являється лише після підтвердження кроку: проведення резервує місце,
завдання лише описує, що й куди покласти.
"""
from __future__ import annotations

import asyncio
from decimal import Decimal

from httpx import AsyncClient
from sqlalchemy import func, select

from app.core.db import async_session_maker
from app.tasks.models import WarehouseTask
from tests.test_putaway_tasks import (
    INBOUND,
    TASKS,
    _available,
    _completed_inbound,
    _create_storekeeper,
    _create_task,
    _fixture,
    _shelf_qr,
)
from tests.utils import ADMIN, MANAGER, auth, login, unique


async def _task_count(order_id: int) -> int:
    async with async_session_maker() as session:
        return await session.scalar(
            select(func.count()).select_from(WarehouseTask).where(WarehouseTask.inbound_order_id == order_id)
        )


#створення
async def test_task_steps_match_posted_order(client: AsyncClient):
    token = await login(client, ADMIN)
    fx = await _fixture(client, token)
    order_id = await _completed_inbound(client, token, fx, quantity="7")

    task = await _create_task(client, token, order_id)
    assert task["task_status"] == "new"
    assert len(task["steps"]) == 1
    step = task["steps"][0]
    assert step["product_id"] == fx["product_id"]
    assert Decimal(step["planned_quantity"]) == Decimal("7")
    assert Decimal(step["actual_quantity"]) == Decimal("0")
    assert step["target_shelf_id"] is not None
    # комірник бачить, куди нести: код полиці, стелажа і QR для звірки під час сканування
    assert step["target_shelf_code"] and step["target_rack_code"]
    assert step["target_shelf_qr"] == await _shelf_qr(step["target_shelf_id"])

    # менеджер бачить статус завдання з картки накладної
    by_order = await client.get(f"{INBOUND}/{order_id}/task", headers=auth(token))
    assert by_order.status_code == 200, by_order.text
    assert by_order.json()["task_id"] == task["task_id"]
async def test_task_for_draft_or_missing_order_is_rejected(client: AsyncClient):
    token = await login(client, ADMIN)
    fx = await _fixture(client, token)
    draft = await client.post(INBOUND, headers=auth(token), json={
        "supplier_id": fx["supplier_id"], "warehouse_id": fx["warehouse_id"],
        "invoice_number": unique("INV"), "expected_delivery_date": "2026-12-10T00:00:00Z",
        "items": [{"product_id": fx["product_id"], "quantity": "1", "package_type": "box"}],
    })
    draft_id = draft.json()["inbound_order_id"]

    assert (await client.post(f"{INBOUND}/{draft_id}/tasks", headers=auth(token), json={})).status_code == 409
    assert (await client.post(f"{INBOUND}/999999/tasks", headers=auth(token), json={})).status_code == 404
    assert await _task_count(draft_id) == 0

async def test_only_staff_of_the_warehouse_can_create_task(client: AsyncClient):
    admin = await login(client, ADMIN)
    fx = await _fixture(client, admin)
    order_id = await _completed_inbound(client, admin, fx)

    manager = await login(client, MANAGER)
    foreign = await client.post(f"{INBOUND}/{order_id}/tasks", headers=auth(manager), json={})
    assert foreign.status_code == 403, foreign.text

    worker = await login(client, await _create_storekeeper(client, admin, fx["warehouse_id"]))
    own_worker = await client.post(f"{INBOUND}/{order_id}/tasks", headers=auth(worker), json={})
    assert own_worker.status_code == 403, own_worker.text

    assert await _task_count(order_id) == 0

#дублювання
async def test_second_task_for_same_order_is_rejected(client: AsyncClient):
    token = await login(client, ADMIN)
    fx = await _fixture(client, token)
    order_id = await _completed_inbound(client, token, fx)

    await _create_task(client, token, order_id)
    duplicate = await client.post(f"{INBOUND}/{order_id}/tasks", headers=auth(token), json={})

    assert duplicate.status_code == 409, duplicate.text
    assert await _task_count(order_id) == 1


async def test_parallel_requests_create_only_one_task(client: AsyncClient):
    token = await login(client, ADMIN)
    fx = await _fixture(client, token)
    order_id = await _completed_inbound(client, token, fx)

    responses = await asyncio.gather(
        *(client.post(f"{INBOUND}/{order_id}/tasks", headers=auth(token), json={}) for _ in range(3))
    )

    assert sorted(r.status_code for r in responses) == [201, 409, 409], [r.text for r in responses]
    assert await _task_count(order_id) == 1

#облік залишків
async def test_posting_and_task_creation_do_not_add_stock(client: AsyncClient):
    """Товар зараховується на полицю лише підтвердженням кроку, а не проведенням чи створенням завдання."""
    token = await login(client, ADMIN)
    fx = await _fixture(client, token)
    order_id = await _completed_inbound(client, token, fx, quantity="5")
    assert await _available(client, token, fx) == Decimal("0")

    await _create_task(client, token, order_id)
    assert await _available(client, token, fx) == Decimal("0")

async def test_step_by_step_completion_does_not_double_stock(client: AsyncClient):
    admin = await login(client, ADMIN)
    fx = await _fixture(client, admin)
    order_id = await _completed_inbound(client, admin, fx, quantity="5")
    task = await _create_task(client, admin, order_id)
    step = task["steps"][0]

    worker = await login(client, await _create_storekeeper(client, admin, fx["warehouse_id"]))
    assert (await client.post(f"{TASKS}/{task['task_id']}/start", headers=auth(worker))).status_code == 200
    lpn = await client.post(
        f"{TASKS}/{task['task_id']}/steps/{step['step_id']}/lpn",
        headers=auth(worker), json={"qr": step["lpn_qr"]},
    )
    assert lpn.status_code == 200, lpn.text
    scan = await client.post(
        f"{TASKS}/{task['task_id']}/steps/{step['step_id']}/scan",
        headers=auth(worker), json={"qr": await _shelf_qr(step["target_shelf_id"])},
    )
    assert scan.status_code == 200, scan.text
    done = await client.post(
        f"{TASKS}/{task['task_id']}/steps/{step['step_id']}/complete", headers=auth(worker), json={"actual_quantity": 5}
    )
    assert done.status_code == 200, done.text
    assert done.json()["task_status"] == "completed"

    assert await _available(client, admin, fx) == Decimal("5")


async def test_task_cannot_be_closed_in_bulk_without_scans(client: AsyncClient):
    """Закриття всього завдання одним запитом прибране: воно обходило сканування й LPN."""
    admin = await login(client, ADMIN)
    fx = await _fixture(client, admin)
    order_id = await _completed_inbound(client, admin, fx, quantity="5")
    task = await _create_task(client, admin, order_id)

    done = await client.post(f"{TASKS}/{task['task_id']}/complete", headers=auth(admin), json={})

    assert done.status_code in (404, 405), done.text
    assert await _available(client, admin, fx) == Decimal("0")