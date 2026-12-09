from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.warehouses.models import Rack, Zone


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