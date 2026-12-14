"""Завдання на відбір за вихідною накладною: створення, скани, виконання."""

from __future__ import annotations

from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.core.db import async_session_maker
from app.core.enums import LpnStatus, StockMovementType
from app.stock.models import LpnContainer, StockItem, StockMovement
from app.warehouses.models import Shelf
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

    me = await client.get(f"{API}/auth/me", headers=auth(token))
    assert me.status_code == 200, me.text
    picker_id = me.json()["user_id"]
    assert finished["steps"][0]["completed_by_user_id"] == picker_id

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


async def test_pick_task_is_listed_in_task_queue(client: AsyncClient) -> None:
    # Черга раніше брала лише завдання з прихідною накладною (inner join),
    # і завдання на відбір у ній не з'являлися.
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    await _stock_in(client, token, fixture, "10")
    order_id = await _outbound(client, token, fixture, "4")
    task = await _create_task(client, token, order_id)

    response = await client.get(
        TASKS,
        headers=auth(token),
        params={"warehouse_id": fixture["warehouse_id"], "search": task["invoice_number"]},
    )
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert [item["task_id"] for item in items] == [task["task_id"]]
    assert items[0]["task_type"] == "picking"
    assert items[0]["outbound_order_id"] == order_id
    assert items[0]["invoice_number"] == task["invoice_number"]
    assert items[0]["total_steps"] == len(task["steps"])


async def test_pick_wrong_shelf_is_rejected_with_expected_shelf(client: AsyncClient) -> None:
    # Раніше чужа полиця давала 500 (TypeError у QrMismatchError).
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    await _stock_in(client, token, fixture, "10")
    order_id = await _outbound(client, token, fixture, "4")
    task = await _create_task(client, token, order_id)
    step = task["steps"][0]
    other_qr = unique("QR")
    async with async_session_maker() as session:
        session.add(
            Shelf(
                rack_id=fixture["rack_id"],
                code=f"{fixture['rack_code']}-OTHER",
                qr=other_qr,
                width=Decimal("2"),
                length=Decimal("1"),
                height=Decimal("1"),
                max_weight=Decimal("500"),
                is_occupied=False,
            )
        )
        await session.commit()
    base = f"{TASKS}/{task['task_id']}/steps/{step['step_id']}"

    response = await client.post(f"{base}/scan", headers=auth(token), json={"qr": other_qr})

    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert "Не та полиця" in detail
    assert step["target_shelf_code"] in detail


async def test_scan_with_next_step_returns_its_id(client: AsyncClient) -> None:
    # Із двома кроками скан падав із 500: у відповідь ішов об'єкт кроку, а не id.
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    await _stock_in(client, token, fixture, "5")
    second_product = {
        **fixture,
        "product_id": await create_product(client, token, await create_category(client, token)),
    }
    await _stock_in(client, token, second_product, "5")
    response = await client.post(
        OUTBOUND,
        headers=auth(token),
        json={
            "recipient_id": fixture["recipient_id"],
            "warehouse_id": fixture["warehouse_id"],
            "planned_shipment_date": "2026-12-05T00:00:00Z",
            "invoice_number": unique("OUT"),
            "items": [
                {"product_id": product["product_id"], "quantity": "2", "package_type": "box"}
                for product in (fixture, second_product)
            ],
        },
    )
    assert response.status_code == 201, response.text
    task = await _create_task(client, token, response.json()["outbound_order_id"])
    first, second = sorted(task["steps"], key=lambda step: step["step_order"])
    base = f"{TASKS}/{task['task_id']}/steps/{first['step_id']}"

    for qr in (first["target_shelf_qr"], first["lpn_qr"]):
        response = await client.post(f"{base}/scan", headers=auth(token), json={"qr": qr})
        assert response.status_code == 200, response.text
        assert response.json()["next_step_id"] == second["step_id"]


async def test_first_scan_takes_task_like_start(client: AsyncClient) -> None:
    # Скан без «Взяти в роботу» раніше лише міняв статус, а виконавця не додавав.
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    await _stock_in(client, token, fixture, "10")
    order_id = await _outbound(client, token, fixture, "4")
    task = await _create_task(client, token, order_id)
    assert task["task_status"] == "new" and task["assignees"] == []
    step = task["steps"][0]

    scanned = await client.post(
        f"{TASKS}/{task['task_id']}/steps/{step['step_id']}/scan",
        headers=auth(token),
        json={"qr": step["target_shelf_qr"]},
    )
    assert scanned.status_code == 200, scanned.text

    detail = (await client.get(f"{TASKS}/{task['task_id']}", headers=auth(token))).json()
    assert detail["task_status"] == "in_progress"
    assert len(detail["assignees"]) == 1


