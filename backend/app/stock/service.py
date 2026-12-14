
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN
from uuid import uuid4

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.enums import (
    LPN_RESERVING_STATUSES,
    LpnStatus,
    StockMovementType,
    UnitOfMeasure,
)
from app.core.units import volume_m3
from app.products.models import Product, Category
from app.stock.models import LpnContainer, StockItem, StockMovement, StockReservation
from app.warehouses.models import Rack, Shelf

ZERO = Decimal("0")
QUANTITY_STEP = Decimal("0.01")
WHOLE_UNIT_STEP = Decimal("1")

# Штуки, коробки й палети не діляться: на полицю кладемо лише цілу кількість.
COUNTABLE_UNITS = frozenset({UnitOfMeasure.PCS, UnitOfMeasure.BOX, UnitOfMeasure.PALLET})


def quantity_step(product: Product) -> Decimal:
    """Найменша частка товару, яку можна покласти на полицю окремо."""
    # UnitOfMeasure(...) - щоб і рядок "pcs", і член enum порівнювались однаково.
    unit = UnitOfMeasure(product.unit_of_measure)
    return WHOLE_UNIT_STEP if unit in COUNTABLE_UNITS else QUANTITY_STEP


class StockError(Exception):
    pass


@dataclass(frozen=True)
class StockQuantities:
    """Фактична, зарезервована та доступна кількість товару."""

    actual: Decimal = ZERO
    reserved: Decimal = ZERO

    @property
    def available(self) -> Decimal:
        return self.actual - self.reserved



@dataclass(frozen=True)
class Shortage:
    

    product_id: int
    product_name: str
    sku_code: str
    requested: Decimal
    available: Decimal

    @property
    def missing(self) -> Decimal:
        return max(ZERO, self.requested - self.available)

    def to_dict(self) -> dict:
        return {
            "product_id": self.product_id,
            "product_name": self.product_name,
            "sku_code": self.sku_code,
            "requested": str(self.requested),
            "available": str(self.available),
            "shortage": str(self.missing),
        }

@dataclass(frozen=True)
class CapacityShortage:
    

    product_id: int
    product_name: str
    sku_code: str
    requested: Decimal
    placed: Decimal
    reason: str

    @property
    def unplaced(self) -> Decimal:
        return max(ZERO, self.requested - self.placed)

    def to_dict(self) -> dict:
        return {
            "product_id": self.product_id,
            "product_name": self.product_name,
            "sku_code": self.sku_code,
            "requested": str(self.requested),
            "placed": str(self.placed),
            "unplaced": str(self.unplaced),
            "reason": self.reason,
        }

@dataclass(frozen=True)
class ShelfPlacement:
    """Скільки одиниць товару лягає на полицю: пробний план або фактичне розміщення."""

    product_id: int
    package_type: str
    shelf_id: int
    shelf_code: str
    rack_code: str
    quantity: Decimal

class InsufficientStockError(StockError):
    

    def __init__(self, shortages: list[Shortage]):
        self.shortages = shortages
        super().__init__("Недостатньо залишків на складі")

class InsufficientCapacityError(StockError):
    

    def __init__(self, shortages: list[CapacityShortage]):
        self.shortages = shortages
        super().__init__("Недостатньо місця на полицях складу")

async def get_products(
    session: AsyncSession, product_ids: list[int]
) -> dict[int, Product]:
    if not product_ids:
        return {}
    products = (
        await session.scalars(select(Product).where(Product.id.in_(product_ids)))
    ).all()
    return {product.id: product for product in products}


async def get_stock_quantities(
    session: AsyncSession,
    warehouse_id: int | None = None,
    product_ids: list[int] | None = None,
    *,
    for_update: bool = False,
) -> dict[int, StockQuantities]:
    """Розраховує залишки товарів з урахуванням активних резервів."""

    conditions = []

    if warehouse_id is not None:
        conditions.append(
            StockItem.warehouse_id == warehouse_id
        )

    if product_ids is not None:
        if not product_ids:
            return {}

        conditions.append(
            StockItem.product_id.in_(product_ids)
        )

    if for_update:
        lock_stmt = (
            select(StockItem.id)
            .where(*conditions)
            .order_by(StockItem.id)
            .with_for_update()
        )
        await session.execute(lock_stmt)

    reservations = (
        select(
            StockReservation.stock_item_id,
            func.sum(StockReservation.quantity).label("reserved"),
        )
        .group_by(StockReservation.stock_item_id)
        .subquery()
    )

    stmt = (
        select(
            StockItem.product_id,
            func.sum(StockItem.quantity).label("actual"),
            func.coalesce(
                func.sum(reservations.c.reserved),
                ZERO,
            ).label("reserved"),
        )
        .outerjoin(
            reservations,
            reservations.c.stock_item_id == StockItem.id,
        )
        .where(*conditions)
        .group_by(StockItem.product_id)
    )

    rows = (await session.execute(stmt)).all()

    return {
        product_id: StockQuantities(
            actual=Decimal(str(actual)),
            reserved=Decimal(str(reserved)),
        )
        for product_id, actual, reserved in rows
    }




