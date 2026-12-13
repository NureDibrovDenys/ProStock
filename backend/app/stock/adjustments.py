"""Ручна інвентаризаційна корекція наявного залишку та її аудит.

Операція адміністративна, не призначена для масового імпорту чи паралельної
роботи з накладними. Не створює нові партії або LPN.
"""
from __future__ import annotations

from decimal import Decimal

from fastapi import Request
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import (
    AuditEntityType, AuditEventType, LpnStatus, ShelfStatus, StockMovementType,
    TaskStatus, TaskStepStatus,
)
from app.core.units import volume_m3
from app.logs import crud as audit_crud
from app.products.models import Product
from app.stock import service as stock_service
from app.stock.models import LpnContainer, StockItem, StockMovement, StockReservation
from app.stock.schemas import StockAdjustmentCreate, StockAdjustmentResponse
from app.tasks.models import WarehouseTask, WarehouseTaskStep
from app.warehouses.models import Rack, Shelf


class AdjustmentNotFound(Exception):
    pass


class AdjustmentConflict(Exception):
    pass


async def adjust_stock_item(
    session: AsyncSession,
    *,
    warehouse_id: int,
    stock_item_id: int,
    data: StockAdjustmentCreate,
    user_id: int,
    request: Request | None = None,
) -> StockAdjustmentResponse:
    try:
        # Планування відбору читає stock_item без блокування рядків. Коротке
        # NOWAIT-блокування таблиць не дає побудувати план на старому залишку.
        # Якщо інша складська транзакція вже працює, корекція поверне 409.
        await session.execute(text(
            "LOCK TABLE stock_item, lpn_container, stock_reservation "
            "IN ACCESS EXCLUSIVE MODE NOWAIT"
        ))
        # Розміри товарів і полиць та належність стелажа мають залишатися
        # стабільними під час перевірки місткості; читання цих таблиць дозволене.
        await session.execute(text(
            "LOCK TABLE shelf, rack, product IN SHARE MODE NOWAIT"
        ))

        stock = await session.scalar(
            select(StockItem).where(
                StockItem.id == stock_item_id,
                StockItem.warehouse_id == warehouse_id,
            ).with_for_update()
        )
        if stock is None:
            raise AdjustmentNotFound("Позицію залишку на цьому складі не знайдено")

        old = stock.quantity
        new = data.new_quantity
        delta = new - old
        if old != data.expected_quantity:
            raise AdjustmentConflict("Залишок змінився; оновіть дані та повторіть корекцію")
        if not delta:
            raise AdjustmentConflict("Нова кількість збігається з поточною")

        product = await session.get(Product, stock.product_id)
        shelf = await session.get(Shelf, stock.shelf_id)
        rack = await session.get(Rack, shelf.rack_id) if shelf else None
        if product is None or shelf is None or rack is None or rack.warehouse_id != warehouse_id:
            raise AdjustmentConflict("Некоректний зв'язок товару, полиці або складу")
        if new % stock_service.quantity_step(product) != 0:
            raise AdjustmentConflict("Кількість не відповідає одиниці вимірювання товару")

        reserved = await session.scalar(
            select(func.coalesce(func.sum(StockReservation.quantity), 0)).where(
                StockReservation.stock_item_id == stock.id
            )
        )
        if new < reserved:
            raise AdjustmentConflict("Нова кількість менша за зарезервовану")

        # Незавершені кроки можуть посилатися на цю полицю без StockReservation.
        active_step = await session.scalar(
            select(WarehouseTaskStep.id)
            .join(WarehouseTask, WarehouseTask.id == WarehouseTaskStep.warehouse_task_id)
            .where(
                WarehouseTask.warehouse_id == warehouse_id,
                WarehouseTask.task_status.in_((TaskStatus.NEW, TaskStatus.ASSIGNED, TaskStatus.IN_PROGRESS)),
                WarehouseTaskStep.step_status == TaskStepStatus.PENDING,
                WarehouseTaskStep.product_id == stock.product_id,
                WarehouseTaskStep.target_shelf_id == stock.shelf_id,
            ).limit(1)
        )
        if active_step is not None:
            raise AdjustmentConflict("Для товару на цій полиці є незавершений крок завдання")

        container = None
        if stock.lpn_container_id is not None:
            container = await session.get(LpnContainer, stock.lpn_container_id)
            if (
                container is None
                or container.status != LpnStatus.STORED
                or container.warehouse_id != warehouse_id
                or container.shelf_id != stock.shelf_id
                or container.quantity != old
            ):
                raise AdjustmentConflict("Дані залишку та LPN не узгоджені; потрібна перевірка")

        if delta > 0:
            if shelf.status != ShelfStatus.ACTIVE or not stock_service._fits_dimensions(product, shelf):
                raise AdjustmentConflict("Полиця недоступна або не підходить за розмірами")
            unit_volume = volume_m3(product.width, product.length, product.height)
            unit_weight = Decimal(str(product.weight))
            if unit_volume <= 0 or unit_weight <= 0:
                raise AdjustmentConflict("Некоректні габарити або вага товару")
            used_volume, used_weight = (await stock_service._used_capacity(session, warehouse_id)).get(
                shelf.id, (Decimal(0), Decimal(0))
            )
            if (used_volume + delta * unit_volume > volume_m3(shelf.width, shelf.length, shelf.height)
                    or used_weight + delta * unit_weight > shelf.max_weight):
                raise AdjustmentConflict("Недостатньо місткості полиці для збільшення залишку")

        # Зберігаємо ідентифікатори до можливого видалення нульової позиції.
        product_id, shelf_id, lpn_id = stock.product_id, stock.shelf_id, stock.lpn_container_id
        if container is not None:
            container.quantity = new
        if new == 0:
            await session.delete(stock)
        else:
            stock.quantity = new

        movement = StockMovement(
            product_id=product_id,
            source_shelf_id=shelf_id if delta < 0 else None,
            destination_shelf_id=shelf_id if delta > 0 else None,
            warehouse_id=warehouse_id,
            lpn_container_id=lpn_id,
            quantity=delta,
            movement_type=StockMovementType.MANUAL,
            order_id=None,
            created_by_user_id=user_id,
        )
        session.add(movement)
        await session.flush()
        await audit_crud.create_audit_log(
            session,
            action=AuditEventType.STOCK_ADJUSTED,
            user_id=user_id,
            entity_type=AuditEntityType.STOCK_ITEM,
            entity_id=stock_item_id,
            details={
                "warehouse_id": warehouse_id,
                "product_id": product_id,
                "sku_code": product.sku_code,
                "shelf_id": shelf_id,
                "shelf_code": shelf.code,
                "rack_code": rack.code,
                "lpn_container_id": lpn_id,
                "lpn_qr": container.qr if container is not None else None,
                "movement_id": movement.id,
                "quantity_before": str(old),
                "quantity_after": str(new),
                "quantity_delta": str(delta),
                "reason": data.reason,
            },
            request=request,
            commit=False,
        )
        result = StockAdjustmentResponse(
            stock_item_id=stock_item_id, movement_id=movement.id,
            warehouse_id=warehouse_id, product_id=product_id, shelf_id=shelf_id,
            lpn_container_id=lpn_id, quantity_before=old, quantity_after=new,
            quantity_delta=delta,
        )
        await session.commit()
        return result
    except DBAPIError as exc:
        await session.rollback()
        if getattr(exc.orig, "sqlstate", None) in {"55P03", "40P01"}:
            raise AdjustmentConflict("Триває інша складська операція; повторіть корекцію пізніше") from exc
        raise
    except Exception:
        await session.rollback()
        raise
