
from __future__ import annotations

from typing import Any

from collections.abc import Sequence

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload
from sqlalchemy.orm.interfaces import LoaderOption

from app.core.enums import OrderStatus, SupplierStatus
from app.orders.models import InboundOrder, InboundOrderItem
from app.orders.schemas import (
    InboundOrderUpdate,
    InboundOrderCreate
)
from app.products.models import Product, Supplier
from app.warehouses.models import Warehouse

class InboundOrderNotFoundError(Exception):
    pass

class SupplierNotFoundError(Exception):
    pass

class SupplierNotActiveError(Exception):
    pass

def _ensure_supplier_active(supplier: Supplier) -> None:
    # Неактивний (архів) або заблокований постачальник не бере участі в нових поставках
    if supplier.status != SupplierStatus.ACTIVE:
        raise SupplierNotActiveError(
            f"Постачальник «{supplier.company_name}» має статус «{supplier.status.value}» - "
            "оберіть активного постачальника"
        )

class ProductNotFoundError(Exception):
    pass

class WarehouseNotFoundError(Exception):
    pass

class InvoiceNumberAlreadyExistsError(Exception):
    pass

class InboundOrderCannotBeDeletedError(Exception):
    pass

async def get_inbound_order(
    session: AsyncSession,
    inbound_order_id: int,
    *,
    options: Sequence[LoaderOption] | None = None,
) -> InboundOrder:
    
    if options is None:
        options = [
            joinedload(
                InboundOrder.supplier,
                innerjoin=True
            ),
            selectinload(
                InboundOrder.items
            ).selectinload(
                InboundOrderItem.product
            ),
        ]
    
    inbound_order: InboundOrder | None = await session.scalar(
        select(InboundOrder)
        .where(InboundOrder.id == inbound_order_id)
        .options(*options)
        .execution_options(populate_existing=True)
    )
    return inbound_order