async def get_available_quantities(
    session: AsyncSession,
    warehouse_id: int,
    product_ids: list[int] | None = None,
    *,
    for_update: bool = False,
) -> dict[int, Decimal]:
    """Повертає доступну кількість товарів з урахуванням резервів."""

    quantities = await get_stock_quantities(
        session,
        warehouse_id,
        product_ids,
        for_update=for_update,
    )

    return {
        product_id: stock.available
        for product_id, stock in quantities.items()
    }

async def get_stock_items(
    session: AsyncSession,
    warehouse_id: int,
    product_id: int | None = None,
    *,
    for_update: bool = False,
) -> list[StockItem]:
    stmt = select(StockItem).where(StockItem.warehouse_id == warehouse_id)
    if product_id is not None:
        stmt = stmt.where(StockItem.product_id == product_id)
    stmt = stmt.order_by(StockItem.shelf_id, StockItem.id)
    if for_update:
        stmt = stmt.with_for_update()
    return list((await session.scalars(stmt)).all())


# ── Резерв під завдання на відбір ─────────────────────────────────────────


async def reserved_by_stock_item(
    session: AsyncSession, stock_item_ids: list[int]
) -> dict[int, Decimal]:
    """Скільки з кожного рядка залишку вже обіцяно незавершеним відборам."""

    if not stock_item_ids:
        return {}
    rows = await session.execute(
        select(StockReservation.stock_item_id, func.sum(StockReservation.quantity))
        .where(StockReservation.stock_item_id.in_(stock_item_ids))
        .group_by(StockReservation.stock_item_id)
    )
    return {stock_item_id: Decimal(str(quantity)) for stock_item_id, quantity in rows.all()}


def reserve_stock(
    session: AsyncSession,
    *,
    stock_item_id: int,
    outbound_order_item_id: int,
    quantity: Decimal,
) -> None:
    session.add(
        StockReservation(
            stock_item_id=stock_item_id,
            outbound_order_item_id=outbound_order_item_id,
            quantity=quantity,
        )
    )


async def release_step_reservation(
    session: AsyncSession,
    *,
    outbound_order_item_id: int,
    product_id: int,
    shelf_id: int,
    lpn_container_id: int | None,
) -> None:
    """Знімає резерв кроку відбору: рядки залишку цієї полиці (і LPN) під позицію накладної.

    Викликати до списання: залишок, що спорожнів, видаляється, а резерв на нього
    посилається з ON DELETE RESTRICT.
    """

    stock_items = select(StockItem.id).where(
        StockItem.product_id == product_id,
        StockItem.shelf_id == shelf_id,
        StockItem.lpn_container_id == lpn_container_id
        if lpn_container_id is not None
        else StockItem.lpn_container_id.is_(None),
    )
    await session.execute(
        delete(StockReservation).where(
            StockReservation.outbound_order_item_id == outbound_order_item_id,
            StockReservation.stock_item_id.in_(stock_items),
        )
    )


async def release_order_reservations(
    session: AsyncSession, outbound_order_item_ids: list[int]
) -> None:
    if not outbound_order_item_ids:
        return
    await session.execute(
        delete(StockReservation).where(
            StockReservation.outbound_order_item_id.in_(outbound_order_item_ids)
        )
    )

async def _active_shelves(session: AsyncSession, warehouse_id: int) -> list[Shelf]:
    
    from app.core.enums import ShelfStatus

    shelves = (
        await session.scalars(
            select(Shelf)
            .join(Rack, Shelf.rack_id == Rack.id)
            .where(Rack.warehouse_id == warehouse_id)
            .options(selectinload(Shelf.rack))
            .order_by(Shelf.id)
        )
    ).all()
    return [shelf for shelf in shelves if shelf.status == ShelfStatus.ACTIVE]


