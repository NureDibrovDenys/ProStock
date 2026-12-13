"""Сторінка «Залишки товарів»: список по товарах, деталі, партії, експорт.

Доступ - root, administrator і менеджер свого складу; комірнику - 403.
Короткий GET /stock (суми для форм накладних) і GET /stock/details лишились в app/orders/router.py.
"""
from __future__ import annotations

import math

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_async_session
from app.core.enums import RoleName
from app.core.rbac import ADMIN_ROLES
from app.routers.map import _check_warehouse_access
from app.stock import adjustments, export, listing
from app.stock.listing import ProductStock, StockFilters, decimal_str
from app.stock.schemas import (
    StockAdjustmentCreate,
    StockAdjustmentResponse,
    StockAvailability,
    StockBatchOption,
    StockBatchRef,
    StockItemDetails,
    StockItemListResponse,
    StockItemRow,
    StockSummary,
)
from app.utils.role_checker import RoleChecker
from app.utils.security import require_roles

stock_items_router: APIRouter = APIRouter(prefix="/api/v1/stock", tags=["Stock"])

require_stock_viewer: RoleChecker = RoleChecker(
    RoleName.ROOT.value,
    RoleName.ADMIN.value,
    RoleName.WAREHOUSE_MANAGER.value,
)


def resolve_warehouse(current_user: dict, warehouse_id: int | None) -> int:
    """Менеджер працює зі своїм складом (чужий - 403), адміністратор обирає склад явно."""
    if current_user.get("role") in ADMIN_ROLES:
        if warehouse_id is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Вкажіть склад (warehouse_id)",
            )
        return warehouse_id
    own = current_user.get("warehouse_id")
    target = warehouse_id if warehouse_id is not None else own
    # Та сама відповідь, що й в інших ендпоінтах складу: 403 для чужого або непризначеного складу
    _check_warehouse_access(current_user, target if target is not None else -1)
    return target


def _row(item: ProductStock) -> StockItemRow:
    return StockItemRow(
        product_id=item.product_id,
        sku_code=item.sku_code,
        product_name=item.product_name,
        category_id=item.category_id,
        category_name=item.category_name,
        unit_of_measure=item.unit_of_measure,
        batches=[StockBatchRef(inbound_order_id=order_id, invoice_number=invoice) for order_id, invoice in item.batches],
        shelves=item.shelves,
        on_hand=decimal_str(item.on_hand),
        reserved=decimal_str(item.reserved),
        available=decimal_str(item.available),
        min_stock_level=decimal_str(item.min_stock_level),
        below_min=item.below_min,
        updated_at=item.updated_at,
    )


def _filters(
    search: str | None = Query(None, max_length=255, description="SKU або назва товару"),
    category_id: int | None = Query(None, gt=0),
    inbound_order_id: int | None = Query(None, gt=0, description="Партія - ID прихідної накладної"),
    availability: StockAvailability | None = Query(None),
) -> StockFilters:
    return StockFilters(
        search=search,
        category_id=category_id,
        inbound_order_id=inbound_order_id,
        availability=availability,
    )


@stock_items_router.get("/items", response_model=StockItemListResponse, summary="Залишки по товарах")
async def list_stock_items(
    warehouse_id: int | None = Query(None, gt=0),
    filters: StockFilters = Depends(_filters),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    current_user: dict = Depends(require_stock_viewer),
    session: AsyncSession = Depends(get_async_session),
) -> StockItemListResponse:
    warehouse_id = resolve_warehouse(current_user, warehouse_id)
    items, total = await listing.list_product_stock(session, warehouse_id, filters, page=page, page_size=page_size)
    summary = await listing.get_summary(session, warehouse_id)
    return StockItemListResponse(
        items=[_row(item) for item in items],
        total=total,
        page=page,
        page_size=page_size,
        pages=max(1, math.ceil(total / page_size)),
        summary=StockSummary(
            positions=summary.positions,
            batches=summary.batches,
            on_hand=decimal_str(summary.on_hand),
            reserved=decimal_str(summary.reserved),
            available=decimal_str(summary.available),
            below_min=summary.below_min,
        ),
    )


# Статичні шляхи - до /items/{product_id}
@stock_items_router.get("/items/export", summary="Експорт залишків у CSV або Excel")
async def export_stock_items(
    format: str = Query("csv", pattern="^(csv|xlsx)$"),
    warehouse_id: int | None = Query(None, gt=0),
    filters: StockFilters = Depends(_filters),
    current_user: dict = Depends(require_stock_viewer),
    session: AsyncSession = Depends(get_async_session),
) -> Response:
    warehouse_id = resolve_warehouse(current_user, warehouse_id)
    items, total = await listing.list_product_stock(session, warehouse_id, filters)

    if format == "xlsx":
        content = export.build_xlsx(items)
        media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        content = export.build_csv(items)
        media_type = "text/csv; charset=utf-8"

    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{export.export_filename(format)}"',
            "Cache-Control": "no-store",
            "X-Total-Count": str(total),
        },
    )


@stock_items_router.get(
    "/items/{product_id}",
    response_model=StockItemDetails,
    summary="Розміщення товару на полицях і резерви",
)
async def get_stock_item(
    product_id: int,
    warehouse_id: int | None = Query(None, gt=0),
    current_user: dict = Depends(require_stock_viewer),
    session: AsyncSession = Depends(get_async_session),
) -> StockItemDetails:
    warehouse_id = resolve_warehouse(current_user, warehouse_id)
    item = await listing.get_product_stock(session, warehouse_id, product_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Товару немає на цьому складі")
    return StockItemDetails(
        **_row(item).model_dump(),
        placements=await listing.get_placements(session, warehouse_id, product_id),
        reservations=await listing.get_reservations(session, warehouse_id, product_id),
    )


@stock_items_router.get("/batches", response_model=list[StockBatchOption], summary="Партії на складі")
async def list_stock_batches(
    warehouse_id: int | None = Query(None, gt=0),
    current_user: dict = Depends(require_stock_viewer),
    session: AsyncSession = Depends(get_async_session),
) -> list[StockBatchOption]:
    warehouse_id = resolve_warehouse(current_user, warehouse_id)
    return [StockBatchOption(**batch) for batch in await listing.list_batches(session, warehouse_id)]


@stock_items_router.post(
    "/placements/{stock_item_id}/adjust",
    response_model=StockAdjustmentResponse,
    summary="Ручна корекція залишку наявної позиції (адміністратор)",
)
async def adjust_stock_placement(
    request: Request,
    data: StockAdjustmentCreate,
    stock_item_id: int = Path(..., gt=0),
    warehouse_id: int = Query(..., gt=0),
    current_user: dict = Depends(require_roles(*ADMIN_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> StockAdjustmentResponse:
    try:
        return await adjustments.adjust_stock_item(
            session,
            warehouse_id=warehouse_id,
            stock_item_id=stock_item_id,
            data=data,
            user_id=current_user["id"],
            request=request,
        )
    except adjustments.AdjustmentNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except adjustments.AdjustmentConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
