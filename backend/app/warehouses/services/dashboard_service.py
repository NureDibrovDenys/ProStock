from __future__ import annotations

from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.warehouses.models import Rack, Zone, Warehouse, WarehouseObstacle
from app.warehouses.schemas import DashboardRackFillResponse, DashboardResponse
from app.warehouses.services.fill_service import get_rack_fills, get_warehouse_capacity

from app.core.enums import TaskStatus
from app.tasks.models import WarehouseTask

from datetime import datetime, timezone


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
) -> tuple[float, list[DashboardRackFillResponse]]:
    """Отримує загальну заповненість складу та показники стелажів."""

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
            )
        )

    return fill_percent, rack_fill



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


async def get_active_tasks_count(
    session: AsyncSession,
    warehouse_id: int,
) -> int:
    """Повертає кількість активних завдань конкретного складу."""

    # Не враховуємо завершені та скасовані завдання
    result = await session.execute(
        select(func.count(WarehouseTask.id))
        .where(
            WarehouseTask.warehouse_id == warehouse_id,
            WarehouseTask.task_status.notin_(
                (TaskStatus.COMPLETED, TaskStatus.CANCELED)
            ),
        )
    )

    return result.scalar_one()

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
    fill_percent, rack_fill = await get_dashboard_fill(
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

    # Підраховуємо активні складські завдання
    active_tasks = await get_active_tasks_count(
        session,
        warehouse.id,
    )

    return DashboardResponse(
        racks_count=len(racks),
        zones_count=zones_count,
        fill_percent=fill_percent,
        operations_today=None,
        active_tasks=active_tasks,
        free_area_m2=free_area_m2,
        total_area_m2=total_area_m2,
        updated_at=datetime.now(timezone.utc),
        rack_fill=rack_fill,
        recent_operations=None,
    )
