"""Пробний план розміщення: рекомендовані полиці в перевірці вміщуваності.

План рахує той самий алгоритм (stock_service.place_incoming), що й проведення,
тож рекомендації мають збігатися з фактичним розміщенням.
"""
from __future__ import annotations

from decimal import Decimal

from httpx import AsyncClient

from app.core.enums import ShelfStatus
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
STOCK = f"{API}/stock"

# Полиця 2 м³ / 500 кг; коробка 0,05 м³ / 10 кг: по об'єму влазить 40 шт., по вазі 50
SHELF = {"width": "2", "length": "1", "height": "1", "max_weight": "500"}
BOX = {"width": 0.5, "length": 0.5, "height": 0.2, "weight": 10.0, "unit_of_measure": "box"}


async def _fixture(client: AsyncClient, token: str, racks: list[dict]) -> dict:
    warehouse = await create_warehouse_with_racks(racks)
    category_id = await create_category(client, token)
    return {
        **warehouse,
        "category_id": category_id,
        "product_id": await create_product(client, token, category_id, name="Коробка", **BOX),
        "supplier_id": await create_supplier(client, token),
    }


async def _check(client: AsyncClient, token: str, fixture: dict, items: list[dict]) -> dict:
    response = await client.post(
        f"{INBOUND}/capacity-check",
        headers=auth(token),
        params={"warehouse_id": fixture["warehouse_id"]},
        json=items,
    )
    assert response.status_code == 200, response.text
    return response.json()


def _plan(placements: list[dict]) -> list[tuple[int, str, str, str, Decimal]]:
    return sorted(
        (p["product_id"], p["package_type"], p["rack_code"], p["shelf_code"], Decimal(p["quantity"]))
        for p in placements
    )


async def test_capacity_check_recommends_shelves(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token, [{"code": "A", "shelves": [dict(SHELF, code="A-1"), dict(SHELF, code="A-2")]}])

    # 50 коробок: 40 займуть A-1 повністю за об'ємом, решта 10 - на A-2
    result = await _check(client, token, fixture, [{"product_id": fixture["product_id"], "quantity": "50", "package_type": "box"}])

    assert result["fits"] is True
    pid = fixture["product_id"]
    assert _plan(result["placements"]) == [
        (pid, "box", "A", "A-1", Decimal("40")),
        (pid, "box", "A", "A-2", Decimal("10")),
    ]
    assert {p["shelf_id"] for p in result["placements"]} == set(fixture["racks"][0]["shelf_ids"])


async def test_plan_matches_actual_placement_on_posting(client: AsyncClient):
    """Рекомендації пробного плану = куди товар фактично ліг під час проведення."""
    token = await login(client, ADMIN)
    fixture = await _fixture(
        client,
        token,
        [{"code": "A", "shelves": [dict(SHELF, code="A-1")]}, {"code": "B", "shelves": [dict(SHELF, code="B-1")]}],
    )
    second = await create_product(client, token, fixture["category_id"], name="Ящик", width=0.4, length=0.3, height=0.3, weight=12.0)
    items = [
        {"product_id": fixture["product_id"], "quantity": "45", "package_type": "box"},
        {"product_id": second, "quantity": "12", "package_type": "pallet"},
    ]

    plan = await _check(client, token, fixture, items)
    assert plan["fits"] is True

    order = await client.post(
        INBOUND,
        headers=auth(token),
        json={
            "supplier_id": fixture["supplier_id"],
            "warehouse_id": fixture["warehouse_id"],
            "invoice_number": unique("INV"),
            "expected_delivery_date": "2026-12-01T00:00:00Z",
            "items": items,
        },
    )
    assert order.status_code == 201, order.text
    posted = await client.post(f"{INBOUND}/{order.json()['inbound_order_id']}/post", headers=auth(token))
    assert posted.status_code == 200, posted.text

    assert _plan(posted.json()["placements"]) == _plan(plan["placements"])

    # І це справді те, що лежить на полицях
    rack_a = (await client.get(f"{API}/warehouses/{fixture['warehouse_id']}/racks/A/shelves", headers=auth(token))).json()
    planned_on_a = sum(Decimal(p["quantity"]) for p in plan["placements"] if p["rack_code"] == "A")
    assert (rack_a[0]["items_count"] > 0) == (planned_on_a > 0)


async def test_partial_plan_shows_placed_part_and_shortage(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token, [{"code": "A", "shelves": [dict(SHELF, code="A-1")]}])

    result = await _check(client, token, fixture, [{"product_id": fixture["product_id"], "quantity": "55", "package_type": "box"}])

    assert result["fits"] is False
    assert _plan(result["placements"]) == [(fixture["product_id"], "box", "A", "A-1", Decimal("40"))]
    shortage = result["shortages"][0]
    assert Decimal(shortage["placed"]) == Decimal("40")
    assert Decimal(shortage["unplaced"]) == Decimal("15")


async def test_plan_skips_inactive_shelves_and_changes_no_stock(client: AsyncClient):
    token = await login(client, ADMIN)
    inactive = dict(SHELF, code="A-1", status=ShelfStatus.INACTIVE)
    fixture = await _fixture(client, token, [{"code": "A", "shelves": [inactive, dict(SHELF, code="A-2")]}])

    result = await _check(client, token, fixture, [{"product_id": fixture["product_id"], "quantity": "5", "package_type": "box"}])

    assert [p["shelf_code"] for p in result["placements"]] == ["A-2"]
    stock = await client.get(
        STOCK, headers=auth(token), params={"warehouse_id": fixture["warehouse_id"], "product_ids": fixture["product_id"]}
    )
    assert Decimal(stock.json()[0]["available"]) == Decimal("0")


async def test_empty_warehouse_has_no_recommendations(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token, [{"code": "A", "shelves": [dict(SHELF, code="A-1", status=ShelfStatus.INACTIVE)]}])

    result = await _check(client, token, fixture, [{"product_id": fixture["product_id"], "quantity": "1", "package_type": "box"}])

    assert result["fits"] is False
    assert result["placements"] == []
