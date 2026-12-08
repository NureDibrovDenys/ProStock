"""Сторінка «Залишки товарів»: список по товарах, підсумки, фільтри, деталі, експорт і доступ."""
from __future__ import annotations

from decimal import Decimal

from httpx import AsyncClient
from sqlalchemy import select

from app.core.db import async_session_maker
from app.orders.models import OutboundOrderItem
from app.stock.models import StockItem, StockReservation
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

STOCK = f"{API}/stock"

SHELVES = [
    {"code": "A-1", "width": "2", "length": "1", "height": "1", "max_weight": "500"},
    {"code": "A-2", "width": "2", "length": "1", "height": "1", "max_weight": "500"},
]


async def _fixture(client: AsyncClient, token: str, *, min_stock_level: float | None = None) -> dict:
    warehouse = await create_warehouse_with_shelves(SHELVES)
    category_id = await create_category(client, token)
    sku = unique("STK")
    product_id = await create_product(
        client,
        token,
        category_id,
        sku_code=sku,
        name="Цемент М500, 25 кг",
        width=0.2,
        length=0.2,
        height=0.1,
        weight=1.0,
        min_stock_level=min_stock_level,
    )
    return {
        **warehouse,
        "category_id": category_id,
        "product_id": product_id,
        "sku": sku,
        "supplier_id": await create_supplier(client, token),
        "recipient_id": await create_recipient(client, token),
    }


