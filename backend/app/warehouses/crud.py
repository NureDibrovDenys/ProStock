"""
CRUD-операції для складів, стелажів і полиць.
"""
from __future__ import annotations

from decimal import Decimal
from wsgiref import validate

from fastapi import Request
from app.logs import crud as audit_crud

from sqlalchemy import exists, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from app.core.enums import ShelfStatus, InactiveReason, AuditEntityType, AuditEventType
from app.warehouses.models import Rack, Shelf, Warehouse, shelf_code_order
from app.warehouses.schemas import ShelfCreate, ShelfUpdate, WarehouseCreate, WarehouseUpdate
from app.warehouses.services.rack_shelves_service import _free_qr

async def get_warehouse(session: AsyncSession, warehouse_id: int) -> Warehouse | None:
    """Повертає склад за id або None."""
    return await session.scalar(
        select(Warehouse).where(Warehouse.id == warehouse_id)
    )


async def list_warehouses(session: AsyncSession) -> list[Warehouse]:
    """Повертає всі склади, відсортовані за id."""
    result = await session.scalars(select(Warehouse).order_by(Warehouse.id))
    return list(result.all())


def _warehouse_audit_state(warehouse: Warehouse) -> dict:
    return {
        "name": warehouse.name,
        "address": warehouse.address,
        "total_area": format(warehouse.total_area, ".2f"),
    }

async def create_warehouse(
    session: AsyncSession,
    data: WarehouseCreate,
    *,
    user_id: int,
    request: Request | None = None,
) -> Warehouse:
    """Створює новий склад і повертає його."""

    warehouse = Warehouse(
        name=data.name,
        address=data.address,
        total_area=data.total_area,
    )

    session.add(warehouse)
    await session.flush()

    await audit_crud.create_audit_log(
        session,
        action=AuditEventType.WAREHOUSE_CREATED,
        user_id=user_id,
        entity_type=AuditEntityType.WAREHOUSE,
        entity_id=warehouse.id,
        details=_warehouse_audit_state(warehouse),
        request=request,
        commit=False,
    )

    await session.commit()
    await session.refresh(warehouse)

    return warehouse

async def update_warehouse(
    session: AsyncSession,
    warehouse: Warehouse,
    data: WarehouseUpdate,
    *,
    user_id: int,
    request: Request | None = None,
) -> Warehouse:
    """Частково оновлює склад."""

    before_state = _warehouse_audit_state(warehouse)

    update_data = data.model_dump(exclude_unset=True)

    for field, value in update_data.items():
        setattr(warehouse, field, value)

    after_state = _warehouse_audit_state(warehouse)

    diff = audit_crud.build_diff(
        before_state,
        after_state,
    )

    if diff:
        await audit_crud.create_audit_log(
            session,
            action=AuditEventType.WAREHOUSE_UPDATED,
            user_id=user_id,
            entity_type=AuditEntityType.WAREHOUSE,
            entity_id=warehouse.id,
            details={
                "name": warehouse.name,
                "changes": diff,
            },
            request=request,
            commit=False,
        )

    await session.commit()
    await session.refresh(warehouse)

    return warehouse

async def delete_warehouse(
    session: AsyncSession,
    warehouse: Warehouse,
    *,
    user_id: int,
    request: Request | None = None,
) -> None:
    """Видаляє склад разом із усіма пов'язаними сутностями."""

    warehouse_id = warehouse.id
    before_state = _warehouse_audit_state(warehouse)

    await session.delete(warehouse)

    await audit_crud.create_audit_log(
        session,
        action=AuditEventType.WAREHOUSE_DELETED,
        user_id=user_id,
        entity_type=AuditEntityType.WAREHOUSE,
        entity_id=warehouse_id,
        details=before_state,
        request=request,
        commit=False,
    )

    await session.commit()


# ── Rack ──────────────────────────────────────────────────────────────────────

