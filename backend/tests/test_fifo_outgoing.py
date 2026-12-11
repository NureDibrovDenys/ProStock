"""FIFO-списання залишків при проведенні вихідної накладної."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from httpx import AsyncClient
from sqlalchemy import select

from app.core.db import async_session_maker
from app.stock.models import StockItem
from tests.utils import (
    ADMIN,
    API,
    auth,
    create_category,
    create_product,
    create_recipient,
    create_warehouse_with_shelves,
    login,
    unique,
)

OUTBOUND = f"{API}/outbound-orders"


async def _stock(
    warehouse_id: int,
    product_id: int,
    shelf_id: int,
    quantity: str,
    received_at: datetime,
) -> int:
    """Кладе залишок на полицю із заданою датою надходження."""

    async with async_session_maker() as session:
        item = StockItem(
            product_id=product_id,
            shelf_id=shelf_id,
            warehouse_id=warehouse_id,
            quantity=Decimal(quantity),
            package_type="box",
            created_at=received_at,
        )
        session.add(item)
        await session.flush()
        await session.commit()
        return item.id


async def _post_outbound(
    client: AsyncClient,
    token: str,
    *,
    warehouse_id: int,
    recipient_id: int,
    product_id: int,
    quantity: str,
) -> dict:
    created = await client.post(
        OUTBOUND,
        headers=auth(token),
        json={
            "recipient_id": recipient_id,
            "warehouse_id": warehouse_id,
            "planned_shipment_date": "2026-12-03T00:00:00Z",
            "invoice_number": unique("OUT"),
            "items": [
                {
                    "product_id": product_id,
                    "quantity": quantity,
                    "package_type": "box",
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    posted = await client.post(
        f"{OUTBOUND}/{created.json()['outbound_order_id']}/post",
        headers=auth(token),
    )
    assert posted.status_code == 200, posted.text
    return created.json()


async def _movements(product_id: int) -> list[StockItem]:
    async with async_session_maker() as session:
        return list(
            (
                await session.scalars(
                    select(StockItem).where(StockItem.product_id == product_id)
                )
            ).all()
        )


async def test_outgoing_takes_oldest_stock_first(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture = await create_warehouse_with_shelves(
        [
            {"code": "OLD", "width": "2.0", "length": "1.0", "height": "1.0"},
            {"code": "NEW", "width": "2.0", "length": "1.0", "height": "1.0"},
        ]
    )
    category_id = await create_category(client, token)
    product_id = await create_product(client, token, category_id)
    recipient_id = await create_recipient(client, token)

    warehouse_id = fixture["warehouse_id"]
    old_shelf, new_shelf = fixture["shelf_ids"]
    now = datetime.now(tz=timezone.utc)

    # Стара партія надійшла 10 днів тому (5 шт), нова - сьогодні (5 шт).
    await _stock(warehouse_id, product_id, old_shelf, "5", now - timedelta(days=10))
    await _stock(warehouse_id, product_id, new_shelf, "5", now)

    await _post_outbound(
        client,
        token,
        warehouse_id=warehouse_id,
        recipient_id=recipient_id,
        product_id=product_id,
        quantity="6",
    )

    remaining = await _movements(product_id)
    by_shelf = {item.shelf_id: item.quantity for item in remaining}
    # Стара партія списана повністю, з нової взято лише 1 шт.
    assert old_shelf not in by_shelf
    assert by_shelf[new_shelf] == Decimal("4.000")


async def test_outgoing_may_span_several_batches(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture = await create_warehouse_with_shelves(
        [
            {"code": "B1", "width": "2.0", "length": "1.0", "height": "1.0"},
            {"code": "B2", "width": "2.0", "length": "1.0", "height": "1.0"},
        ]
    )
    category_id = await create_category(client, token)
    product_id = await create_product(client, token, category_id)
    recipient_id = await create_recipient(client, token)

    warehouse_id = fixture["warehouse_id"]
    first_shelf, second_shelf = fixture["shelf_ids"]
    now = datetime.now(tz=timezone.utc)
    await _stock(warehouse_id, product_id, first_shelf, "2", now - timedelta(days=5))
    await _stock(warehouse_id, product_id, second_shelf, "2", now - timedelta(days=2))

    await _post_outbound(
        client,
        token,
        warehouse_id=warehouse_id,
        recipient_id=recipient_id,
        product_id=product_id,
        quantity="3",
    )

    remaining = await _movements(product_id)
    by_shelf = {item.shelf_id: item.quantity for item in remaining}
    assert by_shelf[second_shelf] == Decimal("1.000")
    assert first_shelf not in by_shelf
