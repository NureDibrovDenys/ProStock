"""Залишки по товарах для сторінки «Залишки товарів».

Рядок списку - товар, а не окремий StockItem: менеджер дивиться, скільки товару є всього,
скільки під резервом і скільки можна відвантажити. Мінімальний залишок заданий у товару,
тому порівнюється із сумою по складу. Деталізацію по полицях і LPN дає `get_placements`.

До списку потрапляють товари, які зараз лежать на складі, а також ті, що вже були на ньому
(є рух товару), але закінчились - саме їх менеджеру найважливіше бачити («Немає»).
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import Select, and_, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import UnitOfMeasure
from app.orders.models import InboundOrder, InboundOrderItem, OutboundOrder, OutboundOrderItem
from app.products.models import Category, Product, Supplier
from app.stock.models import LpnContainer, StockItem, StockMovement, StockReservation
from app.stock.schemas import StockAvailability
from app.warehouses.models import Rack, Shelf

ZERO = Decimal("0")


@dataclass(frozen=True)
class StockFilters:
    search: str | None = None
    category_id: int | None = None
    inbound_order_id: int | None = None
    availability: StockAvailability | None = None
    product_id: int | None = None


@dataclass
class ProductStock:
    product_id: int
    sku_code: str
    product_name: str
    category_id: int | None
    category_name: str | None
    unit_of_measure: str
    min_stock_level: Decimal | None
    on_hand: Decimal
    reserved: Decimal
    updated_at: datetime | None
    batches: list[tuple[int, str]]
    shelves: list[str]

    @property
    def available(self) -> Decimal:
        return self.on_hand - self.reserved

    @property
    def below_min(self) -> bool:
        return self.min_stock_level is not None and self.available < self.min_stock_level


@dataclass(frozen=True)
class WarehouseSummary:
    positions: int
    batches: int
    on_hand: Decimal
    reserved: Decimal
    below_min: int

    @property
    def available(self) -> Decimal:
        return self.on_hand - self.reserved


def decimal_str(value: Decimal | None) -> str | None:
    """1200.000 → "1200", 12.500 → "12.5": без хвостових нулів і експоненти."""
    if value is None:
        return None
    normalized = Decimal(value).normalize()
    return format(normalized, "f") if normalized != 0 else "0"


_SHELF_SEPARATORS = "-_./ "


def shelf_label(rack_code: str | None, shelf_code: str) -> str:
    """«R-5 · 1» для коротких кодів полиць; «R-1-2» лишається як є, бо стелаж уже в коді.

    Те саме правило, що й shelfLocation на фронті: межа після коду стелажа обов'язкова,
    щоб «R-21-1» не вважалась полицею стелажа «R-2».
    """
    if not rack_code:
        return shelf_code
    rack, shelf = rack_code.lower(), shelf_code.lower()
    includes_rack = shelf == rack or (
        shelf.startswith(rack) and len(shelf) > len(rack) and shelf[len(rack)] in _SHELF_SEPARATORS
    )
    return shelf_code if includes_rack else f"{rack_code} · {shelf_code}"


def _reserved_by_stock_item():
    return (
        select(
            StockReservation.stock_item_id.label("stock_item_id"),
            func.sum(StockReservation.quantity).label("reserved"),
        )
        .group_by(StockReservation.stock_item_id)
        .subquery("reserved_by_item")
    )


def _product_stock_query(warehouse_id: int) -> tuple[Select, dict]:
    """Базовий запит: по рядку на товар, що є або був на складі, із сумами та часом останньої зміни."""
    reserved = _reserved_by_stock_item()
    stock = (
        select(
            StockItem.product_id.label("product_id"),
            func.sum(StockItem.quantity).label("on_hand"),
            func.sum(func.coalesce(reserved.c.reserved, ZERO)).label("reserved"),
            func.max(StockItem.updated_at).label("stock_updated_at"),
        )
        .outerjoin(reserved, reserved.c.stock_item_id == StockItem.id)
        .where(StockItem.warehouse_id == warehouse_id)
        .group_by(StockItem.product_id)
        .subquery("stock")
    )
    moves = (
        select(
            StockMovement.product_id.label("product_id"),
            func.max(StockMovement.created_at).label("moved_at"),
        )
        .where(StockMovement.warehouse_id == warehouse_id)
        .group_by(StockMovement.product_id)
        .subquery("moves")
    )

    on_hand = func.coalesce(stock.c.on_hand, ZERO)
    reserved_total = func.coalesce(stock.c.reserved, ZERO)
    available = on_hand - reserved_total
    # greatest у PostgreSQL ігнорує NULL - береться найсвіжіша з двох подій
    updated_at = func.greatest(stock.c.stock_updated_at, moves.c.moved_at)

    query = (
        select(
            Product.id.label("product_id"),
            Product.sku_code,
            Product.name.label("product_name"),
            Product.category_id,
            Category.name.label("category_name"),
            Product.unit_of_measure,
            Product.min_stock_level,
            on_hand.label("on_hand"),
            reserved_total.label("reserved"),
            updated_at.label("updated_at"),
        )
        .select_from(Product)
        .outerjoin(Category, Category.id == Product.category_id)
        .outerjoin(stock, stock.c.product_id == Product.id)
        .outerjoin(moves, moves.c.product_id == Product.id)
        .where(or_(stock.c.product_id.is_not(None), moves.c.product_id.is_not(None)))
    )
    below_min = and_(Product.min_stock_level.is_not(None), available < Product.min_stock_level)
    return query, {"available": available, "below_min": below_min}


def _availability_condition(availability: StockAvailability, available, below_min):
    if availability is StockAvailability.OUT_OF_STOCK:
        return available <= ZERO
    if availability is StockAvailability.LOW:
        return and_(available > ZERO, below_min)
    return and_(available > ZERO, ~below_min)


def _escape_like(value: str) -> str:
    return value.replace("!", "!!").replace("%", "!%").replace("_", "!_")


def _apply_filters(query: Select, exprs: dict, warehouse_id: int, filters: StockFilters) -> Select:
    if filters.product_id is not None:
        query = query.where(Product.id == filters.product_id)
    if filters.category_id is not None:
        query = query.where(Product.category_id == filters.category_id)
    if filters.search and filters.search.strip():
        pattern = f"%{_escape_like(filters.search.strip())}%"
        query = query.where(
            or_(Product.sku_code.ilike(pattern, escape="!"), Product.name.ilike(pattern, escape="!"))
        )
    if filters.inbound_order_id is not None:
        # Товар, частина якого зараз лежить на складі з цієї партії; суми лишаються по всьому товару,
        # бо мінімальний залишок і наявність - властивість товару, а не партії.
        query = query.where(
            exists()
            .where(
                StockItem.product_id == Product.id,
                StockItem.warehouse_id == warehouse_id,
                LpnContainer.id == StockItem.lpn_container_id,
                InboundOrderItem.id == LpnContainer.inbound_order_item_id,
                InboundOrderItem.inbound_order_id == filters.inbound_order_id,
            )
        )
    if filters.availability is not None:
        query = query.where(_availability_condition(filters.availability, exprs["available"], exprs["below_min"]))
    return query


async def _locations(
    session: AsyncSession, warehouse_id: int, product_ids: list[int]
) -> tuple[dict[int, list[tuple[int, str]]], dict[int, list[str]]]:
    """Партії та полиці (зі стелажем), де товари лежать зараз."""
    if not product_ids:
        return {}, {}
    rows = (
        await session.execute(
            select(
                StockItem.product_id,
                Rack.code,
                Shelf.code,
                InboundOrder.id,
                InboundOrder.invoice_number,
            )
            .join(Shelf, Shelf.id == StockItem.shelf_id)
            .join(Rack, Rack.id == Shelf.rack_id)
            .outerjoin(LpnContainer, LpnContainer.id == StockItem.lpn_container_id)
            .outerjoin(InboundOrderItem, InboundOrderItem.id == LpnContainer.inbound_order_item_id)
            .outerjoin(InboundOrder, InboundOrder.id == InboundOrderItem.inbound_order_id)
            .where(StockItem.warehouse_id == warehouse_id, StockItem.product_id.in_(product_ids))
            .order_by(StockItem.product_id, Rack.code, Shelf.code, InboundOrder.id)
        )
    ).all()

    batches: dict[int, dict[int, str]] = defaultdict(dict)
    shelves: dict[int, dict[str, None]] = defaultdict(dict)
    for product_id, rack_code, shelf_code, order_id, invoice_number in rows:
        shelves[product_id][shelf_label(rack_code, shelf_code)] = None
        if order_id is not None:
            batches[product_id][order_id] = invoice_number
    return (
        {pid: list(items.items()) for pid, items in batches.items()},
        {pid: list(codes) for pid, codes in shelves.items()},
    )


async def _to_rows(session: AsyncSession, warehouse_id: int, rows) -> list[ProductStock]:
    product_ids = [row.product_id for row in rows]
    batches, shelves = await _locations(session, warehouse_id, product_ids)
    return [
        ProductStock(
            product_id=row.product_id,
            sku_code=row.sku_code,
            product_name=row.product_name,
            category_id=row.category_id,
            category_name=row.category_name,
            unit_of_measure=UnitOfMeasure(row.unit_of_measure).value,
            min_stock_level=row.min_stock_level,
            on_hand=Decimal(str(row.on_hand)),
            reserved=Decimal(str(row.reserved)),
            updated_at=row.updated_at,
            batches=batches.get(row.product_id, []),
            shelves=shelves.get(row.product_id, []),
        )
        for row in rows
    ]


async def list_product_stock(
    session: AsyncSession,
    warehouse_id: int,
    filters: StockFilters,
    *,
    page: int | None = None,
    page_size: int | None = None,
) -> tuple[list[ProductStock], int]:
    """Товари складу з фільтрами. Без page - усі рядки (для експорту)."""
    query, exprs = _product_stock_query(warehouse_id)
    query = _apply_filters(query, exprs, warehouse_id, filters)

    total = await session.scalar(select(func.count()).select_from(query.subquery())) or 0
    if total == 0:
        return [], 0

    query = query.order_by(Product.sku_code, Product.id)
    if page is not None and page_size is not None:
        query = query.offset((page - 1) * page_size).limit(page_size)
    rows = (await session.execute(query)).all()
    return await _to_rows(session, warehouse_id, rows), total


async def get_product_stock(session: AsyncSession, warehouse_id: int, product_id: int) -> ProductStock | None:
    items, _ = await list_product_stock(session, warehouse_id, StockFilters(product_id=product_id))
    return items[0] if items else None


async def get_summary(session: AsyncSession, warehouse_id: int) -> WarehouseSummary:
    """Картки над таблицею: по всьому складу, без фільтрів."""
    query, exprs = _product_stock_query(warehouse_id)
    products = query.add_columns(exprs["below_min"].label("is_below_min")).subquery()
    row = (
        await session.execute(
            select(
                func.count(),
                func.coalesce(func.sum(products.c.on_hand), ZERO),
                func.coalesce(func.sum(products.c.reserved), ZERO),
                func.count().filter(products.c.is_below_min),
            )
        )
    ).one()

    batches = await session.scalar(
        select(func.count(func.distinct(InboundOrderItem.inbound_order_id)))
        .select_from(StockItem)
        .join(LpnContainer, LpnContainer.id == StockItem.lpn_container_id)
        .join(InboundOrderItem, InboundOrderItem.id == LpnContainer.inbound_order_item_id)
        .where(StockItem.warehouse_id == warehouse_id)
    )
    return WarehouseSummary(
        positions=row[0],
        batches=batches or 0,
        on_hand=Decimal(str(row[1])),
        reserved=Decimal(str(row[2])),
        below_min=row[3],
    )


async def get_placements(session: AsyncSession, warehouse_id: int, product_id: int) -> list[dict]:
    """Де саме лежить товар: полиця, LPN, партія і резерв кожного залишку."""
    reserved = _reserved_by_stock_item()
    rows = (
        await session.execute(
            select(
                StockItem.id,
                StockItem.quantity,
                func.coalesce(reserved.c.reserved, ZERO),
                Shelf.id,
                Shelf.code,
                Rack.code,
                LpnContainer.qr,
                InboundOrder.id,
                InboundOrder.invoice_number,
            )
            .join(Shelf, Shelf.id == StockItem.shelf_id)
            .join(Rack, Rack.id == Shelf.rack_id)
            .outerjoin(reserved, reserved.c.stock_item_id == StockItem.id)
            .outerjoin(LpnContainer, LpnContainer.id == StockItem.lpn_container_id)
            .outerjoin(InboundOrderItem, InboundOrderItem.id == LpnContainer.inbound_order_item_id)
            .outerjoin(InboundOrder, InboundOrder.id == InboundOrderItem.inbound_order_id)
            .where(StockItem.warehouse_id == warehouse_id, StockItem.product_id == product_id)
            # FIFO: старіші партії першими - у такому порядку їх і відбиратимуть
            .order_by(InboundOrder.id.nulls_first(), Shelf.code, StockItem.id)
        )
    ).all()
    placements = []
    for item_id, quantity, item_reserved, shelf_id, shelf_code, rack_code, lpn, order_id, invoice in rows:
        on_hand = Decimal(str(quantity))
        item_reserved = Decimal(str(item_reserved))
        placements.append(
            {
                "stock_item_id": item_id,
                "inbound_order_id": order_id,
                "batch": invoice,
                "shelf_id": shelf_id,
                "shelf_code": shelf_code,
                "rack_code": rack_code,
                "lpn": lpn,
                "on_hand": decimal_str(on_hand),
                "reserved": decimal_str(item_reserved),
                "available": decimal_str(on_hand - item_reserved),
            }
        )
    return placements


async def get_reservations(session: AsyncSession, warehouse_id: int, product_id: int) -> list[dict]:
    """Вихідні накладні, що тримають товар під резервом, із сумою по кожній."""
    rows = (
        await session.execute(
            select(
                OutboundOrder.id,
                OutboundOrder.invoice_number,
                func.sum(StockReservation.quantity),
            )
            .select_from(StockReservation)
            .join(StockItem, StockItem.id == StockReservation.stock_item_id)
            .join(OutboundOrderItem, OutboundOrderItem.id == StockReservation.outbound_order_item_id)
            .join(OutboundOrder, OutboundOrder.id == OutboundOrderItem.outbound_order_id)
            .where(StockItem.warehouse_id == warehouse_id, StockItem.product_id == product_id)
            .group_by(OutboundOrder.id, OutboundOrder.invoice_number)
            .order_by(OutboundOrder.id)
        )
    ).all()
    return [
        {"outbound_order_id": order_id, "invoice_number": invoice, "quantity": decimal_str(Decimal(str(quantity)))}
        for order_id, invoice, quantity in rows
    ]


async def list_batches(session: AsyncSession, warehouse_id: int) -> list[dict]:
    """Партії, товар з яких зараз лежить на складі, - від новіших до старіших."""
    received_at = func.min(StockItem.created_at)
    rows = (
        await session.execute(
            select(InboundOrder.id, InboundOrder.invoice_number, Supplier.company_name, received_at)
            .select_from(StockItem)
            .join(LpnContainer, LpnContainer.id == StockItem.lpn_container_id)
            .join(InboundOrderItem, InboundOrderItem.id == LpnContainer.inbound_order_item_id)
            .join(InboundOrder, InboundOrder.id == InboundOrderItem.inbound_order_id)
            .outerjoin(Supplier, Supplier.id == InboundOrder.supplier_id)
            .where(StockItem.warehouse_id == warehouse_id)
            .group_by(InboundOrder.id, InboundOrder.invoice_number, Supplier.company_name)
            .order_by(received_at.desc(), InboundOrder.id.desc())
        )
    ).all()
    return [
        {"inbound_order_id": order_id, "invoice_number": invoice, "supplier_name": supplier, "received_at": received}
        for order_id, invoice, supplier, received in rows
    ]
