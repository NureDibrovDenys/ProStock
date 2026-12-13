"""Резерв місця під LPN, які ще не на полиці, і зарахування однієї партії на полицю.

LPN у статусах PLANNED і RECEIVED займають місце на своїй полиці, хоча залишку
там ще немає: інакше дві накладні, проведені одна за одною, розраховували б на
те саме вільне місце. STORED рахується через залишок, CANCELED - не рахується.
"""
from __future__ import annotations

from decimal import Decimal

from httpx import AsyncClient
from sqlalchemy import select, update

from app.core.db import async_session_maker
from app.core.enums import LpnStatus
from app.stock import service as stock_service
from app.stock.models import LpnContainer, StockMovement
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
STOCK = f"{API}/stock"

# Полиця 2 м³ / 500 кг; коробка 0,05 м³ / 10 кг: по об'єму влазить 40 шт.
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


async def _draft_order(client: AsyncClient, token: str, fixture: dict, quantity: str) -> dict:
    response = await client.post(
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
    assert response.status_code == 201, response.text
    return response.json()


async def _reserve(fixture: dict, order: dict, shelf_id: int, quantity: str, status: LpnStatus) -> int:
    async with async_session_maker() as session:
        container = LpnContainer(
            warehouse_id=fixture["warehouse_id"],
            inbound_order_item_id=order["items"][0]["item_id"],
            shelf_id=shelf_id,
            quantity=Decimal(quantity),
            qr=unique("LPN-TEST"),
            status=status,
        )
        session.add(container)
        await session.commit()
        return container.id


async def _plan(client: AsyncClient, token: str, fixture: dict, quantity: str) -> dict:
    response = await client.post(
        f"{INBOUND}/capacity-check",
        headers=auth(token),
        params={"warehouse_id": fixture["warehouse_id"]},
        json=[{"product_id": fixture["product_id"], "quantity": quantity, "package_type": "box"}],
    )
    assert response.status_code == 200, response.text
    return response.json()


async def test_planned_lpn_reserves_its_shelf(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    order = await _draft_order(client, token, fixture, "40")
    a1, a2 = fixture["shelf_ids"]

    before = await _plan(client, token, fixture, "5")
    await _reserve(fixture, order, a1, "40", LpnStatus.PLANNED)
    after = await _plan(client, token, fixture, "5")

    # A-1 повністю зайнята резервом: нова партія йде на A-2, вільного місця менше на 2 м³
    assert [p["shelf_id"] for p in after["placements"]] == [a2]
    assert Decimal(str(before["free_m3"])) - Decimal(str(after["free_m3"])) == Decimal("2")


async def test_received_lpn_still_reserves(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    order = await _draft_order(client, token, fixture, "40")
    a1, a2 = fixture["shelf_ids"]

    await _reserve(fixture, order, a1, "40", LpnStatus.RECEIVED)

    assert [p["shelf_id"] for p in (await _plan(client, token, fixture, "5"))["placements"]] == [a2]


async def test_canceled_and_stored_lpn_do_not_reserve(client: AsyncClient):
    """CANCELED звільняє місце; STORED уже враховано залишком, двічі не рахуємо."""
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    order = await _draft_order(client, token, fixture, "40")
    a1, _ = fixture["shelf_ids"]

    lpn_id = await _reserve(fixture, order, a1, "40", LpnStatus.PLANNED)
    async with async_session_maker() as session:
        await session.execute(
            update(LpnContainer).where(LpnContainer.id == lpn_id).values(status=LpnStatus.CANCELED)
        )
        await session.commit()
    await _reserve(fixture, order, a1, "40", LpnStatus.STORED)

    result = await _plan(client, token, fixture, "5")
    assert [p["shelf_id"] for p in result["placements"]] == [a1]
    assert Decimal(str(result["free_m3"])) == Decimal(str(result["total_m3"]))


async def test_posting_reserved_shelf_goes_elsewhere(client: AsyncClient):
    """Проведення бачить резерв так само, як і пробний план."""
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    reserved_order = await _draft_order(client, token, fixture, "40")
    a1, a2 = fixture["shelf_ids"]
    await _reserve(fixture, reserved_order, a1, "40", LpnStatus.PLANNED)

    order = await _draft_order(client, token, fixture, "10")
    posted = await client.post(f"{INBOUND}/{order['inbound_order_id']}/post", headers=auth(token))

    assert posted.status_code == 200, posted.text
    assert [p["shelf_id"] for p in posted.json()["placements"]] == [a2]



async def test_store_on_shelf_adds_stock_and_movement(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    a1, _ = fixture["shelf_ids"]

    order = await _draft_order(client, token, fixture, "7")
    order_id = order["inbound_order_id"]

    for quantity in ("3", "4"):
        lpn_id = await _reserve(
            fixture,
            order,
            a1,
            quantity,
            LpnStatus.STORED,
        )

        async with async_session_maker() as session:
            await stock_service.store_on_shelf(
                session,
                fixture["warehouse_id"],
                product_id=fixture["product_id"],
                package_type="box",
                shelf_id=a1,
                quantity=Decimal(quantity),
                lpn_container_id=lpn_id,
                order_id=order_id,
            )
            await session.commit()

    stock = await client.get(
        STOCK,
        headers=auth(token),
        params={
            "warehouse_id": fixture["warehouse_id"],
            "product_ids": fixture["product_id"],
        },
    )

    assert stock.status_code == 200, stock.text
    assert Decimal(stock.json()[0]["available"]) == Decimal("7")

    async with async_session_maker() as session:
        movements = (
            await session.scalars(
                select(StockMovement.quantity).where(
                    StockMovement.destination_shelf_id == a1,
                    StockMovement.product_id == fixture["product_id"],
                )
            )
        ).all()

    assert sorted(Decimal(str(m)) for m in movements) == [
        Decimal("3"),
        Decimal("4"),
    ]


async def _lpn_statuses(client: AsyncClient, token: str, order: dict) -> list[str]:
    response = await client.get(f"{INBOUND}/{order['inbound_order_id']}/lpn-containers", headers=auth(token))
    assert response.status_code == 200, response.text
    return [container["status"] for container in response.json()]


async def test_posting_creates_planned_lpn_that_becomes_stored(client: AsyncClient):
    """Проведення: LPN «planned» і місце в резерві; після кроку комірника - «stored»."""
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    order = await _draft_order(client, token, fixture, "5")
    order_id = order["inbound_order_id"]

    posted = await client.post(f"{INBOUND}/{order_id}/post", headers=auth(token))
    assert posted.status_code == 200, posted.text
    assert await _lpn_statuses(client, token, order) == ["planned"]

    task = await client.post(f"{INBOUND}/{order_id}/tasks", headers=auth(token), json={})
    assert task.status_code == 201, task.text
    await put_away_task(client, token, task.json())

    assert await _lpn_statuses(client, token, order) == ["stored"]
    # Резерв перетворився на залишок, а не додався до нього: полиця зайнята один раз
    plan = await _plan(client, token, fixture, "1")
    assert Decimal(str(plan["total_m3"])) - Decimal(str(plan["free_m3"])) == Decimal("0.25")
