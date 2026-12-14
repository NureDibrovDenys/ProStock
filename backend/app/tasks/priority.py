"""Пріоритезація кроків розміщення (put-away).

Два рівні, які використовує створення завдання:

1. **ABC-класифікація товарів** за фактичними відвантаженнями (журнал руху) за останні
   ``DEFAULT_ANALYSIS_PERIOD_DAYS`` днів: клас A — товари, що дають перші
   80 % обороту, B — наступні 15 %, C — решта (і товари без історії).
2. **Порядок кроків**: спочатку клас A, потім B, потім C; всередині класу —
   від найближчої до точки входу полиці, далі за спаданням кількості.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import OrderStatus, PointType, StockMovementType
from app.stock.models import StockMovement
from app.warehouses.models import Rack, Shelf, WarehouseEntryPoint

#: Скільки днів історії відвантажень враховуємо для ABC.
DEFAULT_ANALYSIS_PERIOD_DAYS: int = 30

#: Кумулятивна частка обороту, яка відсікає клас A та клас B.
ABC_A_CUMULATIVE_SHARE: Decimal = Decimal("0.80")
ABC_B_CUMULATIVE_SHARE: Decimal = Decimal("0.95")

#: Застаріло: оборот тепер рахується за рухами товару, а не за статусами
#: накладних. Лишається для сумісності імпортів.
SHIPPED_ORDER_STATUSES: tuple[OrderStatus, ...] = (
    OrderStatus.IN_PROGRESS,
    OrderStatus.READY,
    OrderStatus.COMPLETED,
)

#: Точки входу, від яких рахуємо відстань до полиці (перша знайдена).
ENTRY_POINT_TYPES: tuple[PointType, ...] = (
    PointType.GENERAL_ENTRY,
    PointType.INBOUND,
    PointType.OUTBOUND,
)

_CLASS_RANK: dict[str, int] = {"A": 0, "B": 1, "C": 2}


@dataclass(frozen=True)
class ProductPriority:
    """Результат ABC-класифікації одного товару."""

    product_id: int
    abc_class: str
    shipped_quantity: Decimal


@dataclass(frozen=True)
class StepCandidate:
    """Крок розміщення, який треба впорядкувати."""

    inbound_order_item_id: int
    product_id: int
    target_shelf_id: int | None
    planned_quantity: Decimal
    lpn_container_id: int | None = None


def _share(part: Decimal, whole: Decimal) -> Decimal:
    if whole <= 0:
        return Decimal("0")
    return part / whole


def classify_by_volume(
    shipped: dict[int, Decimal],
    *,
    a_share: Decimal = ABC_A_CUMULATIVE_SHARE,
    b_share: Decimal = ABC_B_CUMULATIVE_SHARE,
) -> dict[int, ProductPriority]:
    """Класифікує товари за часткою у сумарному відвантаженні.

    Чиста функція без БД - її ж використовують юніт-тести.
    """

    total: Decimal = sum(shipped.values(), Decimal("0"))
    ordered: list[tuple[int, Decimal]] = sorted(
        shipped.items(),
        key=lambda item: (-item[1], item[0]),
    )

    result: dict[int, ProductPriority] = {}
    cumulative: Decimal = Decimal("0")
    for product_id, quantity in ordered:
        # Клас визначає частка обороту, яку товар займав ДО нього:
        # перші 80 % - A, наступні 15 % - B, решта - C.
        share_before: Decimal = _share(cumulative, total)
        if share_before < a_share:
            abc_class = "A"
        elif share_before < b_share:
            abc_class = "B"
        else:
            abc_class = "C"
        cumulative += quantity
        result[product_id] = ProductPriority(
            product_id=product_id,
            abc_class=abc_class,
            shipped_quantity=quantity,
        )
    return result


async def shipped_by_product(
    session: AsyncSession,
    warehouse_id: int,
    *,
    since: datetime,
    until: datetime | None = None,
    product_ids: list[int] | None = None,
) -> dict[int, Decimal]:
    """Фактично відвантажена кількість кожного товару складу за період.

    Рахується за журналом руху (рухи типу «відвантаження»), а не за рядками
    вихідних накладних: при відборі з нестачею поїхало менше, ніж замовили,
    і саме це має потрапити в оборот. Межі періоду - за часом руху
    ``[since, until)``. Нестача списується окремим рухом «корекція» і в
    оборот не входить.
    """

    conditions = [
        StockMovement.warehouse_id == warehouse_id,
        StockMovement.movement_type == StockMovementType.OUTBOUND_ORDER,
        StockMovement.created_at >= since,
    ]
    if until is not None:
        conditions.append(StockMovement.created_at < until)
    if product_ids is not None:
        conditions.append(StockMovement.product_id.in_(product_ids))

    stmt = (
        select(
            StockMovement.product_id,
            # Відвантаження пишеться від'ємною кількістю.
            func.coalesce(func.sum(-StockMovement.quantity), 0),
        )
        .where(*conditions)
        .group_by(StockMovement.product_id)
    )
    rows = (await session.execute(stmt)).all()
    return {
        int(product_id): Decimal(str(quantity))
        for product_id, quantity in rows
        if Decimal(str(quantity)) > 0
    }


async def shipped_quantities(
    session: AsyncSession,
    warehouse_id: int,
    product_ids: list[int],
    *,
    period_days: int = DEFAULT_ANALYSIS_PERIOD_DAYS,
    now: datetime | None = None,
) -> dict[int, Decimal]:
    """Фактично відвантажена кількість зазначених товарів за останні дні."""

    if not product_ids:
        return {}

    moment: datetime = now or datetime.now(tz=timezone.utc)
    return await shipped_by_product(
        session,
        warehouse_id,
        since=moment - timedelta(days=period_days),
        product_ids=product_ids,
    )


async def classify_products(
    session: AsyncSession,
    warehouse_id: int,
    product_ids: list[int],
    *,
    period_days: int = DEFAULT_ANALYSIS_PERIOD_DAYS,
    now: datetime | None = None,
) -> dict[int, ProductPriority]:
    """ABC-класифікація товарів складу; товари без історії - клас C."""

    shipped: dict[int, Decimal] = await shipped_quantities(
        session,
        warehouse_id,
        product_ids,
        period_days=period_days,
        now=now,
    )
    classified: dict[int, ProductPriority] = classify_by_volume(shipped)

    for product_id in product_ids:
        if product_id not in classified:
            classified[product_id] = ProductPriority(
                product_id=product_id,
                abc_class="C",
                shipped_quantity=Decimal("0"),
            )
    return classified


async def entry_point_coordinates(
    session: AsyncSession,
    warehouse_id: int,
) -> tuple[Decimal, Decimal] | None:
    """Координати точки входу складу (або None, якщо мапа без точок)."""

    stmt = select(WarehouseEntryPoint).where(
        WarehouseEntryPoint.warehouse_id == warehouse_id
    )
    points = list((await session.scalars(stmt)).all())
    if not points:
        return None

    by_type: dict[PointType, WarehouseEntryPoint] = {
        point.point_type: point for point in points
    }
    for point_type in ENTRY_POINT_TYPES:
        point = by_type.get(point_type)
        if point is not None:
            return point.x, point.y
    return points[0].x, points[0].y


async def shelf_distances(
    session: AsyncSession,
    warehouse_id: int,
    shelf_ids: list[int],
) -> dict[int, float]:
    """Відстань від точки входу до стелажа кожної полиці."""

    entry = await entry_point_coordinates(session, warehouse_id)
    if entry is None or not shelf_ids:
        return {}

    stmt = (
        select(Shelf.id, Rack.x, Rack.y)
        .join(Rack, Shelf.rack_id == Rack.id)
        .where(Shelf.id.in_(shelf_ids))
    )
    rows = (await session.execute(stmt)).all()

    entry_x, entry_y = entry
    distances: dict[int, float] = {}
    for shelf_id, rack_x, rack_y in rows:
        distances[int(shelf_id)] = math.hypot(
            float(rack_x) - float(entry_x),
            float(rack_y) - float(entry_y),
        )
    return distances


async def order_steps(
    session: AsyncSession,
    warehouse_id: int,
    steps: list[StepCandidate],
    *,
    period_days: int = DEFAULT_ANALYSIS_PERIOD_DAYS,
) -> list[StepCandidate]:
    """Повертає кроки в порядку виконання: A -> B -> C, далі найближча полиця."""

    if not steps:
        return []

    product_ids: list[int] = sorted({step.product_id for step in steps})
    priorities: dict[int, ProductPriority] = await classify_products(
        session,
        warehouse_id,
        product_ids,
        period_days=period_days,
    )

    shelf_ids: list[int] = [
        step.target_shelf_id
        for step in steps
        if step.target_shelf_id is not None
    ]
    distances: dict[int, float] = await shelf_distances(
        session, warehouse_id, shelf_ids
    )

    def sort_key(step: StepCandidate) -> tuple[int, float, float, int, int]:
        priority: ProductPriority = priorities[step.product_id]
        distance: float = (
            distances.get(step.target_shelf_id, float("inf"))
            if step.target_shelf_id is not None
            else float("inf")
        )
        return (
            _CLASS_RANK[priority.abc_class],
            distance,
            -float(step.planned_quantity),
            step.product_id,
            step.lpn_container_id or 0,
        )

    return sorted(steps, key=sort_key)
