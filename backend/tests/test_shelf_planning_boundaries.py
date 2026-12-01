"""Пробний підбір полиць: граничні значення, неактивні полиці, відсутність побічних змін.

Перевіряємо POST /inbound-orders/capacity-check:
- габарити, вага й об'єм рівно на межі полиці та на крок понад межу;
- неактивні полиці (з нуля, з наявним залишком, після деактивації та повторної активації);
- пробний підбір не змінює залишки, рухи, LPN, накладні та блокування.
"""
from __future__ import annotations

import asyncio
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select, update

from app.core.db import Base, async_session_maker
from app.core.enums import ShelfStatus
from app.orders.models import InboundOrder
from app.stock.models import StockItem, StockMovement
from app.warehouses.models import Shelf
from tests.utils import (
    ADMIN,
    API,
    auth,
    create_category,
    create_product,
    create_supplier,
    create_warehouse_with_racks,
    login,
    unique,
)

INBOUND = f"{API}/inbound-orders"

# Полиця 2 x 1 x 1 м (2 м³), до 100 кг.
SHELF = {"width": "2", "length": "1", "height": "1", "max_weight": "100"}


async def _setup(client: AsyncClient, racks: list[dict], **product) -> dict:
    token = await login(client, ADMIN)
    warehouse = await create_warehouse_with_racks(racks)
    category_id = await create_category(client, token)
    payload = {"width": 1.0, "length": 1.0, "height": 1.0, "weight": 10.0, "unit_of_measure": "box", **product}
    return {
        **warehouse,
        "token": token,
        "category_id": category_id,
        "product_id": await create_product(client, token, category_id, **payload),
        "supplier_id": await create_supplier(client, token),
    }


def _item(product_id: int, quantity, package_type: str = "box") -> dict:
    return {"product_id": product_id, "quantity": str(quantity), "package_type": package_type}


