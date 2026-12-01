from __future__ import annotations

import re
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core.db import async_session_maker
from app.stock.models import LpnContainer
from tests.utils import (
    ADMIN,
    API,
    MANAGER,
    auth,
    create_category,
    create_product,
    create_supplier,
    create_warehouse_with_shelves,
    login,
    unique,
)

WAREHOUSES = f"{API}/warehouses"
INBOUND = f"{API}/inbound-orders"
LPN_RE = re.compile(r"^LPN-\d{7}$")

BIG_SHELF = [{"code": "A-1", "width": "2", "length": "1", "height": "1", "max_weight": "500"}]

def _shelf(code: str) -> dict:
    return {"code": code, "width": 1.2, "length": 0.8, "height": 0.5, "max_weight": 150}

async def _inbound_fixture(client: AsyncClient, token: str, units_per_package: int | None = 10) -> dict:
    warehouse = await create_warehouse_with_shelves(BIG_SHELF)
    category_id = await create_category(client, token)
    extra = {"units_per_package": units_per_package} if units_per_package else {}
    product_id = await create_product(
        client, token, category_id, width=0.1, length=0.1, height=0.1, weight=0.5, **extra
    )
    return {**warehouse, "product_id": product_id, "supplier_id": await create_supplier(client, token)}

async def _create_inbound(client: AsyncClient, token: str, fx: dict, quantity: str) -> int:
    response = await client.post(
        INBOUND,
        headers=auth(token),
        json={
            "supplier_id": fx["supplier_id"],
            "warehouse_id": fx["warehouse_id"],
            "invoice_number": unique("INV"),
            "expected_delivery_date": "2026-12-10T00:00:00Z",
            "items": [{"product_id": fx["product_id"], "quantity": quantity, "package_type": "box"}],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["inbound_order_id"]

async def _post(client: AsyncClient, token: str, order_id: int) -> None:
    response = await client.post(f"{INBOUND}/{order_id}/post", headers=auth(token))
    assert response.status_code == 200, response.text


async def _lpns(client: AsyncClient, token: str, order_id: int) -> list[dict]:
    response = await client.get(f"{INBOUND}/{order_id}/lpn-containers", headers=auth(token))
    assert response.status_code == 200, response.text
    return response.json()


async def _lpn_count() -> int:
    async with async_session_maker() as session:
        return await session.scalar(select(func.count()).select_from(LpnContainer))

#qr полиць
async def test_shelf_qr_is_generated_from_rack_and_shelf_code(client: AsyncClient):
    token = await login(client, ADMIN)
    wh = await create_warehouse_with_shelves(BIG_SHELF)

    created = await client.post(
        f"{WAREHOUSES}/{wh['warehouse_id']}/racks/{wh['rack_code']}/shelves",
        headers=auth(token),
        json=_shelf("B-2"),
    )
    assert created.status_code == 201, created.text
    assert created.json()["qr"] == f"R{wh['rack_code']}-B-2"

    shelves = await client.get(
        f"{WAREHOUSES}/{wh['warehouse_id']}/racks/{wh['rack_code']}/shelves", headers=auth(token)
    )
    assert shelves.status_code == 200, shelves.text
    qrs = {shelf["shelf_code"]: shelf["qr"] for shelf in shelves.json()}
    assert qrs["B-2"] == f"R{wh['rack_code']}-B-2"


async def test_duplicate_shelf_code_in_rack_is_rejected(client: AsyncClient):
    token = await login(client, ADMIN)
    wh = await create_warehouse_with_shelves(BIG_SHELF)
    url = f"{WAREHOUSES}/{wh['warehouse_id']}/racks/{wh['rack_code']}/shelves"

    assert (await client.post(url, headers=auth(token), json=_shelf("C-1"))).status_code == 201
    duplicate = await client.post(url, headers=auth(token), json=_shelf("C-1"))
    assert duplicate.status_code == 409, duplicate.text


async def test_same_rack_code_in_two_warehouses_gets_unique_shelf_qr(client: AsyncClient):
    """Коди стелажів унікальні лише в межах складу, а QR полиці — глобально."""
    token = await login(client, ADMIN)
    rack_code = unique("RK")
    wh_a = await create_warehouse_with_shelves(BIG_SHELF, rack_code=rack_code)
    wh_b = await create_warehouse_with_shelves(BIG_SHELF, rack_code=rack_code)

    first = await client.post(
        f"{WAREHOUSES}/{wh_a['warehouse_id']}/racks/{rack_code}/shelves", headers=auth(token), json=_shelf("D-1")
    )
    assert first.status_code == 201, first.text

    second = await client.post(
        f"{WAREHOUSES}/{wh_b['warehouse_id']}/racks/{rack_code}/shelves", headers=auth(token), json=_shelf("D-1")
    )
    assert second.status_code == 201, second.text
    assert second.json()["qr"] != first.json()["qr"]

#lpn під час прихідної операції
async def test_posting_creates_lpn_per_package_with_unique_codes(client: AsyncClient):
    token = await login(client, ADMIN)
    fx = await _inbound_fixture(client, token, units_per_package=10)
    order_id = await _create_inbound(client, token, fx, "25")

    assert await _lpns(client, token, order_id) == []

    await _post(client, token, order_id)
    lpns = await _lpns(client, token, order_id)

    assert sorted(Decimal(l["quantity"]) for l in lpns) == [Decimal("5"), Decimal("10"), Decimal("10")]
    codes = [l["code"] for l in lpns]
    assert all(LPN_RE.match(code) for code in codes), codes
    assert len(set(codes)) == len(codes)
    for lpn in lpns:
        assert lpn["shelf_id"] in fx["shelf_ids"]
        assert lpn["shelf_code"] == "A-1"
        assert lpn["sku_code"] and lpn["product_name"]
        assert lpn["package_type"] == "box"

async def test_product_without_package_size_gets_single_lpn(client: AsyncClient):
    token = await login(client, ADMIN)
    fx = await _inbound_fixture(client, token, units_per_package=None)
    order_id = await _create_inbound(client, token, fx, "7")
    await _post(client, token, order_id)

    lpns = await _lpns(client, token, order_id)
    assert len(lpns) == 1
    assert Decimal(lpns[0]["quantity"]) == Decimal("7")


async def test_lpn_codes_do_not_repeat_between_orders(client: AsyncClient):
    token = await login(client, ADMIN)
    fx = await _inbound_fixture(client, token)
    first = await _create_inbound(client, token, fx, "10")
    second = await _create_inbound(client, token, fx, "10")
    await _post(client, token, first)
    await _post(client, token, second)

    codes_1 = {l["code"] for l in await _lpns(client, token, first)}
    codes_2 = {l["code"] for l in await _lpns(client, token, second)}
    assert codes_1 and codes_2
    assert codes_1.isdisjoint(codes_2)


async def test_capacity_check_does_not_create_lpn(client: AsyncClient):
    token = await login(client, ADMIN)
    fx = await _inbound_fixture(client, token)
    before = await _lpn_count()

    response = await client.post(
        f"{INBOUND}/capacity-check",
        headers=auth(token),
        params={"warehouse_id": fx["warehouse_id"]},
        json=[{"product_id": fx["product_id"], "quantity": "20", "package_type": "box"}],
    )
    assert response.status_code == 200, response.text
    assert await _lpn_count() == before


async def test_failed_posting_does_not_leave_lpn(client: AsyncClient):
    """Якщо місця не вистачає, проведення відхиляється і жодного LPN не лишається."""
    token = await login(client, ADMIN)
    fx = await _inbound_fixture(client, token)
    order_id = await _create_inbound(client, token, fx, "100000")
    before = await _lpn_count()

    response = await client.post(f"{INBOUND}/{order_id}/post", headers=auth(token))
    assert response.status_code in (400, 409, 422), response.text
    assert await _lpn_count() == before
    assert await _lpns(client, token, order_id) == []

#доступ до lpn
async def test_lpn_list_of_unknown_order_is_404(client: AsyncClient):
    token = await login(client, ADMIN)
    response = await client.get(f"{INBOUND}/999999/lpn-containers", headers=auth(token))
    assert response.status_code == 404


async def test_manager_cannot_read_lpn_of_foreign_warehouse(client: AsyncClient):
    admin = await login(client, ADMIN)
    fx = await _inbound_fixture(client, admin)
    order_id = await _create_inbound(client, admin, fx, "10")
    await _post(client, admin, order_id)

    manager = await login(client, MANAGER)
    response = await client.get(f"{INBOUND}/{order_id}/lpn-containers", headers=auth(manager))
    assert response.status_code == 403, response.text

    assert (await client.get(f"{INBOUND}/{order_id}/lpn-containers")).status_code == 401

#унікальність
async def test_database_rejects_duplicate_lpn_code(client: AsyncClient):
    token = await login(client, ADMIN)
    fx = await _inbound_fixture(client, token)
    order_id = await _create_inbound(client, token, fx, "10")
    await _post(client, token, order_id)
    existing = (await _lpns(client, token, order_id))[0]["code"]

    async with async_session_maker() as session:
        session.add(LpnContainer(warehouse_id=fx["warehouse_id"], qr=existing))
        with pytest.raises(IntegrityError):
            await session.flush()
        await session.rollback()