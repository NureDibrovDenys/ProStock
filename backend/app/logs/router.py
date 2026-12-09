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
    date_from: datetime | None = Query(None),
    date_to: datetime | None = Query(None),
    warehouse_id: int | None = Query(None, gt=0),
    product_id: int | None = Query(None, gt=0),
    sku_code: str | None = Query(None, min_length=1, max_length=100),
    shelf_id: int | None = Query(None, gt=0),
    order_id: int | None = Query(None, gt=0),
    user_id: int | None = Query(None, gt=0),
    movement_type: StockMovementType | None = Query(None),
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
        shelf_id=shelf_id,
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