async def get_stock_details(
    session: AsyncSession,
    *,
    warehouse_id: int | None = None,
    search: str | None = None,
    category_id: int | None = None,
    shelf_id: int | None = None,
    inbound_order_id: int | None = None,
    lpn_container_id: int | None = None,
    product_id: int | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[dict], int]:
    """Отримати деталізовані залишки з фільтрацією та пагінацією."""

    from app.orders.models import InboundOrder, InboundOrderItem

    # Формуємо основний запит для отримання залишків.
    stmt = (
        select(
            StockItem.id.label("stock_item_id"),
            Product.id.label("product_id"),
            Product.name.label("product_name"),
            Product.sku_code.label("sku_code"),
            Product.unit_of_measure.label("unit_of_measure"),
            Category.id.label("category_id"),
            Category.name.label("category_name"),
            StockItem.warehouse_id.label("warehouse_id"),
            Shelf.id.label("shelf_id"),
            Shelf.code.label("shelf_code"),
            Rack.code.label("rack_code"),
            StockItem.package_type.label("package_type"),
            LpnContainer.id.label("lpn_container_id"),
            LpnContainer.qr.label("lpn_qr"),
            InboundOrder.id.label("inbound_order_id"),
            InboundOrder.invoice_number.label("invoice_number"),
            StockItem.quantity.label("actual"),
        )
        .select_from(StockItem)
        .join(Product, StockItem.product_id == Product.id)
        .join(Category, Product.category_id == Category.id)
        .join(Shelf, StockItem.shelf_id == Shelf.id)
        .join(Rack, Shelf.rack_id == Rack.id)
        .outerjoin(
            LpnContainer,
            StockItem.lpn_container_id == LpnContainer.id,
        )
        .outerjoin(
            InboundOrderItem,
            LpnContainer.inbound_order_item_id == InboundOrderItem.id,
        )
        .outerjoin(
            InboundOrder,
            InboundOrderItem.inbound_order_id == InboundOrder.id,
        )
    )

    # Фільтрація залишків.
    if warehouse_id is not None:
        stmt = stmt.where(
            StockItem.warehouse_id == warehouse_id
        )

    if category_id is not None:
        stmt = stmt.where(
            Product.category_id == category_id
        )

    if shelf_id is not None:
        stmt = stmt.where(
            StockItem.shelf_id == shelf_id
        )

    if inbound_order_id is not None:
        stmt = stmt.where(
            InboundOrder.id == inbound_order_id
        )

    if lpn_container_id is not None:
        stmt = stmt.where(
            StockItem.lpn_container_id == lpn_container_id
        )

    if product_id is not None:
        stmt = stmt.where(
            StockItem.product_id == product_id
        )

    # Пошук за SKU або назвою без урахування регістру.
    if search and search.strip():
        search_value = (
            search.strip()
            .replace("!", "!!")
            .replace("%", "!%")
            .replace("_", "!_")
        )
        pattern = f"%{search_value}%"

        stmt = stmt.where(
            or_(
                Product.sku_code.ilike(pattern, escape="!"),
                Product.name.ilike(pattern, escape="!"),
            )
        )

    # Загальна кількість записів до застосування пагінації.
    total = await session.scalar(
        select(func.count()).select_from(stmt.subquery())
    ) or 0

    if total == 0:
        return [], 0

    # Обчислюємо суму резервів для кожного StockItem.
    reservations = (
        select(
            StockReservation.stock_item_id,
            func.sum(StockReservation.quantity).label("reserved"),
        )
        .group_by(StockReservation.stock_item_id)
        .subquery()
    )

    stmt = (
        stmt.outerjoin(
            reservations,
            reservations.c.stock_item_id == StockItem.id,
        )
        .add_columns(
            func.coalesce(
                reservations.c.reserved,
                ZERO,
            ).label("reserved")
        )
        .order_by(Product.sku_code, StockItem.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )

    rows = (await session.execute(stmt)).mappings().all()

    items = []

    for row in rows:
        item = dict(row)

        actual = Decimal(str(item["actual"]))
        reserved = Decimal(str(item["reserved"]))

        item["unit_of_measure"] = UnitOfMeasure(
            item["unit_of_measure"]
        ).value

        item["actual"] = str(actual)
        item["reserved"] = str(reserved)
        item["available"] = str(actual - reserved)

        items.append(item)

    return items, total


async def _reserved_rows(
    session: AsyncSession, warehouse_id: int, *, for_update: bool = False
) -> list[tuple[int, Decimal, int]]:
    """(shelf_id, quantity, product_id) LPN, які ще не на полиці, але місце під них зайняте."""

    from app.orders.models import InboundOrderItem

    stmt = (
        select(
            LpnContainer.shelf_id,
            LpnContainer.quantity,
            InboundOrderItem.product_id,
        )
        .join(
            InboundOrderItem,
            LpnContainer.inbound_order_item_id == InboundOrderItem.id,
        )
        .where(
            LpnContainer.warehouse_id == warehouse_id,
            LpnContainer.status.in_(LPN_RESERVING_STATUSES),
            LpnContainer.shelf_id.is_not(None),
            LpnContainer.quantity.is_not(None),
        )
    )
    if for_update:
        stmt = stmt.with_for_update(of=LpnContainer)
    return [tuple(row) for row in (await session.execute(stmt)).all()]


async def _used_capacity(
    session: AsyncSession, warehouse_id: int, *, for_update: bool = False
) -> dict[int, tuple[Decimal, Decimal]]:
    """Зайнятий об'єм і вага кожної полиці: залишки плюс резерв під LPN."""

    stmt = select(
        StockItem.shelf_id,
        StockItem.quantity,
        StockItem.product_id,
    ).where(StockItem.warehouse_id == warehouse_id)
    if for_update:
        stmt = stmt.with_for_update()
    rows = [tuple(row) for row in (await session.execute(stmt)).all()]
    rows += await _reserved_rows(session, warehouse_id, for_update=for_update)
    if not rows:
        return {}

    product_ids = {row[2] for row in rows}
    products = await get_products(session, list(product_ids))

    used: dict[int, tuple[Decimal, Decimal]] = {}
    for shelf_id, quantity, product_id in rows:
        product = products.get(product_id)
        if product is None:
            continue
        qty = Decimal(str(quantity))
        volume = volume_m3(product.width, product.length, product.height) * qty
        weight = Decimal(str(product.weight)) * qty
        current_volume, current_weight = used.get(shelf_id, (ZERO, ZERO))
        used[shelf_id] = (current_volume + volume, current_weight + weight)
    return used

def _fits_dimensions(product: Product, shelf: Shelf) -> bool:
    return (
        product.width <= shelf.width
        and product.length <= shelf.length
        and product.height <= shelf.height
    )

def _get_capacity_shortage_reason(
    shelves: list[Shelf],
    used: dict[int, tuple[Decimal, Decimal]],
    unit_volume: Decimal,
    unit_weight: Decimal,
    remaining: Decimal,
    step: Decimal = QUANTITY_STEP,
) -> str:
    if not shelves:
        return "на складі немає жодної активної полиці"

    total_by_volume = ZERO
    total_by_weight = ZERO

    for shelf in shelves:
        used_volume, used_weight = used.get(shelf.id, (ZERO, ZERO))

        free_volume = max(
            ZERO,
            volume_m3(shelf.width, shelf.length, shelf.height) - used_volume,
        )
        free_weight = max(
            ZERO,
            Decimal(str(shelf.max_weight)) - used_weight,
        )

        if unit_volume > ZERO:
            total_by_volume += (free_volume / unit_volume).quantize(
                step, rounding=ROUND_DOWN
            )

        if unit_weight > ZERO:
            total_by_weight += (free_weight / unit_weight).quantize(
                step, rounding=ROUND_DOWN
            )

    volume_shortage = unit_volume > ZERO and total_by_volume < remaining
    weight_shortage = unit_weight > ZERO and total_by_weight < remaining

    if volume_shortage and weight_shortage:
        return "недостатньо вільного об'єму та вантажопідйомності полиць"

    if volume_shortage:
        return "недостатньо вільного об'єму на полицях"

    if weight_shortage:
        return "недостатньо вантажопідйомності полиць"

    return "недостатньо місця з одночасним урахуванням об'єму та ваги"


def split_into_packages(
    quantity: Decimal,
    units_per_package: int | None,
) -> Iterator[Decimal]:
    if units_per_package is not None and units_per_package <= 0:
        raise ValueError(
            "Кількість одиниць в упаковці має бути додатною"
        )

    package_capacity = (
        quantity if units_per_package is None
        else Decimal(units_per_package)
    )

    remaining = quantity
    while remaining > 0:
        package_quantity = min(remaining, package_capacity)
        yield package_quantity
        remaining -= package_quantity


@dataclass(frozen=True)
class _PlannedTake:
    """Одна частка партії, яку план кладе на конкретну полицю."""

    shelf: Shelf
    product_id: int
    package_type: str
    quantity: Decimal


def _to_placement(take: _PlannedTake) -> ShelfPlacement:
    return ShelfPlacement(
        product_id=take.product_id,
        package_type=take.package_type,
        shelf_id=take.shelf.id,
        shelf_code=take.shelf.code,
        rack_code=take.shelf.rack.code,
        quantity=take.quantity,
    )


async def _plan(
    session: AsyncSession,
    warehouse_id: int,
    items: list[tuple[int, Decimal, str]],
    *,
    lock: bool,
) -> tuple[list[_PlannedTake], list[CapacityShortage]]:
    """Обирає полиці для партії з урахуванням залишків і резерву; нічого не записує."""
    shelves = await _active_shelves(session, warehouse_id)
    used = await _used_capacity(session, warehouse_id, for_update=lock)
    products = await get_products(session, [item[0] for item in items])

    takes: list[_PlannedTake] = []
    shortages: list[CapacityShortage] = []

    ordered_items = sorted(
        (item for item in items if item[0] in products),
        key=lambda item: (
            -volume_m3(
                products[item[0]].width,
                products[item[0]].length,
                products[item[0]].height,
            ),
            -Decimal(str(products[item[0]].weight)),
            item[0],
        ),
    )

    for product_id, quantity, package_type in ordered_items:
        product = products.get(product_id)
        if product is None:
            continue
        unit_volume = volume_m3(product.width, product.length, product.height)
        unit_weight = Decimal(str(product.weight))
        remaining = Decimal(str(quantity))
        placed = ZERO
        units_per_package = product.units_per_package
        step = quantity_step(product)

        if unit_volume <= 0 or unit_weight <= 0:
            unit_volume = ZERO

        suitable_shelves = [
            shelf for shelf in shelves
            if _fits_dimensions(product, shelf)
        ]

        ordered_shelves = sorted(
            suitable_shelves,
            key=lambda shelf: (
                volume_m3(shelf.width, shelf.length, shelf.height)
                - used.get(shelf.id, (ZERO, ZERO))[0],
                shelf.id,
            ),
        )

        # Без units_per_package уся кількість - одна «упаковка», яку можна ділити
        # між полицями за вільним місцем, як і раніше. З units_per_package кожна
        # коробка лягає на одну полицю цілою; якщо цілою не влазить нікуди,
        # розміщення зупиняється, а решта йде в нестачу.
        for package_quantity in split_into_packages(
            remaining,
            units_per_package,
        ):
            package_remaining = package_quantity

            for shelf in ordered_shelves:
                if package_remaining <= ZERO:
                    break

                used_volume, used_weight = used.get(
                    shelf.id, (ZERO, ZERO)
                )

                free_volume = (
                    volume_m3(
                        shelf.width,
                        shelf.length,
                        shelf.height,
                    ) - used_volume
                )
                free_weight = (
                    Decimal(str(shelf.max_weight)) - used_weight
                )

                if free_volume <= ZERO or free_weight <= ZERO:
                    continue

                if units_per_package is None:
                    by_volume = (
                        free_volume / unit_volume
                        if unit_volume > ZERO
                        else Decimal("1e12")
                    )
                    by_weight = (
                        free_weight / unit_weight
                        if unit_weight > ZERO
                        else Decimal("1e12")
                    )

                    space = min(by_volume, by_weight)

                    # Залишок, що влазить повністю, кладемо як є (навіть дробовий
                    # залишок штук із накладної), інакше - скільки влазить цілими
                    # кроками: для штук це цілі одиниці, а не 14,94 шт.
                    if space >= package_remaining:
                        take = package_remaining.quantize(
                            QUANTITY_STEP, rounding=ROUND_DOWN
                        )
                    else:
                        take = space.quantize(step, rounding=ROUND_DOWN)

                    if take <= ZERO:
                        continue

                else:
                    take = package_remaining

                    if (
                        unit_volume * take > free_volume
                        or unit_weight * take > free_weight
                    ):
                        continue

                takes.append(
                    _PlannedTake(
                        shelf=shelf,
                        product_id=product_id,
                        package_type=package_type,
                        quantity=take,
                    )
                )

                used[shelf.id] = (
                    used_volume + unit_volume * take,
                    used_weight + unit_weight * take,
                )

                package_remaining -= take
                remaining -= take
                placed += take

            if package_remaining > ZERO:
                break

        if remaining > 0:
            if shelves and not suitable_shelves:
                reason = "габарити товару перевищують габарити доступних полиць"
            else:
                reason = _get_capacity_shortage_reason(
                    suitable_shelves,
                    used,
                    unit_volume,
                    unit_weight,
                    remaining,
                    step,
                )
            shortages.append(
                CapacityShortage(
                    product_id=product_id,
                    product_name=product.name,
                    sku_code=product.sku_code,
                    requested=Decimal(str(quantity)),
                    placed=placed,
                    reason=reason,
                )
            )

    return takes, shortages


async def plan_incoming(
    session: AsyncSession,
    warehouse_id: int,
    items: list[tuple[int, Decimal, str]],
    *,
    lock: bool = False,
) -> tuple[list[ShelfPlacement], list[CapacityShortage]]:
    """План розміщення партії без запису залишків.

    Той самий алгоритм використовують пробна перевірка вміщуваності і
    проведення накладної. ``lock=True`` - під час проведення: блокує залишки
    й резерв складу до кінця транзакції.
    """
    takes, shortages = await _plan(session, warehouse_id, items, lock=lock)
    return [_to_placement(take) for take in takes], shortages


def _put_on_shelf(
    session: AsyncSession,
    existing: dict[tuple[int, int, str], StockItem],
    warehouse_id: int,
    *,
    product_id: int,
    package_type: str,
    shelf_id: int,
    quantity: Decimal,
    user_id: int | None,
    order_id: int | None,
    lpn_container_id: int | None = None,
    source_shelf_id: int | None = None,
) -> None:
    """Додає кількість на полицю і пише рух приходу; ``existing`` - уже завантажені залишки."""

#зміна пошуку наявного залишку
    key = (shelf_id, product_id, package_type)

    stock_item = (
        existing.get(key)
        if lpn_container_id is None
        else None
    )
    #оновлення створення StockItem
    if stock_item is None:
        stock_item = StockItem(
            product_id=product_id,
            shelf_id=shelf_id,
            warehouse_id=warehouse_id,
            quantity=quantity,
            package_type=package_type,
            lpn_container_id=lpn_container_id,
        )
        session.add(stock_item)

        if lpn_container_id is None:
            existing[key] = stock_item
    else:
        stock_item.quantity = Decimal(str(stock_item.quantity)) + quantity

    session.add(
        StockMovement(
            product_id=product_id,
            source_shelf_id=source_shelf_id,
            destination_shelf_id=shelf_id,
            warehouse_id=warehouse_id,
            lpn_container_id=lpn_container_id,
            quantity=quantity,
            movement_type=StockMovementType.INBOUND_ORDER,
            order_id=order_id,
            created_by_user_id=user_id,
        )
    )


async def store_on_shelf(
    session: AsyncSession,
    warehouse_id: int,
    *,
    product_id: int,
    package_type: str,
    shelf_id: int,
    quantity: Decimal,
    lpn_container_id: int,
    user_id: int | None = None,
    order_id: int | None = None,
    source_shelf_id: int | None = None,
) -> None:
    """Зараховує товар LPN на полицю окремим записом залишку."""

    _put_on_shelf(
        session,
        {},
        warehouse_id,
        product_id=product_id,
        package_type=package_type,
        shelf_id=shelf_id,
        quantity=quantity,
        user_id=user_id,
        order_id=order_id,
        lpn_container_id=lpn_container_id,
        source_shelf_id=source_shelf_id,
    )

    await session.flush()

async def place_incoming(
    session: AsyncSession,
    warehouse_id: int,
    items: list[tuple[int, Decimal, str]],
    *,
    user_id: int | None = None,
    order_id: int | None = None,
    placements: list[ShelfPlacement] | None = None,
) -> list[CapacityShortage]:
    """Планує розміщення партії і одразу кладе її на полиці.

    placements - якщо передано, сюди дописується, що й на яку полицю покладено.
    """
    takes, shortages = await _plan(session, warehouse_id, items, lock=True)

    existing = {
        (item.shelf_id, item.product_id, item.package_type): item
        for item in await get_stock_items(
            session, warehouse_id, for_update=True
        )
        if item.lpn_container_id is None
    }
    for take in takes:
        _put_on_shelf(
            session,
            existing,
            warehouse_id,
            product_id=take.product_id,
            package_type=take.package_type,
            shelf_id=take.shelf.id,
            quantity=take.quantity,
            user_id=user_id,
            order_id=order_id,
            source_shelf_id=None,
        )
        if placements is not None:
            placements.append(_to_placement(take))

    await session.flush()
    return shortages

async def check_availability(
    session: AsyncSession,
    warehouse_id: int,
    items: list[tuple[int, Decimal, str]],
    *,
    for_update: bool = False,
) -> list[Shortage]:
    
    available = await get_available_quantities(
        session, warehouse_id, [item[0] for item in items], for_update=for_update
    )
    products = await get_products(session, [item[0] for item in items])

    shortages: list[Shortage] = []
    required: dict[int, Decimal] = {}
    for product_id, quantity, _package_type in items:
        required[product_id] = required.get(product_id, ZERO) + Decimal(str(quantity))

    for product_id, needed in required.items():
        have = available.get(product_id, ZERO)
        if have >= needed:
            continue
        product = products.get(product_id)
        shortages.append(
            Shortage(
                product_id=product_id,
                product_name=product.name if product else f"Товар №{product_id}",
                sku_code=product.sku_code if product else "",
                requested=needed,
                available=have,
            )
        )
    return shortages

async def remove_outgoing(
    session: AsyncSession,
    warehouse_id: int,
    items: list[tuple[int, Decimal, str]],
    *,
    user_id: int | None = None,
    order_id: int | None = None,
) -> None:
    
    shortages = await check_availability(
        session, warehouse_id, items, for_update=True
    )
    if shortages:
        raise InsufficientStockError(shortages)

    products = await get_products(session, [item[0] for item in items])
    stock_items = await get_stock_items(session, warehouse_id, for_update=True)

    # FIFO: спершу найстаріший залишок (за датою надходження, потім id),
    # а не довільний порядок за полицею. Так списання завжди бере
    # найстаріші LPN/партії, як вимагає облік.
    stock_items.sort(
        key=lambda item: (item.product_id, item.created_at, item.id)
    )
    by_product: dict[int, list[StockItem]] = {}
    for stock_item in stock_items:
        by_product.setdefault(stock_item.product_id, []).append(stock_item)
    # Зарезервоване під чужі завдання на відбір не чіпаємо: інакше комірник
    # прийде по товар, якого вже немає.
    reserved = await reserved_by_stock_item(session, [item.id for item in stock_items])

    for product_id, quantity, _package_type in items:
        remaining = Decimal(str(quantity))
        product = products.get(product_id)
        unit_volume = (
            volume_m3(product.width, product.length, product.height) if product else ZERO
        )
        unit_weight = Decimal(str(product.weight)) if product else ZERO

        for stock_item in by_product.get(product_id, []):
            if remaining <= 0:
                break
            on_hand = Decimal(str(stock_item.quantity))
            available = on_hand - reserved.get(stock_item.id, ZERO)
            if available <= 0:
                continue
            take = min(available, remaining)

            session.add(
                StockMovement(
                    product_id=product_id,
                    source_shelf_id=stock_item.shelf_id,
                    destination_shelf_id=None,
                    warehouse_id=warehouse_id,
                    lpn_container_id=stock_item.lpn_container_id,
                    quantity=-take,
                    movement_type=StockMovementType.OUTBOUND_ORDER,
                    order_id=order_id,
                    created_by_user_id=user_id,
                )
            )

            new_quantity = on_hand - take
            if new_quantity <= 0:
                await session.delete(stock_item)
            else:
                stock_item.quantity = new_quantity
            remaining -= take

        if remaining > 0:  # pragma: no cover - перевірка вище мала б відловити це раніше
            raise InsufficientStockError(
                [
                    Shortage(
                        product_id=product_id,
                        product_name=product.name if product else f"Товар №{product_id}",
                        sku_code=product.sku_code if product else "",
                        requested=Decimal(str(quantity)),
                        available=Decimal("0"),
                    )
                ]
            )

    await session.flush()

async def delete_stock_for_warehouse(session: AsyncSession, warehouse_id: int) -> None:

    await session.execute(
        delete(StockReservation).where(
            StockReservation.stock_item_id.in_(
                select(StockItem.id).where(StockItem.warehouse_id == warehouse_id)
            )
        )
    )
    await session.execute(
        delete(StockMovement).where(StockMovement.warehouse_id == warehouse_id)
    )
    await session.execute(
        delete(StockItem).where(StockItem.warehouse_id == warehouse_id)
    )
    await session.commit()



async def create_lpn_container(
    session: AsyncSession,
    warehouse_id: int,
    *,
    inbound_order_item_id: int | None = None,
    shelf_id: int | None = None,
    quantity: Decimal | None = None,
    status: LpnStatus = LpnStatus.PLANNED,
) -> LpnContainer:
    """Створює LPN-контейнер (одиницю зберігання) з унікальним QR.

    Код генерується після INSERT, щоб бути коротким і послідовним:
    ``LPN-0000025`` - його ж друкують на етикетці.
    """

    container = LpnContainer(
        warehouse_id=warehouse_id,
        inbound_order_item_id=inbound_order_item_id,
        shelf_id=shelf_id,
        quantity=quantity,
        status=status,
        qr=f"LPN-{uuid4().hex[:12].upper()}",
    )

    session.add(container)
    await session.flush()

    container.qr = f"LPN-{container.id:07d}"
    await session.flush()

    return container

async def pick_from_shelf(
    session: AsyncSession,
    warehouse_id: int,
    *,
    product_id: int,
    package_type: str,
    shelf_id: int,
    quantity: Decimal,
    lpn_container_id: int | None = None,
    user_id: int | None = None,
    order_id: int | None = None,
) -> Decimal:
    """Списує товар із конкретної полиці (крок відбору).

    Повертає фактично списану кількість. Якщо на полиці менше, ніж треба,
    кидає :class:`InsufficientStockError`.
    """

    requested: Decimal = Decimal(str(quantity))
    conditions = [
        StockItem.warehouse_id == warehouse_id,
        StockItem.product_id == product_id,
        StockItem.package_type == package_type,
        StockItem.shelf_id == shelf_id,
    ]
    if lpn_container_id is not None:
        conditions.append(StockItem.lpn_container_id == lpn_container_id)
    
    stock_item: StockItem | None = await session.scalar(
        select(StockItem)
        .where(*conditions)
        .order_by(StockItem.created_at, StockItem.id)
        .limit(1)
        .with_for_update()
        .execution_options(populate_existing=True)
    )

    available: Decimal = (
        Decimal(str(stock_item.quantity)) if stock_item is not None else Decimal("0")
    )
    if stock_item is None or available < requested:
        raise InsufficientStockError(
            [
                Shortage(
                    product_id=product_id,
                    product_name="",
                    sku_code="",
                    requested=requested,
                    available=available,
                )
            ]
        )

    stock_item.quantity = available - requested
    if stock_item.quantity == 0:
        await session.delete(stock_item)

    session.add(
        StockMovement(
            product_id=product_id,
            source_shelf_id=shelf_id,
            destination_shelf_id=None,
            warehouse_id=warehouse_id,
            lpn_container_id=stock_item.lpn_container_id,
            quantity=-requested,
            movement_type=StockMovementType.OUTBOUND_ORDER,
            order_id=order_id,
            created_by_user_id=user_id,
        )
    )
    return requested


async def write_off_pick_shortage(
    session: AsyncSession,
    warehouse_id: int,
    *,
    product_id: int,
    package_type: str,
    shelf_id: int,
    quantity: Decimal,
    lpn_container_id: int | None = None,
    user_id: int | None = None,
) -> Decimal:
    """Списує нестачу, виявлену на кроці відбору, корекцією залишку.

    Комірник не знайшов на полиці частину запланованого товару, тож за обліком
    його там бути не повинно: інакше наступний відбір знову піде по нього.
    Списує не більше, ніж є за обліком; повертає фактично списану кількість.
    """

    shortage: Decimal = Decimal(str(quantity))
    if shortage <= ZERO:
        return ZERO
    # Відбір цього ж кроку змінив рядок у сесії; без flush свіже читання
    # (populate_existing) затерло б його старим значенням з бази.
    await session.flush()
    conditions = [
        StockItem.warehouse_id == warehouse_id,
        StockItem.product_id == product_id,
        StockItem.package_type == package_type,
        StockItem.shelf_id == shelf_id,
    ]
    if lpn_container_id is not None:
        conditions.append(StockItem.lpn_container_id == lpn_container_id)
    stock_item: StockItem | None = await session.scalar(
        select(StockItem)
        .where(*conditions)
        .order_by(StockItem.created_at, StockItem.id)
        .limit(1)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if stock_item is None:
        return ZERO

    written_off: Decimal = min(shortage, Decimal(str(stock_item.quantity)))
    if written_off <= ZERO:
        return ZERO
    stock_item.quantity = Decimal(str(stock_item.quantity)) - written_off
    if stock_item.quantity == 0:
        await session.delete(stock_item)
    record_stock_correction(
        session,
        warehouse_id=warehouse_id,
        product_id=product_id,
        shelf_id=shelf_id,
        quantity_delta=-written_off,
        lpn_container_id=lpn_container_id,
        user_id=user_id,
    )
    return written_off


def record_stock_correction(
    session: AsyncSession,
    *,
    warehouse_id: int,
    product_id: int,
    shelf_id: int,
    quantity_delta: Decimal,
    lpn_container_id: int | None = None,
    user_id: int | None = None,
    source_shelf_id: int | None = None,
    destination_shelf_id: int | None = None,
) -> StockMovement:
    """Фіксує рух типу «корекція» у журналі руху товарів.

    Якщо явно не передані полиця-джерело чи полиця-призначення, визначає їх
    за знаком ``quantity_delta``: списання -> source_shelf_id,
    оприбуткування -> destination_shelf_id.
    """
    delta: Decimal = Decimal(str(quantity_delta))
    if delta == ZERO:
        raise ValueError("Зміна кількості під час корекції не може дорівнювати нулю")

    resolved_source: int | None = source_shelf_id
    resolved_destination: int | None = destination_shelf_id
    if resolved_source is None and resolved_destination is None:
        if delta < ZERO:
            resolved_source = shelf_id
        else:
            resolved_destination = shelf_id

    movement = StockMovement(
        product_id=product_id,
        source_shelf_id=resolved_source,
        destination_shelf_id=resolved_destination,
        warehouse_id=warehouse_id,
        lpn_container_id=lpn_container_id,
        quantity=delta,
        movement_type=StockMovementType.CORRECTION,
        order_id=None,
        created_by_user_id=user_id,
    )
    session.add(movement)
    return movement