async def test_queue_lists_active_before_completed(client: AsyncClient) -> None:
    # Вкладка «Усі» в мобілці просить і активні, і виконані: активні мають іти першими.
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    await _stock_in(client, token, fixture, "10")
    done = await _create_task(client, token, await _outbound(client, token, fixture, "2"))
    step = done["steps"][0]
    await client.post(f"{TASKS}/{done['task_id']}/start", headers=auth(token))
    base = f"{TASKS}/{done['task_id']}/steps/{step['step_id']}"
    for qr in (step["target_shelf_qr"], step["lpn_qr"]):
        assert (await client.post(f"{base}/scan", headers=auth(token), json={"qr": qr})).status_code == 200
    assert (await client.post(f"{base}/complete", headers=auth(token), json={})).status_code == 200
    fresh = await _create_task(client, token, await _outbound(client, token, fixture, "2"))

    response = await client.get(
        TASKS,
        headers=auth(token),
        params={
            "warehouse_id": fixture["warehouse_id"],
            "task_status": ["new", "assigned", "in_progress", "completed"],
        },
    )
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    # Третім - завершене розміщення з _stock_in: воно старіше за відбір.
    assert [item["task_id"] for item in items][:2] == [fresh["task_id"], done["task_id"]]
    assert [item["task_status"] for item in items] == ["new", "completed", "completed"]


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


async def _ready_step(client: AsyncClient, token: str, stock: str, ordered: str) -> tuple[dict, dict, str]:
    """Завдання на відбір з одним кроком, у якого вже відскановано полицю й LPN."""

    fixture = await _fixture(client, token)
    await _stock_in(client, token, fixture, stock)
    order_id = await _outbound(client, token, fixture, ordered)
    task = await _create_task(client, token, order_id)
    started = await client.post(f"{TASKS}/{task['task_id']}/start", headers=auth(token))
    assert started.status_code == 200, started.text
    step = started.json()["steps"][0]
    base = f"{TASKS}/{task['task_id']}/steps/{step['step_id']}"
    for qr in (step["target_shelf_qr"], step["lpn_qr"]):
        scanned = await client.post(f"{base}/scan", headers=auth(token), json={"qr": qr})
        assert scanned.status_code == 200, scanned.text
    fixture["order_id"] = order_id
    return fixture, step, base


async def _shelf_state(fixture: dict, lpn_qr: str) -> tuple[Decimal, LpnContainer]:
    async with async_session_maker() as session:
        on_shelf = sum(
            (
                Decimal(str(row.quantity))
                for row in await session.scalars(
                    select(StockItem).where(StockItem.product_id == fixture["product_id"])
                )
            ),
            Decimal("0"),
        )
        container = await session.scalar(
            select(LpnContainer).where(
                LpnContainer.warehouse_id == fixture["warehouse_id"],
                LpnContainer.qr == lpn_qr,
            )
        )
        assert container is not None
        return on_shelf, container


async def _corrections(fixture: dict) -> list[Decimal]:
    """Кількості рухів типу «корекція» по товару фікстури."""

    async with async_session_maker() as session:
        return [
            Decimal(str(movement.quantity))
            for movement in await session.scalars(
                select(StockMovement).where(
                    StockMovement.product_id == fixture["product_id"],
                    StockMovement.movement_type == StockMovementType.CORRECTION,
                )
            )
        ]


