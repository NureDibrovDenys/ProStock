from __future__ import annotations

from decimal import Decimal

from sqlalchemy import func, select, or_, and_
from sqlalchemy.ext.asyncio import AsyncSession

from app.warehouses.models import Rack, Zone, Warehouse, WarehouseObstacle
from app.warehouses.schemas import DashboardRackFillResponse, DashboardOperationResponse, DashboardResponse
from app.warehouses.services.fill_service import get_rack_fills, get_warehouse_capacity

from app.core.enums import TaskStatus, TaskType,AuditEntityType, AuditEventType
from app.tasks.models import WarehouseTask

from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from app.logs.models import AuditLog
from app.core.enums import UserStatus
from app.core.units import percent, volume_m3
from app.products.models import Product
from app.stock.models import StockMovement
from app.users.models import User

KYIV_TZ = ZoneInfo("Europe/Kyiv")


def _start_of_today() -> datetime:
    """Початок поточної доби за київським часом."""
    return datetime.now(KYIV_TZ).replace(hour=0, minute=0, second=0, microsecond=0)


async def get_fill_change_week(
    session: AsyncSession,
    warehouse_id: int,
) -> float:
    """Зміна заповненості складу за 7 днів, у відсоткових пунктах.

    Історія заповненості не зберігається, тому стан тижневої давнини
    відновлюємо з журналу руху: прихід записано зі знаком «+», витрата
    зі знаком «-». Об'єм тиждень тому = поточний об'єм - рух за тиждень.
    Місткість беремо поточну (стелажі за тиждень зазвичай не змінюються).
    """
    capacity = await get_warehouse_capacity(session, warehouse_id)
    total_volume = Decimal(capacity["total_volume_m3"])
    if total_volume <= 0:
        return 0.0
    used_now = Decimal(capacity["used_volume_m3"])

    week_ago = datetime.now(timezone.utc) - timedelta(days=7)
    rows = (
        await session.execute(
            select(
                StockMovement.quantity,
                Product.width,
                Product.length,
                Product.height,
            )
            .join(Product, Product.id == StockMovement.product_id)
            .where(
                StockMovement.warehouse_id == warehouse_id,
                StockMovement.created_at >= week_ago,
            )
        )
    ).all()
    moved_volume = sum(
        (
            Decimal(str(quantity)) * volume_m3(width, length, height)
            for quantity, width, length, height in rows
        ),
        Decimal("0"),
    )
    used_week_ago = max(Decimal("0"), used_now - moved_volume)

    change = percent(used_now, total_volume) - percent(used_week_ago, total_volume)
    return round(change, 1)


async def get_staff_counts(
    session: AsyncSession,
    warehouse_id: int,
) -> tuple[int, int]:
    """Повертає (усього активних співробітників складу, з них на зміні сьогодні).

    «На зміні» - співробітник складу, який сьогодні виконав у системі хоча б
    одну дію, що потрапила в журнал (вхід, крок завдання, проведення тощо).
    Окремого обліку змін у системі немає.
    """
    employee_filter = (
        User.warehouse_id == warehouse_id,
        User.status == UserStatus.ACTIVE,
    )
    employees_total = (
        await session.execute(select(func.count(User.id)).where(*employee_filter))
    ).scalar_one()

    on_shift = (
        await session.execute(
            select(func.count(func.distinct(AuditLog.user_id)))
            .join(User, User.id == AuditLog.user_id)
            .where(*employee_filter, AuditLog.created_at >= _start_of_today())
        )
    ).scalar_one()

    return employees_total, on_shift



async def get_dashboard_structure(
    session: AsyncSession,
    warehouse_id: int,
) -> tuple[list[Rack], int]:
    """Отримує стелажі та кількість зон конкретного складу."""

    # Отримуємо стелажі для подальшого розрахунку статистики
    racks = (
        await session.scalars(
            select(Rack)
            .where(Rack.warehouse_id == warehouse_id)
            .order_by(Rack.code)
        )
    ).all()

    # Підраховуємо кількість зон без завантаження всіх записів
    result = await session.execute(
        select(func.count(Zone.id))
        .where(Zone.warehouse_id == warehouse_id)
    )
    zones_count = result.scalar_one()

    return list(racks), zones_count


