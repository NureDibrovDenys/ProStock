from __future__ import annotations

import io
from decimal import Decimal

from httpx import AsyncClient
from openpyxl import load_workbook
from sqlalchemy import select, update

from app.products.models import Product
from app.core.db import async_session_maker
from app.orders.models import OutboundOrderItem
from app.stock.models import StockItem, StockReservation
from tests.test_stock_items import STOCK, _create_outbound, _fixture, _items, _receive
from tests.utils import ADMIN, API, WORKER, auth, create_product, login, unique


async def _reserve(fixture: dict, outbound: dict, quantity: str) -> None:
    async with async_session_maker() as session:
        stock_item = await session.scalar(
            select(StockItem)
            .where(StockItem.product_id == fixture["product_id"], StockItem.warehouse_id == fixture["warehouse_id"])
            .order_by(StockItem.id)
        )
        order_item = await session.scalar(
            select(OutboundOrderItem).where(OutboundOrderItem.outbound_order_id == outbound["outbound_order_id"])
        )
        session.add(
            StockReservation(stock_item_id=stock_item.id, outbound_order_item_id=order_item.id,
                             quantity=Decimal(quantity))
        )
        await session.commit()

async def _second_product(client: AsyncClient, token: str, fixture: dict, name: str, sku: str | None = None) -> dict:
    product_id = await create_product(
        client, token, fixture["category_id"],
        sku_code=sku or unique("ZZZ"), name=name, width=0.2, length=0.2, height=0.1, weight=1.0,
    )
    return {**fixture, "product_id": product_id}

#резерв і доступна кількість
async def test_reserve_reduces_available_in_row_summary_and_details(client: AsyncClient):
    token = await login(client, ADMIN)
    fx = await _fixture(client, token)
    await _receive(client, token, fx, "30")
    await _receive(client, token, fx, "20")
    outbound = await _create_outbound(client, token, fx, "15")
    await _reserve(fx, outbound, "15")

    data = await _items(client, token, fx)
    row = data["items"][0]
    assert (Decimal(row["on_hand"]), Decimal(row["reserved"]), Decimal(row["available"])) == (50, 15, 35)
    summary = data["summary"]
    assert (Decimal(summary["on_hand"]), Decimal(summary["reserved"]), Decimal(summary["available"])) == (50, 15, 35)

    details = (await client.get(
        f"{STOCK}/items/{fx['product_id']}", headers=auth(token), params={"warehouse_id": fx["warehouse_id"]}
    )).json()
    placements = details["placements"]
    assert sum(Decimal(p["on_hand"]) for p in placements) == 50
    assert sum(Decimal(p["reserved"]) for p in placements) == 15
    assert all(Decimal(p["available"]) == Decimal(p["on_hand"]) - Decimal(p["reserved"]) for p in placements)
    assert details["reservations"] == [
        {"outbound_order_id": outbound["outbound_order_id"], "invoice_number": outbound["invoice_number"], "quantity": "15"}
    ]

async def test_reserve_moves_product_below_minimum(client: AsyncClient):
    token = await login(client, ADMIN)
    fx = await _fixture(client, token, min_stock_level=40)
    await _receive(client, token, fx, "50")
    assert (await _items(client, token, fx, availability="in_stock"))["total"] == 1

    await _reserve(fx, await _create_outbound(client, token, fx, "15"), "15")

    data = await _items(client, token, fx)
    assert data["items"][0]["below_min"] is True
    assert data["summary"]["below_min"] == 1
    assert (await _items(client, token, fx, availability="low"))["total"] == 1
    assert (await _items(client, token, fx, availability="in_stock"))["total"] == 0


async def test_fully_reserved_product_is_out_of_stock_but_on_hand(client: AsyncClient):
    token = await login(client, ADMIN)
    fx = await _fixture(client, token)
    await _receive(client, token, fx, "10")
    await _reserve(fx, await _create_outbound(client, token, fx, "10"), "10")

    data = await _items(client, token, fx, availability="out_of_stock")
    assert data["total"] == 1
    row = data["items"][0]
    assert (Decimal(row["on_hand"]), Decimal(row["available"])) == (10, 0)
    assert row["shelves"]

async def test_order_forms_and_stock_page_show_same_available(client: AsyncClient):
    token = await login(client, ADMIN)
    fx = await _fixture(client, token)
    await _receive(client, token, fx, "10")
    await _reserve(fx, await _create_outbound(client, token, fx, "4"), "4")

    page_row = (await _items(client, token, fx))["items"][0]
    forms = (await client.get(
        STOCK, headers=auth(token), params={"warehouse_id": fx["warehouse_id"], "product_ids": fx["product_id"]}
    )).json()[0]
    assert Decimal(forms["available"]) == Decimal(page_row["available"]) == 6
    assert Decimal(forms["reserved"]) == Decimal(page_row["reserved"]) == 4