async def _check(client: AsyncClient, fx: dict, items: list[dict]) -> dict:
    response = await client.post(
        f"{INBOUND}/capacity-check",
        headers=auth(fx["token"]),
        params={"warehouse_id": fx["warehouse_id"]},
        json=items,
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _post(client: AsyncClient, fx: dict, items: list[dict]):
    created = await client.post(
        INBOUND,
        headers=auth(fx["token"]),
        json={
            "supplier_id": fx["supplier_id"],
            "warehouse_id": fx["warehouse_id"],
            "invoice_number": unique("INV"),
            "expected_delivery_date": "2026-12-01T00:00:00Z",
            "items": items,
        },
    )
    assert created.status_code == 201, created.text
    return await client.post(f"{INBOUND}/{created.json()['inbound_order_id']}/post", headers=auth(fx["token"]))


def _placed(result: dict) -> Decimal:
    return sum((Decimal(p["quantity"]) for p in result["placements"]), Decimal("0"))


def _shelves(result: dict) -> set[str]:
    return {p["shelf_code"] for p in result["placements"]}


async def _set_status(shelf_id: int, status: ShelfStatus) -> None:
    async with async_session_maker() as session:
        await session.execute(update(Shelf).where(Shelf.id == shelf_id).values(status=status))
        await session.commit()

def _lpn_table():
    """Таблиця LPN-контейнерів, незалежно від назви моделі."""
    return next((table for name, table in Base.metadata.tables.items() if "lpn" in name.lower()), None)

async def _snapshot(warehouse_id: int) -> dict:
    """Усе, що пробний підбір не має чіпати."""
    async with async_session_maker() as session:
        stock = (await session.execute(
            select(StockItem.id, StockItem.shelf_id, StockItem.product_id, StockItem.package_type, StockItem.quantity)
            .where(StockItem.warehouse_id == warehouse_id)
            .order_by(StockItem.id)
        )).all()
        movements = await session.scalar(
            select(func.count()).select_from(StockMovement).where(StockMovement.warehouse_id == warehouse_id)
        )
        lpn_table = _lpn_table()
        if lpn_table is None:
            lpn = 0
        elif "warehouse_id" in lpn_table.c:
            lpn = await session.scalar(
                select(func.count()).select_from(lpn_table).where(lpn_table.c.warehouse_id == warehouse_id)
            )
        else:
            lpn = await session.scalar(select(func.count()).select_from(lpn_table))
        orders = await session.scalar(
            select(func.count()).select_from(InboundOrder).where(InboundOrder.warehouse_id == warehouse_id)
        )
    return {"stock": [tuple(row) for row in stock], "movements": movements, "lpn": lpn, "orders": orders}


# ---------------------------------------------------------------------------
# Граничні габарити
# ---------------------------------------------------------------------------

async def test_product_exactly_equal_to_shelf_dimensions_fits(client: AsyncClient):
    fx = await _setup(
        client, [{"code": "A", "shelves": [dict(SHELF, code="A-1")]}],
        width=2.0, length=1.0, height=1.0, weight=10.0,
    )

    result = await _check(client, fx, [_item(fx["product_id"], 1)])

    assert result["fits"] is True
    assert _shelves(result) == {"A-1"}


@pytest.mark.parametrize(
    "dims",
    [
        {"width": 2.01, "length": 1.0, "height": 1.0},
        {"width": 2.0, "length": 1.01, "height": 1.0},
        {"width": 2.0, "length": 1.0, "height": 1.01},
    ],
    ids=["width+0.01", "length+0.01", "height+0.01"],
)
async def test_product_larger_by_one_step_on_any_axis_is_rejected(client: AsyncClient, dims):
    fx = await _setup(client, [{"code": "A", "shelves": [dict(SHELF, code="A-1")]}], weight=1.0, **dims)

    result = await _check(client, fx, [_item(fx["product_id"], 1)])

    assert result["fits"] is False
    assert result["placements"] == []
    assert "габарити" in result["shortages"][0]["reason"]


async def test_smallest_possible_product_fits(client: AsyncClient):
    fx = await _setup(
        client, [{"code": "A", "shelves": [dict(SHELF, code="A-1")]}],
        width=0.01, length=0.01, height=0.01, weight=0.001,
    )

    result = await _check(client, fx, [_item(fx["product_id"], 1000)])

    assert result["fits"] is True
    assert _placed(result) == Decimal("1000")


async def test_boundary_picks_the_exactly_matching_shelf_over_larger_ones(client: AsyncClient):
    fx = await _setup(
        client,
        [{"code": "A", "shelves": [
            dict(width="3", length="2", height="2", max_weight="100", code="A-1"),
            dict(SHELF, code="A-2"),   # рівно під товар
        ]}],
        width=2.0, length=1.0, height=1.0, weight=10.0,
    )

    result = await _check(client, fx, [_item(fx["product_id"], 1)])

    assert _shelves(result) == {"A-2"}


# ---------------------------------------------------------------------------
# Гранична вага та об'єм
# ---------------------------------------------------------------------------

async def test_quantity_exactly_filling_weight_limit_fits(client: AsyncClient):
    fx = await _setup(client, [{"code": "A", "shelves": [dict(SHELF, code="A-1")]}], width=0.5, length=0.5, height=0.5)

    result = await _check(client, fx, [_item(fx["product_id"], 10)])   # 10 x 10 кг = 100 кг

    assert result["fits"] is True
    assert _placed(result) == Decimal("10")


async def test_quantity_above_weight_limit_by_one_step_is_not_fully_placed(client: AsyncClient):
    fx = await _setup(client, [{"code": "A", "shelves": [dict(SHELF, code="A-1")]}], width=0.5, length=0.5, height=0.5)

    result = await _check(client, fx, [_item(fx["product_id"], "10.01")])

    assert result["fits"] is False
    assert _placed(result) == Decimal("10")
    assert Decimal(result["shortages"][0]["unplaced"]) == Decimal("0.01")
    assert "вантажопідйомності" in result["shortages"][0]["reason"]


async def test_single_unit_exactly_at_max_weight_fits_and_heavier_does_not(client: AsyncClient):
    shelf = dict(SHELF, code="A-1", max_weight="500")
    exact = await _setup(
        client, [{"code": "A", "shelves": [shelf]}], width=0.5, length=0.5, height=0.5, weight=500.0,
    )
    heavy = await create_product(
        client, exact["token"], exact["category_id"], name=unique("Важчий"),
        width=0.5, length=0.5, height=0.5, weight=500.001, unit_of_measure="box",
    )

    assert (await _check(client, exact, [_item(exact["product_id"], 1)]))["fits"] is True

    # Повна одиниця важча за ліміт полиці: цілком не вміщується. Кількість рахується
    # з кроком 0,01, тож алгоритм може розмістити лише частку (500 / 500,001 -> 0,99).
    over = await _check(client, exact, [_item(heavy, 1)])
    assert over["fits"] is False
    assert _placed(over) < Decimal("1")
    assert Decimal(over["shortages"][0]["unplaced"]) > 0


async def test_quantity_exactly_filling_volume_fits_and_one_step_more_does_not(client: AsyncClient):
    fx = await _setup(
        client, [{"code": "A", "shelves": [dict(SHELF, code="A-1", max_weight="1000")]}],
        width=1.0, length=1.0, height=1.0, weight=1.0,
    )

    full = await _check(client, fx, [_item(fx["product_id"], 2)])             # 2 x 1 м³ = 2 м³
    over = await _check(client, fx, [_item(fx["product_id"], "2.01")])

    assert full["fits"] is True and _placed(full) == Decimal("2")
    assert over["fits"] is False and _placed(over) == Decimal("2")
    assert Decimal(over["shortages"][0]["unplaced"]) == Decimal("0.01")
    assert "об'єм" in over["shortages"][0]["reason"]


async def test_shelf_filled_to_the_brim_is_skipped_by_next_plan(client: AsyncClient):
    fx = await _setup(
        client,
        [{"code": "A", "shelves": [dict(SHELF, code="A-1", max_weight="1000"), dict(SHELF, code="A-2", max_weight="1000")]}],
        width=1.0, length=1.0, height=1.0, weight=1.0,
    )
    assert (await _post(client, fx, [_item(fx["product_id"], 2)])).status_code == 200   # заповнено A-1 під зав'язку

    result = await _check(client, fx, [_item(fx["product_id"], 1)])

    assert result["fits"] is True
    assert _shelves(result) == {"A-2"}
    assert Decimal(result["free_m3"]) == Decimal("2")


# ---------------------------------------------------------------------------
# Неактивні полиці
# ---------------------------------------------------------------------------

async def test_inactive_shelf_is_excluded_from_totals_and_plan(client: AsyncClient):
    fx = await _setup(
        client,
        [{"code": "A", "shelves": [dict(SHELF, code="A-1", status=ShelfStatus.INACTIVE), dict(SHELF, code="A-2")]}],
        weight=1.0,
    )

    result = await _check(client, fx, [_item(fx["product_id"], 2)])

    assert _shelves(result) == {"A-2"}
    assert Decimal(result["total_m3"]) == Decimal("2")            # лише активна полиця
    assert Decimal(result["free_weight_kg"]) == Decimal("100")


async def test_inactive_shelf_with_existing_stock_is_not_used_for_new_goods(client: AsyncClient):
    fx = await _setup(
        client, [{"code": "A", "shelves": [dict(SHELF, code="A-1", max_weight="1000"), dict(SHELF, code="A-2", max_weight="1000")]}],
        width=1.0, length=1.0, height=1.0, weight=1.0,
    )
    assert (await _post(client, fx, [_item(fx["product_id"], 1)])).status_code == 200
    await _set_status(fx["racks"][0]["shelf_ids"][0], ShelfStatus.INACTIVE)

    result = await _check(client, fx, [_item(fx["product_id"], 1)])

    assert _shelves(result) == {"A-2"}


async def test_deactivated_best_fit_shelf_falls_back_and_reactivation_restores_it(client: AsyncClient):
    fx = await _setup(
        client,
        [{"code": "A", "shelves": [
            dict(width="1", length="1", height="1", max_weight="100", code="A-1"),   # найтісніша
            dict(width="3", length="1", height="1", max_weight="100", code="A-2"),
        ]}],
        width=0.5, length=0.5, height=0.5, weight=1.0,
    )
    tight_id = fx["racks"][0]["shelf_ids"][0]
    items = [_item(fx["product_id"], 2)]

    assert _shelves(await _check(client, fx, items)) == {"A-1"}
    await _set_status(tight_id, ShelfStatus.INACTIVE)
    assert _shelves(await _check(client, fx, items)) == {"A-2"}
    await _set_status(tight_id, ShelfStatus.ACTIVE)
    assert _shelves(await _check(client, fx, items)) == {"A-1"}


async def test_only_inactive_shelves_gives_no_plan_for_every_item(client: AsyncClient):
    fx = await _setup(
        client,
        [{"code": "A", "shelves": [dict(SHELF, code="A-1", status=ShelfStatus.INACTIVE), dict(SHELF, code="A-2", status=ShelfStatus.INACTIVE)]}],
        weight=1.0,
    )
    other = await create_product(
        client, fx["token"], fx["category_id"], name=unique("Інший"),
        width=0.2, length=0.2, height=0.2, weight=1.0, unit_of_measure="box",
    )

    result = await _check(client, fx, [_item(fx["product_id"], 1), _item(other, 1)])

    assert result["fits"] is False
    assert result["placements"] == []
    assert Decimal(result["total_m3"]) == Decimal("0")
    assert len(result["shortages"]) == 2
    assert all("активної полиці" in s["reason"] for s in result["shortages"])


async def test_posting_to_warehouse_with_only_inactive_shelves_is_409(client: AsyncClient):
    fx = await _setup(
        client, [{"code": "A", "shelves": [dict(SHELF, code="A-1", status=ShelfStatus.INACTIVE)]}], weight=1.0,
    )
    before = await _snapshot(fx["warehouse_id"])

    response = await _post(client, fx, [_item(fx["product_id"], 1)])

    assert response.status_code == 409
    after = await _snapshot(fx["warehouse_id"])
    assert after["stock"] == before["stock"]
    assert after["movements"] == before["movements"]


# ---------------------------------------------------------------------------
# Пробний підбір нічого не змінює
# ---------------------------------------------------------------------------

async def test_successful_plan_leaves_database_untouched(client: AsyncClient):
    fx = await _setup(
        client, [{"code": "A", "shelves": [dict(SHELF, code="A-1", max_weight="1000"), dict(SHELF, code="A-2", max_weight="1000")]}],
        width=0.5, length=0.5, height=0.5, weight=1.0,
    )
    assert (await _post(client, fx, [_item(fx["product_id"], 5)])).status_code == 200
    before = await _snapshot(fx["warehouse_id"])

    result = await _check(client, fx, [_item(fx["product_id"], 20)])

    assert result["fits"] is True and _placed(result) == Decimal("20")
    assert await _snapshot(fx["warehouse_id"]) == before


async def test_failing_and_partial_plans_leave_database_untouched(client: AsyncClient):
    fx = await _setup(
        client, [{"code": "A", "shelves": [dict(SHELF, code="A-1")]}],
        width=0.5, length=0.5, height=0.5, weight=1.0,
    )
    assert (await _post(client, fx, [_item(fx["product_id"], 5)])).status_code == 200
    before = await _snapshot(fx["warehouse_id"])

    partial = await _check(client, fx, [_item(fx["product_id"], 1000)])

    assert partial["fits"] is False and _placed(partial) > 0
    assert await _snapshot(fx["warehouse_id"]) == before


async def test_plan_does_not_modify_quantity_of_existing_stock_item(client: AsyncClient):
    fx = await _setup(
        client, [{"code": "A", "shelves": [dict(SHELF, code="A-1", max_weight="1000")]}],
        width=0.5, length=0.5, height=0.5, weight=1.0,
    )
    assert (await _post(client, fx, [_item(fx["product_id"], 7)])).status_code == 200
    before = await _snapshot(fx["warehouse_id"])
    assert [row[4] for row in before["stock"]] == [Decimal("7")]

    await _check(client, fx, [_item(fx["product_id"], 3)])   # той самий товар і тип пакування, та сама полиця

    after = await _snapshot(fx["warehouse_id"])
    assert [row[4] for row in after["stock"]] == [Decimal("7")]
    assert after == before


async def test_repeated_and_concurrent_plans_are_stable_and_side_effect_free(client: AsyncClient):
    fx = await _setup(
        client, [{"code": "A", "shelves": [dict(SHELF, code="A-1", max_weight="1000"), dict(SHELF, code="A-2", max_weight="1000")]}],
        width=0.5, length=0.5, height=0.5, weight=1.0,
    )
    items = [_item(fx["product_id"], 25)]
    before = await _snapshot(fx["warehouse_id"])

    results = await asyncio.gather(*(_check(client, fx, items) for _ in range(4)))

    assert all(r["placements"] == results[0]["placements"] for r in results)
    assert await _snapshot(fx["warehouse_id"]) == before


async def test_plan_does_not_block_following_posting(client: AsyncClient):
    """Після пробного підбору блокування рядків знято і проведення дає той самий результат."""
    fx = await _setup(
        client, [{"code": "A", "shelves": [dict(SHELF, code="A-1", max_weight="1000")]}],
        width=0.5, length=0.5, height=0.5, weight=1.0,
    )
    items = [_item(fx["product_id"], 6)]
    plan = await _check(client, fx, items)

    posted = await asyncio.wait_for(_post(client, fx, items), timeout=15)

    assert posted.status_code == 200, posted.text
    assert posted.json()["placements"] == plan["placements"]
    after = await _snapshot(fx["warehouse_id"])
    assert [row[4] for row in after["stock"]] == [Decimal("6")]
    assert after["orders"] == 1
