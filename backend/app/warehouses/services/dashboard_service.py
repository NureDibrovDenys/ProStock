from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.warehouses.models import Rack, Zone
from app.warehouses.schemas import DashboardRackFillResponse
from app.warehouses.services.fill_service import get_rack_fills, get_warehouse_capacity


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