async def get_racks_by_warehouse(
    session: AsyncSession,
    warehouse_id: int,
) -> list[Rack]:
    """Повертає всі стелажі складу з їхніми полицями, відсортовані за кодом."""
    result = await session.scalars(
        select(Rack)
        .where(Rack.warehouse_id == warehouse_id)
        .options(selectinload(Rack.shelves))
        .order_by(Rack.code)
    )
    return list(result.all())


async def get_rack_by_code(
    session: AsyncSession,
    warehouse_id: int,
    rack_code: str,
) -> Rack | None:
    """Повертає стелаж за кодом і id складу (разом із полицями) або None."""
    return await session.scalar(
        select(Rack)
        .where(Rack.warehouse_id == warehouse_id, Rack.code == rack_code)
        .options(selectinload(Rack.shelves))
    )


# ── Shelf ─────────────────────────────────────────────────────────────────────
#повертає всі полиці конкретного стелажа
async def get_shelves_by_rack(
    session: AsyncSession,
    rack_id:int,
    
)-> list[Shelf]:
    result = await session.scalars(select(Shelf).where(Shelf.rack_id == rack_id))
    return sorted(result.all(), key=shelf_code_order)


async def get_shelf(session: AsyncSession, shelf_id: int) -> Shelf | None:
    """Повертає полицю за id або None."""
    return await session.scalar(select(Shelf).where(Shelf.id == shelf_id))


async def get_shelf_by_code(
    session: AsyncSession,
    rack_id: int,
    shelf_code: str,
) -> Shelf | None:
    """Повертає полицю за кодом у межах стелажа або None."""
    return await session.scalar(
        select(Shelf).where(Shelf.rack_id == rack_id, Shelf.code == shelf_code)
    )


async def _sync_shelves_count(session: AsyncSession, rack_id: int) -> None:
    """
    Записує в стелаж фактичну кількість його полиць.
    Інакше наступне збереження мапи «повернуло» б shelves_count і додало чи прибрало полиці.
    """
    await session.execute(
        update(Rack)
        .where(Rack.id == rack_id)
        .values(
            shelves_count=select(func.count(Shelf.id))
            .where(Shelf.rack_id == rack_id)
            .scalar_subquery()
        )
        .execution_options(synchronize_session=False)
    )


def validate_shelf_status(
    shelf_status: ShelfStatus,
    inactive_reason: InactiveReason | None
)-> None:
    """Перевірка узгодженості статусу полиці та причини недоступності"""
    if shelf_status == ShelfStatus.OCCUPIED:
        raise ValueError("Статус 'occupied' не можна встановлювати вручну. Зайнятість полиці визначається складськими операціями.")
    
    if shelf_status == ShelfStatus.INACTIVE:
        if inactive_reason is None:
            raise ValueError ("Для неактивної полиці необхідно вказати причину недоступності.")
        
    elif inactive_reason is not None:
        raise ValueError ("Причину недоступності можна вказувати лише для неактивної полиці.")


def _shelf_audit_state(shelf: Shelf) -> dict:
    return {
        "shelf_code": shelf.code,
        "qr": shelf.qr,
        "width": format(shelf.width, ".2f"),
        "length": format(shelf.length, ".2f"),
        "height": format(shelf.height, ".2f"),
        "max_weight": format(shelf.max_weight, ".3f"),
        "status": shelf.status.value,
        "inactive_reason": (
            shelf.inactive_reason.value
            if shelf.inactive_reason is not None
            else None
        ),
    }



