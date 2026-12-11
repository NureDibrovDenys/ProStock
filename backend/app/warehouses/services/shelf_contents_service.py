
from __future__ import annotations

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import LpnStatus
from app.products.models import Product
from app.stock.models import LpnContainer, StockItem
from app.warehouses.models import Shelf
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
    """Повертає залишки товарів за партіями та LPN полиці."""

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

    return ShelfContentsResponse(
        shelf_id=shelf.id,
        shelf_code=shelf.code,
        items=items,
        lpn_containers=lpn_containers,
    )