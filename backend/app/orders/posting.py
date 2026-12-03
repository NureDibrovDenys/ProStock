
from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import LpnStatus, OrderStatus
from app.orders.models import InboundOrder, OutboundOrder
from app.stock import service as stock_service

class OrderCannotBePostedError(Exception):
    pass

async def _lock_order_status(
    session: AsyncSession,
    order_id: int,
    model: type[InboundOrder] | type[OutboundOrder],
) -> OrderStatus:
    
    status = await session.scalar(
        select(model.order_status)
        .where(model.id == order_id)
        .with_for_update()
    )
    if status is None:
        raise OrderCannotBePostedError(f"Накладну {order_id} не знайдено")
    return status

async def _create_lpn_containers(
    session: AsyncSession,
    order: InboundOrder,
    placements: list[stock_service.ShelfPlacement],
) -> None:
    """Кожне фактичне розміщення отримує LPN-контейнер з власним QR."""

    items_by_key = {
        (item.product_id, item.package_type): item for item in order.items
    }
    for placement in placements:
        item = items_by_key.get((placement.product_id, placement.package_type))
        if item is None:
            continue
        await stock_service.create_lpn_container(
            session,
            order.warehouse_id,
            inbound_order_item_id=item.id,
            shelf_id=placement.shelf_id,
            quantity=placement.quantity,
            # Поки проведення одразу кладе товар на полицю (до переходу на сканування).
            status=LpnStatus.STORED,
        )


def _ensure_draft(order_status: OrderStatus, invoice_number: str) -> None:
    if order_status != OrderStatus.DRAFT:
        raise OrderCannotBePostedError(
            f"Накладну {invoice_number} не можна провести: "
            f"статус «{order_status.value}» (провести можна лише чернетку)"
        )

async def post_inbound_order(
    session: AsyncSession,
    order: InboundOrder,
    user_id: int,
    placements: list[stock_service.ShelfPlacement] | None = None,
) -> InboundOrder:
    """placements - якщо передано, сюди потрапить фактичне розміщення по полицях."""
    status = await _lock_order_status(session, order.id, InboundOrder)
    _ensure_draft(status, order.invoice_number)

    items = [
        (item.product_id, Decimal(str(item.quantity)), item.package_type)
        for item in order.items
    ]
    if not items:
        raise OrderCannotBePostedError("Накладна без позицій не може бути проведена")

    actual_placements: list[stock_service.ShelfPlacement] = []
    shortages = await stock_service.place_incoming(
        session,
        order.warehouse_id,
        items,
        user_id=user_id,
        order_id=order.id,
        placements=actual_placements,
    )
    if shortages:
        raise stock_service.InsufficientCapacityError(shortages)

    if placements is not None:
        placements.extend(actual_placements)
    await _create_lpn_containers(session, order, actual_placements)

    order.order_status = OrderStatus.COMPLETED
    await session.commit()
    return order

async def post_outbound_order(
    session: AsyncSession,
    order: OutboundOrder,
    user_id: int,
) -> OutboundOrder:
    
    status = await _lock_order_status(session, order.id, OutboundOrder)
    _ensure_draft(status, order.invoice_number)

    items = [
        (item.product_id, Decimal(str(item.quantity)), item.package_type)
        for item in order.items
    ]
    if not items:
        raise OrderCannotBePostedError("Накладна без позицій не може бути проведена")

    await stock_service.remove_outgoing(
        session,
        order.warehouse_id,
        items,
        user_id=user_id,
        order_id=order.id,
    )

    order.order_status = OrderStatus.COMPLETED
    await session.commit()
    return order