async def get_dashboard_fill(
    session: AsyncSession,
    warehouse_id: int,
    racks: list[Rack],
) -> tuple[float, list[DashboardRackFillResponse], dict[str, Decimal | float]]:
    """Отримує загальну заповненість складу, показники стелажів і місткість."""

    rack_fills = await get_rack_fills(session, warehouse_id)

    # Використовуємо готові показники стелажів без повторних розрахунків
    capacity = await get_warehouse_capacity(
        session,
        warehouse_id,
        rack_fills=rack_fills,
    )

    fill_percent = float(capacity["volume_fill_percent"])

    rack_fill: list[DashboardRackFillResponse] = []

    # Формуємо список показників стелажів для дашборду
    for rack in racks:
        fill = rack_fills.get(rack.id)

        rack_fill.append(
            DashboardRackFillResponse(
                rack_id=rack.id,
                rack_code=rack.code,
                fill_percent=fill.volume_fill_percent if fill is not None else 0.0,
                volume_fill_percent=fill.volume_fill_percent if fill is not None else 0.0,
                weight_fill_percent=fill.weight_fill_percent if fill is not None else 0.0,
                used_volume_m3=float(fill.used_volume_m3) if fill is not None else 0.0,
                total_volume_m3=float(fill.total_volume_m3) if fill is not None else 0.0,
                used_weight_kg=float(fill.used_weight_kg) if fill is not None else 0.0,
                total_max_weight_kg=float(fill.total_max_weight_kg) if fill is not None else 0.0,
                shelves_count=fill.shelves_count if fill is not None else 0,
                shelves_used=fill.shelves_used if fill is not None else 0,
                overloaded=fill.is_overloaded if fill is not None else False,
            )
        )

    return fill_percent, rack_fill, capacity



async def get_dashboard_area(
    session: AsyncSession,
    warehouse: Warehouse,
    racks: list[Rack],
) -> tuple[float, float]:
    """Розраховує загальну та вільну площу складу."""

    total_area = warehouse.total_area

    # Розраховуємо сумарну площу всіх стелажів
    racks_area = sum(
        (rack.width * rack.length for rack in racks),
        Decimal("0"),
    )

    # Отримуємо сумарну площу перешкод конкретного складу
    result = await session.execute(
        select(
            func.coalesce(
                func.sum(
                    WarehouseObstacle.width * WarehouseObstacle.length
                ),
                0,
            )
        )
        .where(WarehouseObstacle.warehouse_id == warehouse.id)
    )
    obstacles_area = result.scalar_one()

    # Вільна площа не може бути від'ємною
    free_area = max(
        Decimal("0"),
        total_area - racks_area - obstacles_area,
    )

    return float(total_area), float(free_area)


async def get_active_tasks_stats(
    session: AsyncSession,
    warehouse_id: int,
) -> tuple[int, int, int]:
    """Повертає (усього активних, у черзі, у роботі) для складу."""

    # Не враховуємо завершені та скасовані завдання
    result = await session.execute(
        select(
            WarehouseTask.task_status,
            func.count(WarehouseTask.id),
        )
        .where(
            WarehouseTask.warehouse_id == warehouse_id,
            WarehouseTask.task_status.notin_(
                (TaskStatus.COMPLETED, TaskStatus.CANCELED)
            ),
        )
        .group_by(WarehouseTask.task_status)
    )

    counts: dict[TaskStatus, int] = {
        task_status: count for task_status, count in result.all()
    }
    queued = counts.get(TaskStatus.NEW, 0) + counts.get(TaskStatus.ASSIGNED, 0)
    in_progress = counts.get(TaskStatus.IN_PROGRESS, 0)
    return queued + in_progress, queued, in_progress



async def get_operations_today(
    session: AsyncSession,
    warehouse_id: int,
) -> tuple[int, int, int, int]:
    """Повертає (усього, прийнято, відібрано, проведено накладних) за сьогодні."""

    # Визначаємо межі поточного дня за київським часом
    now = datetime.now(ZoneInfo("Europe/Kyiv"))

    start_of_day = now.replace(
        hour=0,
        minute=0,
        second=0,
        microsecond=0,
    )

    end_of_day = start_of_day + timedelta(days=1)

    # Підраховуємо виконані складські операції
    result = await session.execute(
        select(
            AuditLog.action,
            AuditLog.entity_type,
            AuditLog.details,
        )
        .where(
            AuditLog.details["warehouse_id"].as_integer() == warehouse_id,
            AuditLog.created_at >= start_of_day,
            AuditLog.created_at < end_of_day,
            or_(
                AuditLog.action == AuditEventType.TASK_STEP_COMPLETED,
                and_(
                    AuditLog.action == AuditEventType.ORDER_POSTED,
                    AuditLog.entity_type == AuditEntityType.OUTBOUND_ORDER,
                ),
            ),
        )
    )

    received = 0
    picked = 0
    orders = 0
    total = 0
    for action, entity_type, details in result.all():
        total += 1
        details = details or {}
        if action == AuditEventType.TASK_STEP_COMPLETED:
            task_type = details.get("task_type")
            if task_type == TaskType.PUTAWAY.value:
                received += 1
            elif task_type == TaskType.PICKING.value:
                picked += 1
        elif (
            action == AuditEventType.ORDER_POSTED
            and entity_type == AuditEntityType.OUTBOUND_ORDER
        ):
            orders += 1

    return total, received, picked, orders