#пошук, фільтри, пагінація
async def test_search_by_partial_name_and_sku_ignores_case(client: AsyncClient):
    token = await login(client, ADMIN)
    fx = await _fixture(client, token)
    await _receive(client, token, fx, "5")

    for query in ("цемент", "ЦЕМЕНТ", "м500", "25 кг", fx["sku"][2:7].lower(), f"  {fx['sku']}  "):
        assert (await _items(client, token, fx, search=query))["total"] == 1, query

async def test_search_treats_wildcards_literally(client: AsyncClient):
    token = await login(client, ADMIN)
    fx = await _fixture(client, token)
    await _receive(client, token, fx, "5")

    for query in ("%", "_", "!", "%%%"):
        assert (await _items(client, token, fx, search=query))["total"] == 0, query


async def test_filters_combine_with_and(client: AsyncClient):
    token = await login(client, ADMIN)
    fx = await _fixture(client, token)
    order = await _receive(client, token, fx, "5")
    other = await _second_product(client, token, fx, "Плитка керамічна 60×60")
    await _receive(client, token, other, "8")

    both = {"inbound_order_id": order["inbound_order_id"], "category_id": fx["category_id"]}
    assert (await _items(client, token, fx, **both))["total"] == 1
    assert (await _items(client, token, fx, search="плитка", **both))["total"] == 0
    assert (await _items(client, token, fx, search="плитка", category_id=fx["category_id"]))["total"] == 1
    assert (await _items(client, token, fx, search="плитка"))["summary"]["positions"] == 2

async def test_pagination_has_no_gaps_or_duplicates(client: AsyncClient):
    token = await login(client, ADMIN)
    fx = await _fixture(client, token)
    await _receive(client, token, fx, "1")
    for name in ("Гіпс будівельний", "Клей для плитки"):
        await _receive(client, token, await _second_product(client, token, fx, name), "1")

    first = await _items(client, token, fx, page=1, page_size=2)
    second = await _items(client, token, fx, page=2, page_size=2)
    beyond = await _items(client, token, fx, page=3, page_size=2)

    assert (first["total"], first["pages"], len(first["items"])) == (3, 2, 2)
    assert len(second["items"]) == 1
    assert beyond["items"] == []
    skus = [row["sku_code"] for row in first["items"] + second["items"]]
    assert len(set(skus)) == 3 and skus == sorted(skus)

    too_big = await client.get(
        f"{STOCK}/items", headers=auth(token), params={"warehouse_id": fx["warehouse_id"], "page_size": 500}
    )
    assert too_big.status_code == 422


async def test_export_follows_filters(client: AsyncClient):
    token = await login(client, ADMIN)
    fx = await _fixture(client, token)
    await _receive(client, token, fx, "5")
    await _receive(client, token, await _second_product(client, token, fx, "Плитка керамічна 60×60"), "8")
    params = {"warehouse_id": fx["warehouse_id"], "search": "плитка"}

    csv_response = await client.get(f"{STOCK}/items/export", headers=auth(token), params={**params, "format": "csv"})
    assert csv_response.headers["x-total-count"] == "1"
    lines = csv_response.content.decode("utf-8-sig").strip().split("\r\n")
    assert len(lines) == 2 and "Плитка керамічна 60×60" in lines[1]

    xlsx_response = await client.get(f"{STOCK}/items/export", headers=auth(token), params={**params, "format": "xlsx"})
    sheet = load_workbook(io.BytesIO(xlsx_response.content)).active
    assert sheet.max_row == 2
    assert sheet.cell(2, 2).value == "Плитка керамічна 60×60"

    bad = await client.get(f"{STOCK}/items/export", headers=auth(token), params={**params, "format": "pdf"})
    assert bad.status_code == 422

#Ізоляція складів і доступ
async def test_other_warehouse_stock_is_not_visible(client: AsyncClient):
    token = await login(client, ADMIN)
    fx_a = await _fixture(client, token)
    fx_b = await _fixture(client, token)
    await _receive(client, token, fx_a, "5")
    order_b = await _receive(client, token, fx_b, "7")

    listing = await _items(client, token, fx_a)
    assert {row["product_id"] for row in listing["items"]} == {fx_a["product_id"]}
    assert (await _items(client, token, fx_a, inbound_order_id=order_b["inbound_order_id"]))["total"] == 0

    details = await client.get(
        f"{STOCK}/items/{fx_b['product_id']}", headers=auth(token), params={"warehouse_id": fx_a["warehouse_id"]}
    )
    assert details.status_code == 404

    batches = await client.get(f"{STOCK}/batches", headers=auth(token), params={"warehouse_id": fx_a["warehouse_id"]})
    assert order_b["inbound_order_id"] not in {b["inbound_order_id"] for b in batches.json()}


