from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_async_session
from app.core.enums import LpnStatus, RoleName, TaskStatus
from app.core.rbac import ADMIN_ROLES
from app.orders.models import InboundOrderItem
from app.products.models import Product
from app.stock import service as stock_service
from app.stock.models import LpnContainer, StockItem
from app.stock.schemas import (
    LpnLookupResponse,
    ScanLookupResponse,
    ShelfLookupResponse,
    ShelfLpnItemResponse,
    ShelfStockItemResponse,
    StockMoveRequest,
    StockMoveResponse,
)
from app.tasks.models import WarehouseTask, WarehouseTaskStep
from app.utils.role_checker import RoleChecker
from app.warehouses.models import Rack, Shelf
from app.warehouses.services import fill_service

scan_router: APIRouter = APIRouter(
    prefix="/api/v1/scan",
    tags=["Scan"],
)

stock_move_router: APIRouter = APIRouter(
    prefix="/api/v1/stock",
    tags=["Stock"],
)

require_warehouse_staff: RoleChecker = RoleChecker(
    RoleName.ROOT.value,
    RoleName.ADMIN.value,
    RoleName.WAREHOUSE_MANAGER.value,
    RoleName.WORKER.value,
)


def _scoped_warehouse_id(current_user: dict, warehouse_id: int | None) -> int | None:
    if current_user.get("role") in ADMIN_ROLES:
        return warehouse_id
    own = current_user.get("warehouse_id")
    if own is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Користувач не прив'язаний до жодного складу",
        )
    if warehouse_id is not None and warehouse_id != own:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Немає доступу до іншого складу",
        )
    return own


@scan_router.get(
    "/lookup",
    response_model=ScanLookupResponse,
    summary="Перегляд інформації про полицю або LPN за QR-кодом",
)
async def lookup_qr(
    qr: str = Query(..., min_length=1, max_length=255, description="QR-код полиці або LPN"),
    warehouse_id: int | None = Query(None, gt=0),
    current_user: dict = Depends(require_warehouse_staff),
    session: AsyncSession = Depends(get_async_session),
) -> ScanLookupResponse:
    code = qr.strip()
    if not code:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="QR-код не може бути порожнім",
        )

    scoped_wh = _scoped_warehouse_id(current_user, warehouse_id)

    shelf_stmt = (
        select(Shelf, Rack)
        .join(Rack, Shelf.rack_id == Rack.id)
        .where(Shelf.qr == code)
    )
    if scoped_wh is not None:
        shelf_stmt = shelf_stmt.where(Rack.warehouse_id == scoped_wh)

    shelf_row = (await session.execute(shelf_stmt)).first()
    if shelf_row is not None:
        shelf, rack = shelf_row
        fills = await fill_service.get_shelf_fills(session, rack.warehouse_id)
        fill = fills.get(shelf.id)

        stock_rows = (
            await session.execute(
                select(StockItem, Product)
                .join(Product, StockItem.product_id == Product.id)
                .where(StockItem.shelf_id == shelf.id)
                .order_by(Product.name.asc(), StockItem.package_type.asc())
            )
        ).all()

        lpn_rows = (
            await session.execute(
                select(LpnContainer, InboundOrderItem, Product)
                .outerjoin(
                    InboundOrderItem,
                    LpnContainer.inbound_order_item_id == InboundOrderItem.id,
                )
                .outerjoin(Product, InboundOrderItem.product_id == Product.id)
                .where(
                    LpnContainer.shelf_id == shelf.id,
                    LpnContainer.status == LpnStatus.STORED,
                )
                .order_by(LpnContainer.id.asc())
            )
        ).all()

        return ScanLookupResponse(
            type="shelf",
            shelf=ShelfLookupResponse(
                shelf_id=shelf.id,
                warehouse_id=rack.warehouse_id,
                rack_id=rack.id,
                rack_code=rack.code,
                shelf_code=shelf.code,
                qr=shelf.qr,
                status=shelf.status.value,
                inactive_reason=shelf.inactive_reason.value if shelf.inactive_reason else None,
                volume_fill_percent=fill.volume_fill_percent if fill else 0.0,
                weight_fill_percent=fill.weight_fill_percent if fill else 0.0,
                used_volume_m3=round(float(fill.used_volume_m3), 4) if fill else 0.0,
                total_volume_m3=round(float(fill.total_volume_m3), 4) if fill else 0.0,
                used_weight_kg=round(float(fill.used_weight_kg), 3) if fill else 0.0,
                max_weight_kg=round(float(shelf.max_weight), 3),
                items=[
                    ShelfStockItemResponse(
                        product_id=product.id,
                        product_name=product.name,
                        sku_code=product.sku_code,
                        package_type=stock_item.package_type,
                        unit_of_measure=product.unit_of_measure.value,
                        quantity=str(stock_item.quantity),
                    )
                    for stock_item, product in stock_rows
                ],
                lpns=[
                    ShelfLpnItemResponse(
                        lpn_container_id=lpn.id,
                        qr=lpn.qr,
                        product_id=product.id if product else None,
                        product_name=product.name if product else "",
                        sku_code=product.sku_code if product else "",
                        package_type=order_item.package_type if order_item else "",
                        quantity=str(lpn.quantity or 0),
                        status=lpn.status.value,
                    )
                    for lpn, order_item, product in lpn_rows
                ],
            ),
        )

    lpn_stmt = (
        select(LpnContainer, InboundOrderItem, Product)
        .outerjoin(
            InboundOrderItem,
            LpnContainer.inbound_order_item_id == InboundOrderItem.id,
        )
        .outerjoin(Product, InboundOrderItem.product_id == Product.id)
        .where(LpnContainer.qr == code)
    )
    if scoped_wh is not None:
        lpn_stmt = lpn_stmt.where(LpnContainer.warehouse_id == scoped_wh)

    lpn_row = (await session.execute(lpn_stmt)).first()
    if lpn_row is not None:
        lpn, order_item, product = lpn_row
        shelf_code: str | None = None
        shelf_qr: str | None = None
        rack_code: str | None = None
        if lpn.shelf_id is not None:
            s_row = (
                await session.execute(
                    select(Shelf, Rack)
                    .join(Rack, Shelf.rack_id == Rack.id)
                    .where(Shelf.id == lpn.shelf_id)
                )
            ).first()
            if s_row is not None:
                s_obj, r_obj = s_row
                shelf_code = s_obj.code
                shelf_qr = s_obj.qr
                rack_code = r_obj.code

        step_row = (
            await session.execute(
                select(WarehouseTaskStep, WarehouseTask)
                .join(WarehouseTask, WarehouseTaskStep.task_id == WarehouseTask.id)
                .where(
                    WarehouseTaskStep.lpn_container_id == lpn.id,
                    WarehouseTask.task_status != TaskStatus.CANCELED,
                )
                .order_by(WarehouseTask.id.desc())
                .limit(1)
            )
        ).first()
        task_id: int | None = None
        target_shelf_code: str | None = None
        target_rack_code: str | None = None
        if step_row is not None:
            step_obj, task_obj = step_row
            task_id = task_obj.id
            if step_obj.target_shelf_id is not None:
                t_row = (
                    await session.execute(
                        select(Shelf, Rack)
                        .join(Rack, Shelf.rack_id == Rack.id)
                        .where(Shelf.id == step_obj.target_shelf_id)
                    )
                ).first()
                if t_row is not None:
                    target_shelf_code = t_row[0].code
                    target_rack_code = t_row[1].code

        return ScanLookupResponse(
            type="lpn",
            lpn=LpnLookupResponse(
                lpn_container_id=lpn.id,
                warehouse_id=lpn.warehouse_id,
                qr=lpn.qr,
                status=lpn.status.value,
                product_id=product.id if product else None,
                product_name=product.name if product else "",
                sku_code=product.sku_code if product else "",
                package_type=order_item.package_type if order_item else "",
                unit_of_measure=product.unit_of_measure.value if product else "",
                quantity=str(lpn.quantity or 0),
                shelf_id=lpn.shelf_id,
                shelf_code=shelf_code,
                shelf_qr=shelf_qr,
                rack_code=rack_code,
                task_id=task_id,
                target_shelf_code=target_shelf_code,
                target_rack_code=target_rack_code,
            ),
        )

    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=f"QR-код '{code}' не знайдено на складі",
    )


