
from __future__ import annotations

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import LpnStatus
from app.orders.models import InboundOrder, InboundOrderItem
from app.products.models import Product
from app.stock.models import LpnContainer, StockItem
from app.warehouses.models import Rack, Shelf
from app.warehouses.services import fill_service
from app.warehouses.schemas import (
    ShelfContentsResponse,
    ShelfLpnResponse,
    ShelfStockItemResponse,
)


async def get_shelf_contents(
    session: AsyncSession,
    warehouse_id: int,
    shelf: Shelf,
) -> ShelfContentsResponse:
    """Повертає залишки товарів за партіями та LPN полиці.

    Партія - номер прихідної накладної, з якої прийшов LPN. Залишки без LPN
    (до появи контейнерів) партії не мають.
    """

    stock_stmt = (
        select(
            StockItem.id,
            StockItem.product_id,
            Product.name,
            Product.sku_code,
            StockItem.quantity,
            StockItem.package_type,
            StockItem.lpn_container_id,
            LpnContainer.qr,
            InboundOrder.id,
            InboundOrder.invoice_number,
        )
        .join(Product, Product.id == StockItem.product_id)
        .outerjoin(
            LpnContainer,
            and_(
                LpnContainer.id == StockItem.lpn_container_id,
                LpnContainer.warehouse_id == warehouse_id,
                LpnContainer.shelf_id == shelf.id,
            ),
        )
        .outerjoin(
            InboundOrderItem,
            InboundOrderItem.id == LpnContainer.inbound_order_item_id,
        )
        .outerjoin(
            InboundOrder,
            InboundOrder.id == InboundOrderItem.inbound_order_id,
        )
        .where(
            StockItem.warehouse_id == warehouse_id,
            StockItem.shelf_id == shelf.id,
            StockItem.quantity > 0,
        )
        .order_by(Product.name, StockItem.id)
    )

    stock_rows = (await session.execute(stock_stmt)).all()

    items = [
        ShelfStockItemResponse(
            stock_item_id=stock_item_id,
            product_id=product_id,
            product_name=product_name,
            sku_code=sku_code,
            quantity=quantity,
            package_type=package_type,
            lpn_container_id=lpn_container_id,
            lpn_qr=lpn_qr,
            inbound_order_id=inbound_order_id,
            batch=batch,
        )
        for (
            stock_item_id,
            product_id,
            product_name,
            sku_code,
            quantity,
            package_type,
            lpn_container_id,
            lpn_qr,
            inbound_order_id,
            batch,
        ) in stock_rows
    ]

    lpn_stmt = (
        select(LpnContainer)
        .where(
            LpnContainer.warehouse_id == warehouse_id,
            LpnContainer.shelf_id == shelf.id,
            LpnContainer.status.in_(
                (
                    LpnStatus.PLANNED,
                    LpnStatus.RECEIVED,
                    LpnStatus.STORED,
                )
            ),
        )
        .order_by(LpnContainer.id)
    )

    containers = (await session.scalars(lpn_stmt)).all()

    lpn_containers = [
        ShelfLpnResponse(
            lpn_container_id=container.id,
            qr=container.qr,
            quantity=container.quantity,
            status=container.status,
        )
        for container in containers
    ]

    fill = (await fill_service.get_shelf_fills(session, warehouse_id)).get(shelf.id)

    return ShelfContentsResponse(
        shelf_id=shelf.id,
        shelf_code=shelf.code,
        rack_code=shelf.rack.code if shelf.rack is not None else None,
        qr=shelf.qr,
        status=shelf.status,
        inactive_reason=shelf.inactive_reason,
        volume_fill_percent=fill.volume_fill_percent if fill is not None else 0.0,
        weight_fill_percent=fill.weight_fill_percent if fill is not None else 0.0,
        used_weight_kg=round(float(fill.used_weight_kg), 3) if fill is not None else 0.0,
        max_weight_kg=round(float(shelf.max_weight), 3),
        items=items,
        lpn_containers=lpn_containers,
    )


async def find_shelf_by_qr(
    session: AsyncSession,
    warehouse_id: int,
    qr: str,
) -> Shelf | None:
    """Полиця складу за QR-кодом етикетки; полиця іншого складу - як не знайдена."""

    return await session.scalar(
        select(Shelf)
        .join(Rack, Rack.id == Shelf.rack_id)
        .where(Shelf.qr == qr.strip(), Rack.warehouse_id == warehouse_id)
    )
