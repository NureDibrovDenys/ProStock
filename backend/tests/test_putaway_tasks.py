"""Завдання комірника: створення з накладної, черга, сканування, виконання."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from httpx import AsyncClient
from sqlalchemy import select

from app.core.db import async_session_maker
from app.core.enums import OrderStatus, StockMovementType
from app.orders.models import OutboundOrder, OutboundOrderItem
from app.stock.models import StockMovement
from app.warehouses.models import Shelf
from tests.utils import (
    ADMIN,
    API,
    auth,
    create_category,
    create_product,
    create_supplier,
    create_recipient,
    create_warehouse_with_racks,
    login,
    scan_step,
    unique,
)

INBOUND = f"{API}/inbound-orders"
TASKS = f"{API}/tasks"

SHELF = {"width": "2", "length": "1", "height": "1", "max_weight": "500"}
PRODUCT = {"width": 0.5, "length": 0.5, "height": 0.2, "weight": 10.0, "unit_of_measure": "box"}
STOREKEEPER_PASSWORD = "Worker12345"


async def _create_storekeeper(client: AsyncClient, token: str, warehouse_id: int) -> tuple[str, str]:
    email = f"{unique('sk')}@prostock.com"
    response = await client.post(
        f"{API}/users",
        headers=auth(token),
        json={
            "first_name": "Іван",
            "last_name": "Комірник",
            "user_email": email,
            "password": STOREKEEPER_PASSWORD,
            "role": "storekeeper",
            "warehouse_id": warehouse_id,
        },
    )
    assert response.status_code == 201, response.text
    return email, STOREKEEPER_PASSWORD


async def _fixture(client: AsyncClient, token: str, *, racks: int = 2) -> dict:
    warehouse = await create_warehouse_with_racks(
        [
            {"code": f"R{index}", "shelves": [dict(SHELF, code=f"R{index}-1"), dict(SHELF, code=f"R{index}-2")]}
            for index in range(1, racks + 1)
        ]
    )
    category_id = await create_category(client, token)
    return {
        **warehouse,
        "category_id": category_id,
        "product_id": await create_product(client, token, category_id, name="Коробка", **PRODUCT),
        "supplier_id": await create_supplier(client, token),
    }


async def _completed_inbound(client: AsyncClient, token: str, fixture: dict, quantity: str = "5") -> int:
    """Проведена накладна: місце зарезервоване, товар чекає завдання комірника."""
    created = await client.post(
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
    assert created.status_code == 201, created.text
    order_id = created.json()["inbound_order_id"]
    posted = await client.post(f"{INBOUND}/{order_id}/post", headers=auth(token))
    assert posted.status_code == 200, posted.text
    return order_id


async def _create_task(client: AsyncClient, token: str, order_id: int, **payload) -> dict:
    response = await client.post(
        f"{INBOUND}/{order_id}/tasks",
        headers=auth(token),
        json=payload or {},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _shelf_qr(shelf_id: int) -> str:
    async with async_session_maker() as session:
        shelf = await session.get(Shelf, shelf_id)
    assert shelf is not None
    return shelf.qr


async def _available(client: AsyncClient, token: str, fixture: dict) -> Decimal:
    response = await client.get(
        f"{API}/stock",
        headers=auth(token),
        params={"warehouse_id": fixture["warehouse_id"], "product_ids": fixture["product_id"]},
    )
    assert response.status_code == 200, response.text
    rows = response.json()
    return Decimal(rows[0]["available"]) if rows else Decimal("0")


# ── Створення завдання ──────────────────────────────────────────────────────


async def test_create_task_from_confirmed_order(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    order_id = await _completed_inbound(client, token, fixture)

    task = await _create_task(client, token, order_id, notes="Розкласти на полиці")

    assert task["inbound_order_id"] == order_id
    assert task["warehouse_id"] == fixture["warehouse_id"]
    assert task["task_status"] == "new"
    assert task["notes"] == "Розкласти на полиці"
    assert len(task["steps"]) == 1
    step = task["steps"][0]
    assert Decimal(step["planned_quantity"]) == Decimal("5.00")
    assert step["step_status"] == "pending"
    assert step["step_order"] == 0
    assert step["target_shelf_id"] in fixture["racks"][0]["shelf_ids"] + fixture["racks"][1]["shelf_ids"]


async def test_duplicate_task_is_rejected(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    order_id = await _completed_inbound(client, token, fixture)

    await _create_task(client, token, order_id)
    duplicate = await client.post(f"{INBOUND}/{order_id}/tasks", headers=auth(token), json={})

    assert duplicate.status_code == 409, duplicate.text


async def test_task_requires_completed_order(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)

    created = await client.post(
        INBOUND,
        headers=auth(token),
        json={
            "supplier_id": fixture["supplier_id"],
            "warehouse_id": fixture["warehouse_id"],
            "invoice_number": unique("INV"),
            "expected_delivery_date": "2026-12-01T00:00:00Z",
            "items": [{"product_id": fixture["product_id"], "quantity": "1", "package_type": "box"}],
        },
    )
    assert created.status_code == 201, created.text

    response = await client.post(
        f"{INBOUND}/{created.json()['inbound_order_id']}/tasks",
        headers=auth(token),
        json={},
    )
    assert response.status_code == 409, response.text


async def test_task_can_be_assigned_to_storekeeper(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    order_id = await _completed_inbound(client, token, fixture)
    email, _ = await _create_storekeeper(client, token, fixture["warehouse_id"])

    users = await client.get(f"{API}/users", headers=auth(token), params={"page_size": 100})
    storekeeper_id = next(item["user_id"] for item in users.json()["items"] if item["user_email"] == email)

    task = await _create_task(client, token, order_id, assignee_user_ids=[storekeeper_id])

    assert task["task_status"] == "assigned"
    assert [assignee["user_id"] for assignee in task["assignees"]] == [storekeeper_id]


# ── Черга та деталі ─────────────────────────────────────────────────────────


async def test_storekeeper_queue_and_details(client: AsyncClient):
    admin_token = await login(client, ADMIN)
    fixture = await _fixture(client, token=admin_token)
    order_id = await _completed_inbound(client, admin_token, fixture)
    task = await _create_task(client, admin_token, order_id)

    credentials = await _create_storekeeper(client, admin_token, fixture["warehouse_id"])
    worker_token = await login(client, credentials)

    queue = await client.get(f"{TASKS}", headers=auth(worker_token))
    assert queue.status_code == 200, queue.text
    assert queue.json()["total"] == 1
    assert queue.json()["items"][0]["task_id"] == task["task_id"]

    details = await client.get(f"{TASKS}/{task['task_id']}", headers=auth(worker_token))
    assert details.status_code == 200, details.text
    assert details.json()["steps"][0]["step_id"] == task["steps"][0]["step_id"]


async def test_storekeeper_cannot_read_foreign_warehouse_task(client: AsyncClient):
    admin_token = await login(client, ADMIN)
    first = await _fixture(client, admin_token)
    second = await _fixture(client, admin_token)
    order_id = await _completed_inbound(client, admin_token, first)
    task = await _create_task(client, admin_token, order_id)

    credentials = await _create_storekeeper(client, admin_token, second["warehouse_id"])
    worker_token = await login(client, credentials)

    response = await client.get(f"{TASKS}/{task['task_id']}", headers=auth(worker_token))
    assert response.status_code == 403, response.text

    missing = await client.get(f"{TASKS}/999999", headers=auth(worker_token))
    assert missing.status_code == 404, missing.text


# ── Виконання: старт, сканування, підтвердження ─────────────────────────────


async def test_start_scan_and_complete_flow(client: AsyncClient):
    admin_token = await login(client, ADMIN)
    fixture = await _fixture(client, admin_token)
    order_id = await _completed_inbound(client, admin_token, fixture)
    task = await _create_task(client, admin_token, order_id)
    step = task["steps"][0]

    credentials = await _create_storekeeper(client, admin_token, fixture["warehouse_id"])
    worker_token = await login(client, credentials)

    started = await client.post(f"{TASKS}/{task['task_id']}/start", headers=auth(worker_token))
    assert started.status_code == 200, started.text
    assert started.json()["task_status"] == "in_progress"
    assert started.json()["started_at"] is not None

    stock_before = await _available(client, admin_token, fixture)
    step_url = f"{TASKS}/{task['task_id']}/steps/{step['step_id']}"

    # Полиця до LPN - не можна
    shelf_first = await client.post(
        f"{step_url}/scan", headers=auth(worker_token), json={"qr": step["target_shelf_qr"]}
    )
    assert shelf_first.status_code == 409, shelf_first.text
    assert "LPN" in shelf_first.json()["detail"]

    accepted = await client.post(f"{step_url}/lpn", headers=auth(worker_token), json={"qr": step["lpn_qr"]})
    assert accepted.status_code == 200, accepted.text
    body = accepted.json()
    assert body["lpn_qr"] == step["lpn_qr"]
    assert body["lpn_status"] == "received"
    assert body["product_name"] == "Коробка"
    assert Decimal(body["planned_quantity"]) == Decimal("5.00")
    assert body["target_shelf_code"] == step["target_shelf_code"]
    assert body["target_rack_code"] == step["target_rack_code"]

    target_shelf_id = step["target_shelf_id"]
    wrong_shelf_id = next(
        shelf_id
        for rack in fixture["racks"]
        for shelf_id in rack["shelf_ids"]
        if shelf_id != target_shelf_id
    )
    wrong_qr = await _shelf_qr(wrong_shelf_id)
    mismatch = await client.post(
        f"{TASKS}/{task['task_id']}/steps/{step['step_id']}/scan",
        headers=auth(worker_token),
        json={"qr": wrong_qr},
    )
    assert mismatch.status_code == 409, mismatch.text
    assert "не відповідає" in mismatch.json()["detail"]

    unknown = await client.post(
        f"{TASKS}/{task['task_id']}/steps/{step['step_id']}/scan",
        headers=auth(worker_token),
        json={"qr": "QR-DOES-NOT-EXIST"},
    )
    assert unknown.status_code == 404, unknown.text

    right_qr = await _shelf_qr(target_shelf_id)
    matched = await client.post(
        f"{TASKS}/{task['task_id']}/steps/{step['step_id']}/scan",
        headers=auth(worker_token),
        json={"qr": right_qr},
    )
    assert matched.status_code == 200, matched.text
    assert matched.json()["matched"] is True
    assert matched.json()["shelf_id"] == target_shelf_id
    assert matched.json()["next_step_id"] is None

    completed = await client.post(
        f"{TASKS}/{task['task_id']}/steps/{step['step_id']}/complete",
        headers=auth(worker_token),
        json={"actual_quantity": 5},
    )
    assert completed.status_code == 200, completed.text
    body = completed.json()
    assert body["task_status"] == "completed"
    assert body["completed_at"] is not None
    assert body["steps"][0]["step_status"] == "completed"
    assert Decimal(body["steps"][0]["actual_quantity"]) == Decimal("5.00")

    # Проведення лише резервує місце; на полицю товар потрапляє з підтвердженням кроку
    assert await _available(client, admin_token, fixture) == stock_before + Decimal("5")
    order = await client.get(f"{INBOUND}/{order_id}", headers=auth(admin_token))
    assert order.json()["order_status"] == "completed"


async def test_step_cannot_be_completed_without_scans(client: AsyncClient):
    admin_token = await login(client, ADMIN)
    fixture = await _fixture(client, admin_token)
    order_id = await _completed_inbound(client, admin_token, fixture)
    task = await _create_task(client, admin_token, order_id)
    step = task["steps"][0]
    step_url = f"{TASKS}/{task['task_id']}/steps/{step['step_id']}"

    no_scans = await client.post(f"{step_url}/complete", headers=auth(admin_token), json={})
    assert no_scans.status_code == 409, no_scans.text
    assert "LPN" in no_scans.json()["detail"]

    accepted = await client.post(f"{step_url}/lpn", headers=auth(admin_token), json={"qr": step["lpn_qr"]})
    assert accepted.status_code == 200, accepted.text

    no_shelf = await client.post(f"{step_url}/complete", headers=auth(admin_token), json={})
    assert no_shelf.status_code == 409, no_shelf.text
    assert "полиці" in no_shelf.json()["detail"]
    assert await _available(client, admin_token, fixture) == Decimal("0")


async def test_lpn_step_without_target_shelf_does_not_take_scanned_one(client: AsyncClient):
    """Крок з LPN ставиться лише на зарезервовану полицю; іншу полицю сканування не призначає."""
    admin_token = await login(client, ADMIN)
    fixture = await _fixture(client, admin_token)
    order_id = await _completed_inbound(client, admin_token, fixture)
    task = await _create_task(client, admin_token, order_id)
    step = task["steps"][0]
    step_url = f"{TASKS}/{task['task_id']}/steps/{step['step_id']}"

    async with async_session_maker() as session:
        from app.tasks.models import WarehouseTaskStep

        db_step = await session.get(WarehouseTaskStep, step["step_id"])
        assert db_step is not None
        db_step.target_shelf_id = None
        await session.commit()

    accepted = await client.post(f"{step_url}/lpn", headers=auth(admin_token), json={"qr": step["lpn_qr"]})
    assert accepted.status_code == 200, accepted.text

    chosen_shelf_id = fixture["racks"][1]["shelf_ids"][0]
    response = await client.post(
        f"{step_url}/scan", headers=auth(admin_token), json={"qr": await _shelf_qr(chosen_shelf_id)}
    )
    assert response.status_code == 409, response.text

    details = await client.get(f"{TASKS}/{task['task_id']}", headers=auth(admin_token))
    assert details.json()["steps"][0]["target_shelf_id"] is None
    assert details.json()["steps"][0]["shelf_confirmed_at"] is None


async def test_completed_task_cannot_be_started_again(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    order_id = await _completed_inbound(client, token, fixture)
    task = await _create_task(client, token, order_id)
    step = task["steps"][0]

    await scan_step(client, token, task["task_id"], step)
    completed = await client.post(
        f"{TASKS}/{task['task_id']}/steps/{step['step_id']}/complete",
        headers=auth(token),
        json={},
    )
    assert completed.json()["task_status"] == "completed"

    again = await client.post(f"{TASKS}/{task['task_id']}/start", headers=auth(token))
    assert again.status_code == 409, again.text


# ── Сканування LPN ──────────────────────────────────────────────────────────


async def test_lpn_scan_is_idempotent_and_recorded(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    order_id = await _completed_inbound(client, token, fixture)
    task = await _create_task(client, token, order_id)
    step = task["steps"][0]
    step_url = f"{TASKS}/{task['task_id']}/steps/{step['step_id']}"

    first = await client.post(f"{step_url}/lpn", headers=auth(token), json={"qr": step["lpn_qr"]})
    assert first.status_code == 200, first.text
    again = await client.post(f"{step_url}/lpn", headers=auth(token), json={"qr": step["lpn_qr"]})
    assert again.status_code == 200, again.text
    assert again.json()["lpn_accepted_at"] == first.json()["lpn_accepted_at"]

    details = (await client.get(f"{TASKS}/{task['task_id']}", headers=auth(token))).json()
    assert details["task_status"] == "in_progress"
    db_step = details["steps"][0]
    assert db_step["lpn_status"] == "received"
    assert db_step["lpn_accepted_at"] is not None
    assert db_step["shelf_confirmed_at"] is None

    shelf = await client.post(f"{step_url}/scan", headers=auth(token), json={"qr": step["target_shelf_qr"]})
    assert shelf.status_code == 200, shelf.text
    details = (await client.get(f"{TASKS}/{task['task_id']}", headers=auth(token))).json()
    assert details["steps"][0]["shelf_confirmed_at"] is not None


async def test_lpn_scan_rejects_foreign_shelf_and_unknown_codes(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    task = await _create_task(client, token, await _completed_inbound(client, token, fixture))
    other_task = await _create_task(client, token, await _completed_inbound(client, token, fixture, quantity="2"))
    step = task["steps"][0]
    foreign_qr = other_task["steps"][0]["lpn_qr"]
    step_url = f"{TASKS}/{task['task_id']}/steps/{step['step_id']}"

    foreign = await client.post(f"{step_url}/lpn", headers=auth(token), json={"qr": foreign_qr})
    assert foreign.status_code == 409, foreign.text
    assert step["lpn_qr"] in foreign.json()["detail"]
    assert foreign_qr in foreign.json()["detail"]

    shelf = await client.post(f"{step_url}/lpn", headers=auth(token), json={"qr": step["target_shelf_qr"]})
    assert shelf.status_code == 409, shelf.text
    assert "Спершу відскануйте LPN" in shelf.json()["detail"]

    unknown = await client.post(f"{step_url}/lpn", headers=auth(token), json={"qr": "LPN-DOES-NOT-EXIST"})
    assert unknown.status_code == 404, unknown.text

    details = (await client.get(f"{TASKS}/{task['task_id']}", headers=auth(token))).json()
    assert details["steps"][0]["lpn_accepted_at"] is None
    assert details["steps"][0]["lpn_status"] == "planned"


async def test_scans_are_rejected_for_canceled_task(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    order_id = await _completed_inbound(client, token, fixture)
    task = await _create_task(client, token, order_id)
    step = task["steps"][0]
    step_url = f"{TASKS}/{task['task_id']}/steps/{step['step_id']}"

    canceled = await client.patch(f"{INBOUND}/{order_id}", headers=auth(token), json={"order_status": "canceled"})
    assert canceled.status_code == 200, canceled.text

    for action, qr in (("lpn", step["lpn_qr"]), ("scan", step["target_shelf_qr"])):
        response = await client.post(f"{step_url}/{action}", headers=auth(token), json={"qr": qr})
        assert response.status_code == 409, (action, response.text)
    complete = await client.post(f"{step_url}/complete", headers=auth(token), json={})
    assert complete.status_code == 409, complete.text


async def test_step_cannot_be_completed_twice(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    # Два кроки, щоб після першого підтвердження завдання лишалося відкритим
    order_id = await _completed_inbound(client, token, fixture, quantity="50")
    task = await _create_task(client, token, order_id)
    assert len(task["steps"]) >= 2
    step = task["steps"][0]
    step_url = f"{TASKS}/{task['task_id']}/steps/{step['step_id']}"

    await scan_step(client, token, task["task_id"], step)
    first = await client.post(f"{step_url}/complete", headers=auth(token), json={})
    assert first.status_code == 200, first.text
    stock_after_first = await _available(client, token, fixture)

    second = await client.post(f"{step_url}/complete", headers=auth(token), json={})
    assert second.status_code == 409, second.text
    rescan = await client.post(f"{step_url}/lpn", headers=auth(token), json={"qr": step["lpn_qr"]})
    assert rescan.status_code == 409, rescan.text
    assert await _available(client, token, fixture) == stock_after_first


# ── Пріоритезація кроків ────────────────────────────────────────────────────


async def test_steps_follow_abc_priority(client: AsyncClient):
    token = await login(client, ADMIN)
    warehouse = await create_warehouse_with_racks([{"code": "A", "shelves": [dict(SHELF, code="A-1")]}])
    category_id = await create_category(client, token)
    fast_product = await create_product(client, token, category_id, name="Ходовий", **PRODUCT)
    slow_product = await create_product(client, token, category_id, name="Повільний", **PRODUCT)
    supplier_id = await create_supplier(client, token)
    recipient_id = await create_recipient(client, token)
    me = (await client.get(f"{API}/auth/me", headers=auth(token))).json()

    # Історія відвантажень: ходовий товар продавався, повільний - ні
    async with async_session_maker() as session:
        outbound = OutboundOrder(
            recipient_id=recipient_id,
            warehouse_id=warehouse["warehouse_id"],
            invoice_number=unique("OUT"),
            planned_shipment_date=datetime.now(tz=timezone.utc),
            order_status=OrderStatus.COMPLETED,
            created_by_user_id=me["user_id"],
            created_at=datetime.now(tz=timezone.utc) - timedelta(days=1),
        )
        session.add(outbound)
        await session.flush()
        session.add(
            OutboundOrderItem(
                outbound_order_id=outbound.id,
                product_id=fast_product,
                quantity=Decimal("100"),
                package_type="box",
            )
        )
        # Оборот для ABC береться з журналу руху: фактичне відвантаження.
        session.add(
            StockMovement(
                product_id=fast_product,
                warehouse_id=warehouse["warehouse_id"],
                source_shelf_id=warehouse["racks"][0]["shelf_ids"][0],
                quantity=Decimal("-100"),
                movement_type=StockMovementType.OUTBOUND_ORDER,
                order_id=outbound.id,
                created_by_user_id=me["user_id"],
            )
        )
        await session.commit()

    created = await client.post(
        INBOUND,
        headers=auth(token),
        json={
            "supplier_id": supplier_id,
            "warehouse_id": warehouse["warehouse_id"],
            "invoice_number": unique("INV"),
            "expected_delivery_date": "2026-12-01T00:00:00Z",
            "items": [
                {"product_id": slow_product, "quantity": "1", "package_type": "box"},
                {"product_id": fast_product, "quantity": "1", "package_type": "box"},
            ],
        },
    )
    assert created.status_code == 201, created.text
    order_id = created.json()["inbound_order_id"]
    posted = await client.post(f"{INBOUND}/{order_id}/post", headers=auth(token))
    assert posted.status_code == 200, posted.text

    task = await _create_task(client, token, order_id)
    ordered_products = [step["product_id"] for step in task["steps"]]

    assert ordered_products[0] == fast_product, task["steps"]
    assert [step["step_order"] for step in task["steps"]] == [0, 1]