async def create_shelf(
    session: AsyncSession,
    rack: Rack,
    data: ShelfCreate,
    *,
    user_id: int,
    request: Request | None = None,
) -> Shelf:
    """
    Створює нову полицю для стелажа.

    QR формується як «{rack.code}-{data.code}».
    Перевіряє унікальність code в рамках БД; при конфлікті — raises ValueError.
    """
    validate_shelf_status(data.status, data.inactive_reason)
    existing = await get_shelf_by_code(session, rack.id, data.code)
    if existing is not None:
        raise ValueError(f"Полиця з кодом '{data.code}' вже існує в стелажі '{rack.code}'")

    taken = set((await session.scalars(select(Shelf.qr))).all())
    qr = _free_qr(taken, rack.warehouse_id, rack.code, data.code)
    shelf = Shelf(
        rack_id=rack.id,
        code=data.code,
        qr=qr,
        width=data.width,
        length=data.length,
        height=data.height,
        max_weight=data.max_weight,
        status=data.status,
        inactive_reason=data.inactive_reason,
    )
    session.add(shelf)

    try:
        await session.flush()
        await _sync_shelves_count(session, rack.id)

        await audit_crud.create_audit_log(
            session,
            action=AuditEventType.TOPOLOGY_UPDATED,
            user_id=user_id,
            entity_type=AuditEntityType.SHELF,
            entity_id=shelf.id,
            details={
                "operation": "shelf_created",
                "warehouse_id": rack.warehouse_id,
                "rack_id": rack.id,
                "rack_code": rack.code,
                **_shelf_audit_state(shelf),
            },
            request=request,
            commit=False,
        )

        await session.commit()

    except IntegrityError:
        await session.rollback()
        raise ValueError(
            f"Полиця з кодом '{data.code}' або QR '{qr}' вже існує"
        )

    await session.refresh(shelf)
    return shelf


async def update_shelf(
    session: AsyncSession,
    shelf: Shelf,
    data: ShelfUpdate,
    *,
    rack: Rack,
    user_id: int,
    request: Request | None = None,
) -> Shelf:
    """Частково оновлює полицю."""

    before_state = _shelf_audit_state(shelf)

    update_data = data.model_dump(exclude_unset=True)

    new_status = update_data.get("status", shelf.status)
    new_reason = update_data.get(
        "inactive_reason", shelf.inactive_reason
    )

    validate_shelf_status(new_status, new_reason)

    for field, value in update_data.items():
        setattr(shelf, field, value)

    after_state = _shelf_audit_state(shelf)

    diff = audit_crud.build_diff(
        before_state,
        after_state,
    )

    if diff:
        await audit_crud.create_audit_log(
            session,
            action=AuditEventType.TOPOLOGY_UPDATED,
            user_id=user_id,
            entity_type=AuditEntityType.SHELF,
            entity_id=shelf.id,
            details={
                "operation": "shelf_updated",
                "warehouse_id": rack.warehouse_id,
                "rack_id": rack.id,
                "rack_code": rack.code,
                "shelf_code": shelf.code,
                "changes": diff,
            },
            request=request,
            commit=False,
        )

    await session.commit()
    await session.refresh(shelf)

    return shelf


async def shelves_have_stock(session: AsyncSession, shelf_ids: list[int]) -> bool:
    """Чи лежить товар хоча б на одній із полиць (залишки видаляються з полицею каскадом)."""
    if not shelf_ids:
        return False
    from app.stock.models import StockItem

    return bool(
        await session.scalar(select(exists().where(StockItem.shelf_id.in_(shelf_ids))))
    )


async def delete_shelf(
    session: AsyncSession,
    shelf: Shelf,
    *,
    rack: Rack,
    user_id: int,
    request: Request | None = None,
) -> None:
    """Видаляє полицю."""

    if shelf.is_occupied or await shelves_have_stock(
        session, [shelf.id]
    ):
        raise ValueError(
            "Неможливо видалити полицю з товаром - "
            "спершу відвантажте або перемістіть його"
        )

    shelf_id = shelf.id
    rack_id = shelf.rack_id
    before_state = _shelf_audit_state(shelf)

    await session.delete(shelf)
    await session.flush()
    await _sync_shelves_count(session, rack_id)

    await audit_crud.create_audit_log(
        session,
        action=AuditEventType.TOPOLOGY_UPDATED,
        user_id=user_id,
        entity_type=AuditEntityType.SHELF,
        entity_id=shelf_id,
        details={
            "operation": "shelf_deleted",
            "warehouse_id": rack.warehouse_id,
            "rack_id": rack_id,
            "rack_code": rack.code,
            **before_state,
        },
        request=request,
        commit=False,
    )

    await session.commit()