async def _manager_of(client: AsyncClient, admin: str, warehouse_id: int | None) -> str:
    email = f"{unique('mgr')}@prostock.com"
    created = await client.post(f"{API}/users", headers=auth(admin), json={
        "first_name": "Марія", "last_name": "Менеджер", "user_email": email,
        "password": "Manager12345", "role": "warehouse_manager", "warehouse_id": warehouse_id,
    })
    assert created.status_code == 201, created.text
    return await login(client, (email, "Manager12345"))


async def test_manager_sees_only_own_warehouse(client: AsyncClient):
    admin = await login(client, ADMIN)
    own = await _fixture(client, admin)
    foreign = await _fixture(client, admin)
    await _receive(client, admin, own, "5")
    await _receive(client, admin, foreign, "7")
    manager = await _manager_of(client, admin, own["warehouse_id"])

    mine = await client.get(f"{STOCK}/items", headers=auth(manager))
    assert mine.status_code == 200, mine.text
    assert [row["product_id"] for row in mine.json()["items"]] == [own["product_id"]]
    assert (await client.get(f"{STOCK}/items/{own['product_id']}", headers=auth(manager))).status_code == 200
    assert (await client.get(f"{STOCK}/items/export", headers=auth(manager))).headers["x-total-count"] == "1"

    other = {"warehouse_id": foreign["warehouse_id"]}
    for path in ("/items", f"/items/{foreign['product_id']}", "/items/export", "/batches"):
        assert (await client.get(f"{STOCK}{path}", headers=auth(manager), params=other)).status_code == 403, path


async def test_access_without_token_role_or_warehouse(client: AsyncClient):
    admin = await login(client, ADMIN)
    fx = await _fixture(client, admin)
    await _receive(client, admin, fx, "5")
    params = {"warehouse_id": fx["warehouse_id"]}

    for path in ("/items", f"/items/{fx['product_id']}", "/items/export", "/batches"):
        assert (await client.get(f"{STOCK}{path}", params=params)).status_code == 401, path

    worker = await login(client, WORKER)
    response = await client.get(f"{STOCK}/items/{fx['product_id']}", headers=auth(worker), params=params)
    assert response.status_code == 403

    unassigned = await _manager_of(client, admin, None)
    assert (await client.get(f"{STOCK}/items", headers=auth(unassigned))).status_code == 403


async def test_reserved_stock_cannot_be_shipped_by_another_order(client: AsyncClient):
    token = await login(client, ADMIN)
    fx = await _fixture(client, token)
    await _receive(client, token, fx, "10")
    await _reserve(fx, await _create_outbound(client, token, fx, "8"), "8")

    other = await _create_outbound(client, token, fx, "5")
    posted = await client.post(f"{API}/outbound-orders/{other['outbound_order_id']}/post", headers=auth(token))
    assert posted.status_code == 409, posted.text

    row = (await _items(client, token, fx))["items"][0]
    assert (Decimal(row["on_hand"]), Decimal(row["reserved"]), Decimal(row["available"])) == (10, 8, 2)


async def test_product_with_formula_is_rejected(client: AsyncClient):
    token = await login(client, ADMIN)
    fx = await _fixture(client, token)
    base = {"category_id": fx["category_id"], "unit_of_measure": "pcs",
            "width": 0.1, "length": 0.1, "height": 0.1, "weight": 1}

    for sku, name in (("=CMD1", "Звичайна назва"), (unique("OK"), '=HYPERLINK("http://evil.example","x")'),
                      ("+1", "Звичайна назва"), (unique("OK"), "@SUM(A1)")):
        created = await client.post(f"{API}/products", headers=auth(token), json={**base, "sku_code": sku, "name": name})
        assert created.status_code == 422, (sku, name, created.text)

    updated = await client.patch(f"{API}/products/{fx['product_id']}", headers=auth(token), json={"name": "-1+2"})
    assert updated.status_code == 422, updated.text


async def test_export_does_not_produce_formulas(client: AsyncClient):
    token = await login(client, ADMIN)
    fx = await _fixture(client, token)
    await _receive(client, token, fx, "1")
    async with async_session_maker() as session:
        await session.execute(
            update(Product).where(Product.id == fx["product_id"])
            .values(sku_code="=CMD1", name='=HYPERLINK("http://evil.example","Натисніть")')
        )
        await session.commit()
    params = {"warehouse_id": fx["warehouse_id"], "search": "CMD1"}

    xlsx = await client.get(f"{STOCK}/items/export", headers=auth(token), params={**params, "format": "xlsx"})
    sheet = load_workbook(io.BytesIO(xlsx.content)).active
    assert sheet.cell(2, 1).data_type != "f", "SKU експортовано як формулу"
    assert sheet.cell(2, 2).data_type != "f", "Назву експортовано як формулу"

    csv_text = (await client.get(f"{STOCK}/items/export", headers=auth(token), params={**params, "format": "csv"})
                ).content.decode("utf-8-sig")
    data_row = csv_text.strip().split("\r\n")[1]
    assert not data_row.startswith("="), data_row