async def list_inbound_orders(
    session: AsyncSession,
    *,
    search: str | None = None,
    order_status: OrderStatus | None = None,
    supplier_id: int | None = None,
    warehouse_id: int | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[InboundOrder], int]:
    
    conditions: list = []
    
    if supplier_id is not None:
        conditions.append(InboundOrder.supplier_id == supplier_id)
    if warehouse_id is not None:
        conditions.append(InboundOrder.warehouse_id == warehouse_id)
    if order_status is not None:
        conditions.append(InboundOrder.order_status == order_status)
    
    if search and search.strip():
        pattern: str = f"%{search.strip()}%"
        conditions.append(
            or_(InboundOrder.invoice_number.ilike(pattern))
        )
    
    count_stmt = select(func.count(InboundOrder.id)).where(*conditions)
    count_result = await session.scalar(count_stmt)
    total: int = count_result or 0
    
    orders_stmt = (
        select(InboundOrder)
        .options(
            joinedload(InboundOrder.supplier),
            selectinload(
                InboundOrder.items
            ).selectinload(
                InboundOrderItem.product
            )
        )
        .where(*conditions)
        .order_by(InboundOrder.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    
    result = await session.scalars(orders_stmt)
    return list(result.all()), total

async def create_inbound_order(
    session: AsyncSession,
    data: InboundOrderCreate,
    created_by_user_id: int,
) -> InboundOrder:
    
    supplier: Supplier | None = await session.get(
        Supplier, data.supplier_id
    )
    if supplier is None:
        raise SupplierNotFoundError(
            f"Supplier with ID {data.supplier_id} not found"
        )
    _ensure_supplier_active(supplier)

    warehouse = await session.get(Warehouse, data.warehouse_id)
    if warehouse is None:
        raise WarehouseNotFoundError(
            f"Warehouse with ID {data.warehouse_id} not found"
        )

    product_ids: list[int] = [item.product_id for item in data.items]
    if product_ids:
        found_products = await session.scalars(
            select(Product.id)
            .where(Product.id.in_(product_ids))
        )
        found_ids = set(found_products.all())
        missing_ids = set(product_ids) - found_ids
        if missing_ids:
            raise ProductNotFoundError(
                f"Product IDs {missing_ids} not found"
            )
    
    inbound_order: InboundOrder = InboundOrder(
        supplier_id=data.supplier_id,
        warehouse_id=data.warehouse_id,
        invoice_number=data.invoice_number,
        expected_delivery_date=data.expected_delivery_date,
        order_status=data.order_status,
        created_by_user_id=created_by_user_id,
    )
    session.add(inbound_order)
    
    try:
        await session.flush()
        
        for item_data in data.items:
            item: InboundOrderItem = InboundOrderItem(
                inbound_order_id=inbound_order.id,
                product_id=item_data.product_id,
                quantity=item_data.quantity,
                package_type=item_data.package_type,
            )
            session.add(item)
        
        await session.commit()
    except IntegrityError as e:
        await session.rollback()
        
        original_error = getattr(e, "orig", None)
        if (
            original_error
            and getattr(original_error, "sqlstate", None) == "23505"
        ):
            raise InvoiceNumberAlreadyExistsError(
                f"Invoice number '{inbound_order.invoice_number}' already exists"
            ) from e
        raise
        
    created_inbound_order: InboundOrder = await get_inbound_order(
        session, inbound_order.id
    )
    return created_inbound_order

async def update_inbound_order(
    session: AsyncSession,
    inbound_order: InboundOrder,
    data: InboundOrderUpdate,
) -> InboundOrder:
    
    update_data: dict[str, Any] = data.model_dump(exclude_unset=True)
    items_data: list[dict[str, Any]] | None = update_data.pop("items", None)
    
    if (
        "supplier_id" in update_data
        and update_data["supplier_id"] != inbound_order.supplier_id
    ):
        supplier: Supplier | None = await session.get(
            Supplier, update_data["supplier_id"]
        )
        if supplier is None:
            raise SupplierNotFoundError(
                f"Supplier with ID {update_data['supplier_id']} not found"
            )
        _ensure_supplier_active(supplier)

    if (
        "warehouse_id" in update_data
        and update_data["warehouse_id"] != inbound_order.warehouse_id
    ):
        warehouse: Warehouse | None = await session.get(
            Warehouse, update_data["warehouse_id"]
        )
        if warehouse is None:
            raise WarehouseNotFoundError(
                f"Warehouse with ID {update_data['warehouse_id']} not found"
            )
    
    if (
        "invoice_number" in update_data
        and update_data["invoice_number"] != inbound_order.invoice_number
    ):
        existing = await session.scalar(
            select(InboundOrder.id)
            .where(
                InboundOrder.invoice_number == update_data["invoice_number"],
                InboundOrder.id != inbound_order.id,
            )
        )
        if existing is not None:
            raise InvoiceNumberAlreadyExistsError(
                f"Invoice number '{update_data['invoice_number']}' already exists"
            )
        
    for field, value in update_data.items():
        setattr(inbound_order, field, value)
    
    if items_data is not None:
        # model_dump() перетворив позиції на dict, атрибутного доступу в них немає
        product_ids = [item["product_id"] for item in items_data]
        if product_ids:
            found_products = await session.scalars(
                select(Product.id)
                .where(Product.id.in_(product_ids))
            )
            found_ids = set(found_products.all())
            missing_ids = set(product_ids) - found_ids
            if missing_ids:
                raise ProductNotFoundError(
                    f"Products IDs {missing_ids} not found"
                )
        
        inbound_order.items.clear()
        for item_data in items_data:
            item: InboundOrderItem = InboundOrderItem(
                inbound_order_id=inbound_order.id,
                product_id=item_data["product_id"],
                quantity=item_data["quantity"],
                package_type=item_data["package_type"],
            )
            session.add(item)
        
    try:
        await session.commit()
    except IntegrityError as e:
        await session.rollback()
        raise InvoiceNumberAlreadyExistsError(
            "Data integrity error when updating an inbound invoice"
        ) from e
    updated_inbound_order: InboundOrder = await get_inbound_order(
        session, inbound_order.id
    )
    return updated_inbound_order

async def delete_inbound_order(
    session: AsyncSession,
    inbound_order: InboundOrder,
) -> None:
    
    if (
        inbound_order.order_status not in (
            OrderStatus.DRAFT, OrderStatus.CANCELED
        )
    ):
        raise InboundOrderCannotBeDeletedError(
            "It is not possible to delete inbound order "
            "that is already being processed or has been completed"
        )
    
    try:
        await session.delete(inbound_order)
        await session.commit()
    except IntegrityError as e:
        await session.rollback()
        raise InboundOrderCannotBeDeletedError(
            "The invoice cannot be deleted "
            "due to the existence of relates records"
        ) from e


async def list_inbound_order_lpn_containers(
    session: AsyncSession,
    inbound_order_id: int,
) -> list[dict[str, Any]]:
    """LPN-контейнери, створені під час проведення накладної."""

    from app.stock.models import LpnContainer
    from app.warehouses.models import Rack, Shelf

    stmt = (
        select(
            LpnContainer.id,
            LpnContainer.qr,
            LpnContainer.quantity,
            LpnContainer.shelf_id,
            LpnContainer.created_at,
            Shelf.code,
            Rack.code,
            Product.name,
            Product.sku_code,
            LpnContainer.status,
        )
        .join(
            InboundOrderItem,
            LpnContainer.inbound_order_item_id == InboundOrderItem.id,
        )
        .join(Product, InboundOrderItem.product_id == Product.id)
        .outerjoin(Shelf, LpnContainer.shelf_id == Shelf.id)
        .outerjoin(Rack, Shelf.rack_id == Rack.id)
        .where(InboundOrderItem.inbound_order_id == inbound_order_id)
        .order_by(LpnContainer.id)
    )
    rows = (await session.execute(stmt)).all()
    return [
        {
            "lpn_container_id": row[0],
            "qr": row[1],
            "quantity": row[2],
            "shelf_id": row[3],
            "created_at": row[4],
            "shelf_code": row[5],
            "rack_code": row[6],
            "product_name": row[7],
            "sku_code": row[8],
            "status": row[9],
        }
        for row in rows
    ]
