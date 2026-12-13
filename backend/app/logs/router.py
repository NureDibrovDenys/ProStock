from __future__ import annotations

import math
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_async_session
from app.core.enums import AuditEventType, AuditEntityType, StockMovementType
from app.core.rbac import AUDIT_LOG_READ_ROLES
from app.logs import crud
from app.logs.schemas import (
    AuditLogListResponse,
    AuditLogRead,
    StockMovementLogListResponse,
    StockMovementLogRead,
)
from app.utils.security import require_roles

router: APIRouter = APIRouter(
    prefix="/api/v1/logs",
    tags=["Audit Logs"],
    dependencies=[Depends(require_roles(*AUDIT_LOG_READ_ROLES))],
)


@router.get(
    "/audit",
    response_model=AuditLogListResponse,
    summary="System log of user actions",
)
async def list_audit_logs(
    date_from: datetime | None = Query(
        None,
        description="Start of period (ISO 8601)"
    ),
    date_to: datetime | None = Query(
        None,
        description="End of period (ISO 8601)"
    ),
    user_id: int | None = Query(
        None, gt=0,
        description="User ID"
    ),
    action: AuditEventType | None = Query(
        None,
        description="Event type"
    ),
    entity_type: AuditEntityType | None = Query(
        None,
        description="Entity type"
    ),
    entity_id: int | None = Query(
        None, gt=0,
        description="Entity ID"
    ),
    search: str | None = Query(
        None, min_length=1, max_length=100,
        description="Search by email, full name, SKU, order number, or LPN",
    ),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    session: AsyncSession = Depends(get_async_session),
) -> AuditLogListResponse:
    items, total = await crud.list_audit_logs(
        session,
        date_from=date_from,
        date_to=date_to,
        user_id=user_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        search=search,
        page=page,
        page_size=page_size,
    )
    return AuditLogListResponse(
        items=[AuditLogRead.model_validate(item) for item in items],
        total=total,
        page=page,
        page_size=page_size,
        pages=max(1, math.ceil(total / page_size)),
    )


@router.get(
    "/movements",
    response_model=StockMovementLogListResponse,
    summary="Detailed log of products and batch movements",
)
async def list_stock_movements(
    date_from: datetime | None = Query(
        None,
        description="Start of period (ISO 8601)",
    ),
    date_to: datetime | None = Query(
        None,
        description="End of period (ISO 8601)",
    ),
    warehouse_id: int | None = Query(
        None, gt=0,
        description="Warehouse ID",
    ),
    product_id: int | None = Query(
        None, gt=0,
        description="Product ID",
    ),
    sku_code: str | None = Query(
        None, min_length=1, max_length=100,
        description="Product SKU code",
    ),
    inbound_order_id: int | None = Query(
        None, gt=0,
        description="Inbound order (batch) ID",
    ),
    invoice_number: str | None = Query(
        None, min_length=1, max_length=50,
        description="Inbound invoice (batch) number",
    ),
    lpn_container_id: int | None = Query(
        None, gt=0,
        description="LPN container ID",
    ),
    lpn_qr: str | None = Query(
        None, min_length=1, max_length=255,
        description="LPN QR code (e.g. LPN-0000025)",
    ),
    shelf_id: int | None = Query(
        None, gt=0,
        description="Source or destination shelf ID",
    ),
       shelf_code: str | None = Query(
        None, min_length=1, max_length=50,
        description="Source or destination shelf code (combine with rack_code and warehouse_id)",
    ),
    source_shelf_id: int | None = Query(
        None, gt=0,
        description="Source shelf ID",
    ),
    source_shelf_code: str | None = Query(
        None, min_length=1, max_length=50,
        description="Source shelf code",
    ),
    destination_shelf_id: int | None = Query(
        None, gt=0,
        description="Destination shelf ID",
    ),
    destination_shelf_code: str | None = Query(
        None, min_length=1, max_length=50,
        description="Destination shelf code",
    ),
    rack_code: str | None = Query(
        None, min_length=1, max_length=30,
        description="Source or destination rack code (within a warehouse)",
    ),
    order_id: int | None = Query(
        None, gt=0,
        description="Related inbound/outbound order ID",
    ),
    user_id: int | None = Query(
        None, gt=0,
        description="Performer user ID",
    ),
    movement_type: StockMovementType | None = Query(
        None,
        description="Stock movement type (putaway, picking, correction)",
    ),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    session: AsyncSession = Depends(get_async_session),
) -> StockMovementLogListResponse:
    items, total = await crud.list_stock_movements(
        session,
        date_from=date_from,
        date_to=date_to,
        warehouse_id=warehouse_id,
        product_id=product_id,
        sku_code=sku_code,
        inbound_order_id=inbound_order_id,
        invoice_number=invoice_number,
        lpn_container_id=lpn_container_id,
        lpn_qr=lpn_qr,
        shelf_id=shelf_id,
        shelf_code=shelf_code,
        source_shelf_id=source_shelf_id,
        source_shelf_code=source_shelf_code,
        destination_shelf_id=destination_shelf_id,
        destination_shelf_code=destination_shelf_code,
        rack_code=rack_code,
        order_id=order_id,
        user_id=user_id,
        movement_type=movement_type,
        page=page,
        page_size=page_size,
    )
    return StockMovementLogListResponse(
        items=[StockMovementLogRead(**item) for item in items],
        total=total,
        page=page,
        page_size=page_size,
        pages=max(1, math.ceil(total / page_size)),
    )
