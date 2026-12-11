"""Звіт оборотності товарів за ABC-аналізом.

Джерело даних - той самий, що й у пріоритезації кроків розміщення
(:mod:`app.tasks.priority`): проведені вихідні накладні складу за період.
Тому класи в звіті й порядок кроків у завданнях завжди узгоджені.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.orders.models import OutboundOrder, OutboundOrderItem
from app.products.models import Product
from app.reports.schemas import (
    AbcClassSummary,
    AbcTurnoverItem,
    AbcTurnoverReport,
)
from app.tasks.priority import (
    DEFAULT_ANALYSIS_PERIOD_DAYS,
    SHIPPED_ORDER_STATUSES,
    classify_by_volume,
)

_SHARE_QUANT = Decimal("0.0001")
ABC_CLASSES: tuple[str, ...] = ("A", "B", "C")


def _share(part: Decimal, total: Decimal) -> Decimal:
    """Частка з округленням до 4 знаків; нуль для порожнього обороту."""

    if total <= 0:
        return Decimal("0")
    return (part / total).quantize(_SHARE_QUANT, rounding=ROUND_HALF_UP)


async def turnover_by_product(
    session: AsyncSession,
    warehouse_id: int,
    *,
    period_days: int = DEFAULT_ANALYSIS_PERIOD_DAYS,
    now: datetime | None = None,
) -> dict[int, Decimal]:
    """Відвантажена кількість кожного товару складу за період."""

    moment: datetime = now or datetime.now(tz=timezone.utc)
    since: datetime = moment - timedelta(days=period_days)

    stmt = (
        select(
            OutboundOrderItem.product_id,
            func.coalesce(func.sum(OutboundOrderItem.quantity), 0),
        )
        .join(
            OutboundOrder,
            OutboundOrderItem.outbound_order_id == OutboundOrder.id,
        )
        .where(
            OutboundOrder.warehouse_id == warehouse_id,
            OutboundOrder.order_status.in_(SHIPPED_ORDER_STATUSES),
            OutboundOrder.created_at >= since,
        )
        .group_by(OutboundOrderItem.product_id)
    )
    rows = (await session.execute(stmt)).all()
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
    abc_class: str | None = None,
    limit: int | None = None,
    now: datetime | None = None,
) -> AbcTurnoverReport:
    """Будує звіт оборотності з ABC-класами та накопичувальними частками."""

    moment: datetime = now or datetime.now(tz=timezone.utc)
    shipped: dict[int, Decimal] = await turnover_by_product(
        session, warehouse_id, period_days=period_days, now=moment
    )
    total: Decimal = sum(shipped.values(), Decimal("0"))
    classified = classify_by_volume(shipped)

    products: dict[int, Product] = {}
    if shipped:
        rows = await session.scalars(
            select(Product).where(Product.id.in_(shipped.keys()))
        )
        products = {product.id: product for product in rows}

    ordered: list[tuple[int, Decimal]] = sorted(
        shipped.items(), key=lambda pair: (-pair[1], pair[0])
    )

    items: list[AbcTurnoverItem] = []
    cumulative: Decimal = Decimal("0")
    for product_id, quantity in ordered:
        product = products.get(product_id)
        if product is None:
            continue
        cumulative += quantity
        items.append(
            AbcTurnoverItem(
                product_id=product_id,
                sku_code=product.sku_code,
                product_name=product.name,
                unit_of_measure=product.unit_of_measure.value,
                abc_class=classified[product_id].abc_class,
                shipped_quantity=quantity,
                share=_share(quantity, total),
                cumulative_share=_share(cumulative, total),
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
    if limit is not None:
        filtered = filtered[:limit]

    return AbcTurnoverReport(
        warehouse_id=warehouse_id,
        period_days=period_days,
        period_start=moment - timedelta(days=period_days),
        generated_at=moment,
        total_shipped_quantity=total,
        products_count=len(items),
        classes=summaries,
        items=filtered,
    )