async def get_recent_operations(
    session: AsyncSession,
    warehouse_id: int,
) -> list[DashboardOperationResponse]:
    """Повертає останні 10 складських операцій."""

    # Отримуємо останні складські операції конкретного складу
    result = await session.execute(
        select(
            AuditLog.id,
            AuditLog.created_at,
            AuditLog.action,
            AuditLog.details,
            User.first_name,
            User.last_name,
        )
        .join(User, User.id == AuditLog.user_id, isouter=True)
        .where(
            AuditLog.details["warehouse_id"].as_integer() == warehouse_id,
            or_(
                AuditLog.action == AuditEventType.TASK_STEP_COMPLETED,
                and_(
                    AuditLog.action == AuditEventType.ORDER_POSTED,
                    AuditLog.entity_type == AuditEntityType.OUTBOUND_ORDER,
                ),
            ),
        )
        .order_by(
            AuditLog.created_at.desc(),
            AuditLog.id.desc(),
        )
        .limit(10)
    )

    recent_operations: list[DashboardOperationResponse] = []

    # Формуємо зрозумілий опис кожної операції
    for log_id, created_at, action, details, first_name, last_name in result.all():
        details = details or {}
        sku_code: str | None = None
        invoice_number: str | None = None

        if action == AuditEventType.TASK_STEP_COMPLETED:
            task_type = details.get("task_type")

            if task_type == TaskType.PUTAWAY.value:
                description = "Розміщено товар"
                operation_type = TaskType.PUTAWAY.value
            elif task_type == TaskType.PICKING.value:
                description = "Відібрано товар"
                operation_type = TaskType.PICKING.value
            else:
                description = "Завершено крок складського завдання"
                operation_type = "task_step"

            sku_code = details.get("sku_code")

            if sku_code:
                description += f" (SKU: {sku_code})"

        else:
            description = "Проведено видаткову накладну"
            operation_type = "outbound_order"
            invoice_number = details.get("invoice_number")

            if invoice_number:
                description += f" №{invoice_number}"

        user_name = " ".join(
            part for part in (first_name, last_name) if part
        ).strip() or None

        recent_operations.append(
            DashboardOperationResponse(
                log_id=log_id,
                timestamp=created_at,
                action=description,
                operation_type=operation_type,
                sku_code=sku_code,
                invoice_number=invoice_number,
                user_name=user_name,
            )
        )

    return recent_operations


async def get_dashboard(
    session: AsyncSession,
    warehouse: Warehouse,
) -> DashboardResponse:
    """Формує загальну статистику дашборду складу."""

    # Отримуємо стелажі та кількість зон
    racks, zones_count = await get_dashboard_structure(
        session,
        warehouse.id,
    )

    # Розраховуємо заповненість складу та окремих стелажів
    fill_percent, rack_fill, capacity = await get_dashboard_fill(
        session,
        warehouse.id,
        racks,
    )

    # Отримуємо загальну та вільну площу складу
    total_area_m2, free_area_m2 = await get_dashboard_area(
        session,
        warehouse,
        racks,
    )

    # Підраховуємо активні складські завдання та їх розбивку за статусом
    active_tasks, tasks_queued, tasks_in_progress = await get_active_tasks_stats(
        session,
        warehouse.id,
    )
    
    # Підраховуємо складські операції за поточний день та їх розбивку
    operations_today, operations_received, operations_picked, operations_orders = (
        await get_operations_today(
            session,
            warehouse.id,
        )
    )
    
    # Отримуємо останні складські операції
    recent_operations = await get_recent_operations(
        session,
        warehouse.id,
    )

    # Зміна заповненості за тиждень та персонал складу (картки фронтенду)
    fill_change_week = await get_fill_change_week(session, warehouse.id)
    employees_total, on_shift = await get_staff_counts(session, warehouse.id)

    return DashboardResponse(
        racks_count=len(racks),
        zones_count=zones_count,
        fill_percent=fill_percent,
        used_volume_m3=float(capacity["used_volume_m3"]),
        total_volume_m3=float(capacity["total_volume_m3"]),
        operations_today=operations_today,
        operations_received=operations_received,
        operations_picked=operations_picked,
        operations_orders=operations_orders,
        active_tasks=active_tasks,
        tasks_queued=tasks_queued,
        tasks_in_progress=tasks_in_progress,
        fill_change_week=fill_change_week,
        employees_total=employees_total,
        on_shift=on_shift,
        free_area_m2=free_area_m2,
        total_area_m2=total_area_m2,
        updated_at=datetime.now(timezone.utc),
        rack_fill=rack_fill,
        recent_operations=recent_operations,
    )