async def _receive(client: AsyncClient, token: str, fixture: dict, quantity: str) -> dict:
    """Прихідна накладна → проведення → розміщення комірником: товар лягає на полиці з LPN."""
    response = await client.post(
        f"{API}/inbound-orders",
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
    order = response.json()
    await post_and_put_away(client, token, order["inbound_order_id"])
    return order


async def _create_outbound(client: AsyncClient, token: str, fixture: dict, quantity: str) -> dict:
    response = await client.post(
        f"{API}/outbound-orders",
        headers=auth(token),
        json={
            "recipient_id": fixture["recipient_id"],
            "warehouse_id": fixture["warehouse_id"],
            "planned_shipment_date": "2026-12-02T00:00:00Z",
            "items": [{"product_id": fixture["product_id"], "quantity": quantity, "package_type": "box"}],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _items(client: AsyncClient, token: str, fixture: dict, **params) -> dict:
    response = await client.get(
        f"{STOCK}/items", headers=auth(token), params={"warehouse_id": fixture["warehouse_id"], **params}
    )
    assert response.status_code == 200, response.text
    return response.json()


async def test_one_row_per_product_with_batches_shelves_and_summary(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    first = await _receive(client, token, fixture, "30")
    second = await _receive(client, token, fixture, "20")

    data = await _items(client, token, fixture)

    assert data["total"] == 1
    row = data["items"][0]
    assert row["product_id"] == fixture["product_id"]
    assert Decimal(row["on_hand"]) == Decimal("50")
    assert Decimal(row["reserved"]) == 0
    assert Decimal(row["available"]) == Decimal("50")
    assert {b["inbound_order_id"] for b in row["batches"]} == {
        first["inbound_order_id"],
        second["inbound_order_id"],
    }
    assert row["shelves"]
    assert row["updated_at"] is not None

    summary = data["summary"]
    assert summary["positions"] == 1
    assert summary["batches"] == 2
    assert Decimal(summary["on_hand"]) == Decimal("50")
    assert Decimal(summary["available"]) == Decimal("50")


async def test_below_min_and_availability_filter(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token, min_stock_level=100)
    await _receive(client, token, fixture, "40")

    data = await _items(client, token, fixture)
    assert data["items"][0]["below_min"] is True
    assert data["items"][0]["min_stock_level"] == "100"
    assert data["summary"]["below_min"] == 1

    assert (await _items(client, token, fixture, availability="low"))["total"] == 1
    assert (await _items(client, token, fixture, availability="in_stock"))["total"] == 0
    assert (await _items(client, token, fixture, availability="out_of_stock"))["total"] == 0


async def test_search_category_and_batch_filters(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    order = await _receive(client, token, fixture, "10")

    assert (await _items(client, token, fixture, search=fixture["sku"].lower()))["total"] == 1
    assert (await _items(client, token, fixture, search="немає-такого"))["total"] == 0
    assert (await _items(client, token, fixture, category_id=fixture["category_id"]))["total"] == 1
    assert (await _items(client, token, fixture, inbound_order_id=order["inbound_order_id"]))["total"] == 1
    assert (await _items(client, token, fixture, inbound_order_id=order["inbound_order_id"] + 100000))["total"] == 0

    batches = await client.get(
        f"{STOCK}/batches", headers=auth(token), params={"warehouse_id": fixture["warehouse_id"]}
    )
    assert batches.status_code == 200, batches.text
    assert [b["inbound_order_id"] for b in batches.json()] == [order["inbound_order_id"]]
    assert batches.json()[0]["invoice_number"] == order["invoice_number"]


async def test_sold_out_product_stays_visible_as_out_of_stock(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    await _receive(client, token, fixture, "10")
    outbound = await _create_outbound(client, token, fixture, "10")
    posted = await client.post(f"{API}/outbound-orders/{outbound['outbound_order_id']}/post", headers=auth(token))
    assert posted.status_code == 200, posted.text

    data = await _items(client, token, fixture, availability="out_of_stock")
    assert data["total"] == 1
    assert Decimal(data["items"][0]["on_hand"]) == 0
    assert data["items"][0]["shelves"] == []


async def test_details_show_placements_and_reservations(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    order = await _receive(client, token, fixture, "10")
    outbound = await _create_outbound(client, token, fixture, "4")

    # Резерви поки створює лише відбір за вихідними накладними (окрема історія) - кладемо напряму
    async with async_session_maker() as session:
        stock_item = await session.scalar(
            select(StockItem).where(StockItem.product_id == fixture["product_id"]).order_by(StockItem.id)
        )
        order_item = await session.scalar(
            select(OutboundOrderItem).where(OutboundOrderItem.outbound_order_id == outbound["outbound_order_id"])
        )
        session.add(
            StockReservation(stock_item_id=stock_item.id, outbound_order_item_id=order_item.id, quantity=Decimal("4"))
        )
        await session.commit()

    response = await client.get(
        f"{STOCK}/items/{fixture['product_id']}",
        headers=auth(token),
        params={"warehouse_id": fixture["warehouse_id"]},
    )
    assert response.status_code == 200, response.text
    details = response.json()
    assert Decimal(details["reserved"]) == Decimal("4")
    assert Decimal(details["available"]) == Decimal("6")
    assert details["placements"]
    assert all(p["batch"] == order["invoice_number"] for p in details["placements"])
    assert all(p["lpn"] for p in details["placements"])
    assert sum(Decimal(p["on_hand"]) for p in details["placements"]) == Decimal("10")
    assert details["reservations"] == [
        {
            "outbound_order_id": outbound["outbound_order_id"],
            "invoice_number": outbound["invoice_number"],
            "quantity": "4",
        }
    ]

    missing = await client.get(
        f"{STOCK}/items/{fixture['product_id'] + 100000}",
        headers=auth(token),
        params={"warehouse_id": fixture["warehouse_id"]},
    )
    assert missing.status_code == 404


async def test_export_csv_and_xlsx(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token, min_stock_level=100)
    await _receive(client, token, fixture, "10")

    csv_response = await client.get(
        f"{STOCK}/items/export",
        headers=auth(token),
        params={"warehouse_id": fixture["warehouse_id"], "format": "csv"},
    )
    assert csv_response.status_code == 200, csv_response.text
    assert csv_response.headers["x-total-count"] == "1"
    assert "stock_" in csv_response.headers["content-disposition"]
    text = csv_response.content.decode("utf-8-sig")
    header, row = text.strip().split("\r\n")
    assert header.startswith("SKU;Товар;")
    assert row.startswith(f"{fixture['sku']};")
    assert row.endswith(";так")

    xlsx_response = await client.get(
        f"{STOCK}/items/export",
        headers=auth(token),
        params={"warehouse_id": fixture["warehouse_id"], "format": "xlsx"},
    )
    assert xlsx_response.status_code == 200
    assert xlsx_response.headers["content-type"].startswith("application/vnd.openxmlformats")


async def test_access_rules(client: AsyncClient):
    admin = await login(client, ADMIN)
    fixture = await _fixture(client, admin)
    params = {"warehouse_id": fixture["warehouse_id"]}

    worker = await login(client, WORKER)
    for path in ("/items", "/batches", "/items/export", "/details"):
        response = await client.get(f"{STOCK}{path}", headers=auth(worker), params=params)
        assert response.status_code == 403, (path, response.text)

    # Менеджер прив'язаний до іншого складу
    manager = await login(client, MANAGER)
    assert (await client.get(f"{STOCK}/items", headers=auth(manager), params=params)).status_code == 403
    # Свій склад - без warehouse_id
    assert (await client.get(f"{STOCK}/items", headers=auth(manager))).status_code == 200

    # Адміністратор має явно обрати склад
    assert (await client.get(f"{STOCK}/items", headers=auth(admin))).status_code == 422
