"""Розміщення приходу по коробках (units_per_package) і LPN на кожну коробку."""

from __future__ import annotations

from decimal import Decimal

from httpx import AsyncClient

from tests.utils import (
    ADMIN,
    API,
    auth,
    create_category,
    create_product,
    create_supplier,
    create_warehouse_with_shelves,
    login,
    unique,
)

INBOUND = f"{API}/inbound-orders"


def _shelf(code: str, max_weight: str) -> dict:
    """Полиця з великим об'ємом: місткість обмежує лише вантажопідйомність."""
    return {"code": code, "width": "2", "length": "1", "height": "1", "max_weight": max_weight}


async def _post_inbound(
    client: AsyncClient,
    token: str,
    shelves: list[dict],
    quantity: str,
    units_per_package: int | None,
):
    """Товар 0,5 кг за штуку; повертає відповідь проведення і LPN накладної."""
    warehouse = await create_warehouse_with_shelves(shelves)
    category_id = await create_category(client, token)
    product_id = await create_product(
        client,
        token,
        category_id,
        width=0.1,
        length=0.1,
        height=0.1,
        weight=0.5,
        units_per_package=units_per_package,
    )
    created = await client.post(
        INBOUND,
        headers=auth(token),
        json={
            "supplier_id": await create_supplier(client, token),
            "warehouse_id": warehouse["warehouse_id"],
            "invoice_number": unique("INV"),
            "expected_delivery_date": "2026-12-10T00:00:00Z",
            "items": [{"product_id": product_id, "quantity": quantity, "package_type": "box"}],
        },
    )
    assert created.status_code == 201, created.text
    order_id = created.json()["inbound_order_id"]

    posted = await client.post(f"{INBOUND}/{order_id}/post", headers=auth(token))
    lpns = await client.get(f"{INBOUND}/{order_id}/lpn-containers", headers=auth(token))
    assert lpns.status_code == 200, lpns.text
    return posted, lpns.json()


def _placed(lpns: list[dict]) -> list[tuple[str, Decimal]]:
    return sorted((lpn["shelf_code"], Decimal(str(lpn["quantity"]))) for lpn in lpns)


async def test_posting_creates_lpn_per_package(client: AsyncClient):
    """25 шт по 10 у коробці: дві повні коробки і одна неповна, у кожної свій LPN."""
    token = await login(client, ADMIN)
    posted, lpns = await _post_inbound(client, token, [_shelf("A-1", "500")], "25", 10)

    assert posted.status_code == 200, posted.text
    assert sorted(Decimal(str(lpn["quantity"])) for lpn in lpns) == [
        Decimal("5"),
        Decimal("10"),
        Decimal("10"),
    ]
    assert len({lpn["qr"] for lpn in lpns}) == len(lpns)
    assert all(lpn["shelf_code"] == "A-1" for lpn in lpns)


async def test_package_that_fits_nowhere_whole_is_not_split(client: AsyncClient):
    """A-1 тримає 8 шт (4 кг), A-2 - 12 шт (6 кг), коробка - 10 шт (5 кг).

    Перша коробка лягає на A-2, а другій цілою місця немає ніде. Проведення
    відхиляється, а не розкладає коробку шматками 2 + 8.
    """
    token = await login(client, ADMIN)
    shelves = [_shelf("A-1", "4"), _shelf("A-2", "6")]
    posted, lpns = await _post_inbound(client, token, shelves, "20", 10)

    assert posted.status_code == 409, posted.text
    shortage = posted.json()["detail"]["shortages"][0]
    assert Decimal(shortage["placed"]) == Decimal("10")
    assert Decimal(shortage["unplaced"]) == Decimal("10")
    assert lpns == []


async def test_product_without_package_size_is_split_between_shelves(client: AsyncClient):
    """Без units_per_package товар, як і раніше, ділиться між полицями за вільним місцем."""
    token = await login(client, ADMIN)
    shelves = [_shelf("A-1", "4"), _shelf("A-2", "6")]
    posted, lpns = await _post_inbound(client, token, shelves, "20", None)

    assert posted.status_code == 200, posted.text
    assert _placed(lpns) == [("A-1", Decimal("8")), ("A-2", Decimal("12"))]


async def test_units_per_package_is_validated_and_updatable(client: AsyncClient):
    token = await login(client, ADMIN)
    category_id = await create_category(client, token)
    product_id = await create_product(client, token, category_id, units_per_package=12)

    product = await client.get(f"{API}/products/{product_id}", headers=auth(token))
    assert product.status_code == 200, product.text
    assert product.json()["units_per_package"] == 12

    for invalid in (0, -1, "10"):
        response = await client.patch(
            f"{API}/products/{product_id}",
            headers=auth(token),
            json={"units_per_package": invalid},
        )
        assert response.status_code == 422, (invalid, response.text)

    updated = await client.patch(
        f"{API}/products/{product_id}",
        headers=auth(token),
        json={"units_per_package": 6},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["units_per_package"] == 6


async def test_countable_product_is_split_between_shelves_in_whole_units(client: AsyncClient):
    """Штучний товар 0,5 кг, полиці по 4,3 кг: влазить по 8,6 шт, а кладемо по 8."""
    token = await login(client, ADMIN)
    shelves = [_shelf("A-1", "4.3"), _shelf("A-2", "4.3")]
    posted, lpns = await _post_inbound(client, token, shelves, "16", None)

    assert posted.status_code == 200, posted.text
    assert _placed(lpns) == [("A-1", Decimal("8")), ("A-2", Decimal("8"))]