@stock_move_router.post(
    "/move",
    response_model=StockMoveResponse,
    summary="Перемістити товар або LPN-контейнер на іншу полицю",
)
async def move_stock_endpoint(
    payload: StockMoveRequest,
    current_user: dict = Depends(require_warehouse_staff),
    session: AsyncSession = Depends(get_async_session),
) -> StockMoveResponse:
    user_id = current_user.get("id")
    if not isinstance(user_id, int) or isinstance(user_id, bool) or user_id <= 0:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Недійсний ідентифікатор користувача",
        )

    scoped_wh = _scoped_warehouse_id(current_user, None)
    try:
        result = await stock_service.move_stock(
            session,
            user_id=user_id,
            to_shelf_qr=payload.to_shelf_qr,
            warehouse_id=scoped_wh,
            lpn_container_id=payload.lpn_container_id,
            from_shelf_id=payload.from_shelf_id,
            product_id=payload.product_id,
            package_type=payload.package_type,
            quantity=payload.quantity,
        )
    except stock_service.MoveStockError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from None

    return StockMoveResponse(
        message=f"Переміщено на полицю {result.to_rack_code} · {result.to_shelf_code}",
        from_shelf_id=result.from_shelf_id,
        from_shelf_code=result.from_shelf_code,
        to_shelf_id=result.to_shelf_id,
        to_shelf_code=result.to_shelf_code,
        to_rack_code=result.to_rack_code,
        to_shelf_qr=result.to_shelf_qr,
        product_id=result.product_id,
        product_name=result.product_name,
        quantity=str(result.quantity),
        lpn_container_id=result.lpn_container_id,
    )
