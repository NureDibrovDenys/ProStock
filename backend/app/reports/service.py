"""Звіт оборотності товарів за ABC-аналізом.

Джерело даних - той самий, що й у пріоритезації кроків розміщення
(:mod:`app.tasks.priority`): проведені вихідні накладні складу за період.
Тому класи в звіті й порядок кроків у завданнях завжди узгоджені.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.orders.models import OutboundOrder, OutboundOrderItem
from app.products.models import Product
from app.reports.schemas import (
    AbcClassSummary,
    AbcTurnoverItem,
    AbcTurnoverReport,
)
from app.stock.models import StockItem
from app.tasks.priority import (
    DEFAULT_ANALYSIS_PERIOD_DAYS,
    SHIPPED_ORDER_STATUSES,
    classify_by_volume,
)

_SHARE_QUANT = Decimal("0.0001")
ABC_CLASSES: tuple[str, ...] = ("A", "B", "C")

#: Межі календарних діб звіту трактуємо за київським часом (як і «операції
#: за день» на дашборді), а не за UTC, інакше накладні, створені між 00:00
#: та 02:00 (влітку - до 03:00) за Києвом, потрапляли б у попередній день.
KYIV_TZ = ZoneInfo("Europe/Kyiv")


def _share(part: Decimal, total: Decimal) -> Decimal:
    """Частка з округленням до 4 знаків; нуль для порожнього обороту."""

    if total <= 0:
        return Decimal("0")
    return (part / total).quantize(_SHARE_QUANT, rounding=ROUND_HALF_UP)


def resolve_period_bounds(
    *,
    period_days: int = DEFAULT_ANALYSIS_PERIOD_DAYS,
    date_from: date | None = None,
    date_to: date | None = None,
    now: datetime | None = None,
) -> tuple[datetime, datetime, datetime | None, int]:
    """Повертає (period_start, period_end, upper_exclusive, effective_period_days).

    Для власного періоду межі діб беруться за київським часом (Europe/Kyiv)
    і повертаються в UTC, щоб коректно порівнювати з `created_at` у БД.
    """

    moment: datetime = now or datetime.now(tz=timezone.utc)
    if date_from is not None and date_to is not None:
        period_start = datetime.combine(
            date_from, time.min, tzinfo=KYIV_TZ
        ).astimezone(timezone.utc)
        upper_exclusive = datetime.combine(
            date_to + timedelta(days=1), time.min, tzinfo=KYIV_TZ
        ).astimezone(timezone.utc)
        period_end = upper_exclusive - timedelta(microseconds=1)
        effective_days = (date_to - date_from).days + 1
        return period_start, period_end, upper_exclusive, effective_days

    period_start = moment - timedelta(days=period_days)
    return period_start, moment, None, period_days


async def turnover_by_product(
    session: AsyncSession,
    warehouse_id: int,
    *,
    period_days: int = DEFAULT_ANALYSIS_PERIOD_DAYS,
    date_from: date | None = None,
    date_to: date | None = None,
    now: datetime | None = None,
) -> dict[int, Decimal]:
    """Відвантажена кількість кожного товару складу за період."""

    since, _period_end, upper_exclusive, _effective_days = resolve_period_bounds(
        period_days=period_days,
        date_from=date_from,
        date_to=date_to,
        now=now,
    )

    conditions = [
        OutboundOrder.warehouse_id == warehouse_id,
        OutboundOrder.order_status.in_(SHIPPED_ORDER_STATUSES),
        OutboundOrder.created_at >= since,
    ]
    if upper_exclusive is not None:
        conditions.append(OutboundOrder.created_at < upper_exclusive)

    stmt = (
        select(
            OutboundOrderItem.product_id,
            func.coalesce(func.sum(OutboundOrderItem.quantity), 0),
        )
        .join(
            OutboundOrder,
            OutboundOrderItem.outbound_order_id == OutboundOrder.id,
        )
        .where(*conditions)
        .group_by(OutboundOrderItem.product_id)
    )
    rows = (await session.execute(stmt)).all()
    return {
        int(product_id): Decimal(str(quantity))
        for product_id, quantity in rows
        if Decimal(str(quantity)) > 0
    }


async def stock_by_product(
    session: AsyncSession,
    warehouse_id: int,
) -> dict[int, Decimal]:
    """Поточний залишок кожного товару на складі (сума по всіх полицях)."""

    rows = (
        await session.execute(
            select(
                StockItem.product_id,
                func.coalesce(func.sum(StockItem.quantity), 0),
            )
            .where(StockItem.warehouse_id == warehouse_id)
            .group_by(StockItem.product_id)
        )
    ).all()
    return {
        int(product_id): Decimal(str(quantity))
        for product_id, quantity in rows
        if Decimal(str(quantity)) > 0
    }


async def build_turnover_report(
    session: AsyncSession,
    warehouse_id: int,
    *,
    period_days: int = DEFAULT_ANALYSIS_PERIOD_DAYS,
    date_from: date | None = None,
    date_to: date | None = None,
    abc_class: str | None = None,
    offset: int = 0,
    limit: int | None = None,
    include_unshipped: bool = False,
    now: datetime | None = None,
) -> AbcTurnoverReport:
    """Будує звіт оборотності з ABC-класами та накопичувальними частками.

    Якщо ``include_unshipped`` увімкнено, у клас C додаються товари, що мають
    залишок на складі, але не відвантажувалися за період («вкл. без
    відвантаження»).
    """

    moment: datetime = now or datetime.now(tz=timezone.utc)
    period_start, period_end, _upper_exclusive, effective_days = resolve_period_bounds(
        period_days=period_days,
        date_from=date_from,
        date_to=date_to,
        now=moment,
    )
    shipped: dict[int, Decimal] = await turnover_by_product(
        session,
        warehouse_id,
        period_days=period_days,
        date_from=date_from,
        date_to=date_to,
        now=moment,
    )
    total: Decimal = sum(shipped.values(), Decimal("0"))
    classified = classify_by_volume(shipped)
    stock: dict[int, Decimal] = await stock_by_product(session, warehouse_id)

    product_ids: set[int] = set(shipped)
    if include_unshipped:
        product_ids.update(
            product_id
            for product_id, quantity in stock.items()
            if quantity > 0 and product_id not in shipped
        )

    products: dict[int, Product] = {}
    if product_ids:
        rows = await session.scalars(
            select(Product).where(Product.id.in_(product_ids))
        )
        products = {product.id: product for product in rows}

    ordered: list[tuple[int, Decimal]] = sorted(
        shipped.items(), key=lambda pair: (-pair[1], pair[0])
    )
    if include_unshipped:
        ordered.extend(
            (product_id, Decimal("0"))
            for product_id in sorted(products)
            if product_id not in shipped
        )

    items: list[AbcTurnoverItem] = []
    cumulative: Decimal = Decimal("0")
    for product_id, quantity in ordered:
        product = products.get(product_id)
        if product is None:
            continue
        cumulative += quantity
        stock_quantity: Decimal = stock.get(product_id, Decimal("0"))
        days_of_supply: int | None = None
        if quantity > 0:
            days_of_supply = int(
                ((stock_quantity * effective_days) / quantity).to_integral_value(
                    rounding=ROUND_HALF_UP
                )
            )
        items.append(
            AbcTurnoverItem(
                product_id=product_id,
                sku_code=product.sku_code,
                product_name=product.name,
                unit_of_measure=product.unit_of_measure.value,
                abc_class=(
                    classified[product_id].abc_class
                    if product_id in classified
                    else "C"
                ),
                shipped_quantity=quantity,
                share=_share(quantity, total),
                cumulative_share=_share(cumulative, total),
                stock_quantity=stock_quantity,
                days_of_supply=days_of_supply,
            )
        )

    summaries: list[AbcClassSummary] = []
    for cls in ABC_CLASSES:
        class_items = [item for item in items if item.abc_class == cls]
        class_quantity: Decimal = sum(
            (item.shipped_quantity for item in class_items), Decimal("0")
        )
        summaries.append(
            AbcClassSummary(
                abc_class=cls,  # type: ignore[arg-type]
                products_count=len(class_items),
                shipped_quantity=class_quantity,
                share=_share(class_quantity, total),
            )
        )

    filtered: list[AbcTurnoverItem] = items
    if abc_class is not None:
        filtered = [item for item in filtered if item.abc_class == abc_class]
    total_items: int = len(filtered)
    if offset > 0:
        filtered = filtered[offset:]
    if limit is not None:
        filtered = filtered[:limit]

    return AbcTurnoverReport(
        warehouse_id=warehouse_id,
        period_days=effective_days,
        period_start=period_start,
        period_end=period_end,
        generated_at=moment,
        total_shipped_quantity=total,
        products_count=len(items),
        total_items=total_items,
        classes=summaries,
        items=filtered,
    )