async def test_pick_shortage_is_written_off_by_correction(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture, step, base = await _ready_step(client, token, "10", "6")

    completed = await client.post(
        f"{base}/complete", headers=auth(token), json={"actual_quantity": "4"}
    )
    assert completed.status_code == 200, completed.text
    finished = completed.json()
    done_step = finished["steps"][0]
    assert Decimal(done_step["planned_quantity"]) == Decimal("6")
    assert Decimal(done_step["actual_quantity"]) == Decimal("4")
    assert finished["task_status"] == "completed"

    order = await client.get(f"{OUTBOUND}/{fixture['order_id']}", headers=auth(token))
    assert order.json()["order_status"] == "completed"

    # 10 за обліком: 4 поїхало клієнту, 2 не знайшли - списано корекцією, 4 лишилось.
    on_shelf, container = await _shelf_state(fixture, step["lpn_qr"])
    assert on_shelf == Decimal("4")
    assert Decimal(str(container.quantity)) == Decimal("4")
    assert container.status == LpnStatus.STORED
    assert await _corrections(fixture) == [Decimal("-2")]


async def test_pick_more_than_planned_is_rejected(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture, step, base = await _ready_step(client, token, "10", "6")

    too_many = await client.post(
        f"{base}/complete", headers=auth(token), json={"actual_quantity": "7"}
    )
    assert too_many.status_code == 409, too_many.text

    on_shelf, container = await _shelf_state(fixture, step["lpn_qr"])
    assert on_shelf == Decimal("10")
    assert Decimal(str(container.quantity)) == Decimal("10")


async def test_pick_negative_quantity_is_invalid(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    _, _, base = await _ready_step(client, token, "10", "6")

    negative = await client.post(
        f"{base}/complete", headers=auth(token), json={"actual_quantity": "-1"}
    )
    assert negative.status_code == 422, negative.text


async def test_pick_nothing_found_writes_off_planned(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture, step, base = await _ready_step(client, token, "10", "6")

    completed = await client.post(
        f"{base}/complete", headers=auth(token), json={"actual_quantity": "0"}
    )
    assert completed.status_code == 200, completed.text
    assert Decimal(completed.json()["steps"][0]["actual_quantity"]) == Decimal("0")

    on_shelf, container = await _shelf_state(fixture, step["lpn_qr"])
    assert on_shelf == Decimal("4")
    assert container.status == LpnStatus.STORED
    assert await _corrections(fixture) == [Decimal("-6")]


async def test_whole_lpn_picked_becomes_shipped(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture, step, base = await _ready_step(client, token, "6", "6")

    completed = await client.post(
        f"{base}/complete", headers=auth(token), json={"actual_quantity": "6"}
    )
    assert completed.status_code == 200, completed.text

    on_shelf, container = await _shelf_state(fixture, step["lpn_qr"])
    assert on_shelf == Decimal("0")
    assert Decimal(str(container.quantity)) == Decimal("0")
    assert container.status == LpnStatus.SHIPPED

    # Порожній контейнер не показується у вмісті полиці.
    contents = await client.get(
        f"{API}/warehouses/{fixture['warehouse_id']}/shelves/contents",
        headers=auth(token),
        params={"qr": step["target_shelf_qr"]},
    )
    assert contents.status_code == 200, contents.text
    assert step["lpn_qr"] not in {lpn["qr"] for lpn in contents.json()["lpn_containers"]}


async def test_shortage_empties_box_and_marks_it_shipped(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture, step, base = await _ready_step(client, token, "6", "6")

    completed = await client.post(
        f"{base}/complete", headers=auth(token), json={"actual_quantity": "4"}
    )
    assert completed.status_code == 200, completed.text

    # У коробці за обліком було 6, знайшли 4: решту списано, коробка порожня.
    on_shelf, container = await _shelf_state(fixture, step["lpn_qr"])
    assert on_shelf == Decimal("0")
    assert Decimal(str(container.quantity)) == Decimal("0")
    assert container.status == LpnStatus.SHIPPED
    assert await _corrections(fixture) == [Decimal("-2")]


async def test_full_pick_makes_no_correction(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture, _, base = await _ready_step(client, token, "10", "6")

    completed = await client.post(f"{base}/complete", headers=auth(token), json={})
    assert completed.status_code == 200, completed.text
    assert await _corrections(fixture) == []


async def test_pick_task_creation_is_logged_as_outbound_posting(client: AsyncClient) -> None:
    """Проведення вихідної накладної = формування відбору; дашборд його рахує."""

    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    await _stock_in(client, token, fixture, "10")
    order_id = await _outbound(client, token, fixture, "4")
    task = await _create_task(client, token, order_id)

    dashboard = await client.get(
        f"{API}/warehouses/{fixture['warehouse_id']}/dashboard", headers=auth(token)
    )
    assert dashboard.status_code == 200, dashboard.text
    actions = [op["action"] for op in dashboard.json()["recent_operations"]]
    assert f"Проведено видаткову накладну №{task['invoice_number']}" in actions


async def test_abc_turnover_counts_actually_picked_quantity(client: AsyncClient) -> None:
    """ABC-звіт рахує фактично відібране, а не замовлене у накладній."""

    token = await login(client, ADMIN)
    fixture, _, base = await _ready_step(client, token, "10", "6")

    completed = await client.post(
        f"{base}/complete", headers=auth(token), json={"actual_quantity": "4"}
    )
    assert completed.status_code == 200, completed.text

    report = await client.get(
        f"{API}/reports/turnover-abc",
        headers=auth(token),
        params={"warehouse_id": fixture["warehouse_id"]},
    )
    assert report.status_code == 200, report.text
    shipped = {item["product_id"]: Decimal(item["shipped_quantity"]) for item in report.json()["items"]}
    # Списана нестача (корекція) в оборот не входить.
    assert shipped == {fixture["product_id"]: Decimal("4")}
