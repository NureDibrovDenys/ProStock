
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN
from uuid import uuid4

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.enums import (
    LPN_RESERVING_STATUSES,
    LpnStatus,
    ShelfStatus,
    StockMovementType,
    UnitOfMeasure,
)
from app.core.units import volume_m3
from app.products.models import Product
from app.stock.models import LpnContainer, StockItem, StockMovement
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

async def get_available_quantities(
    session: AsyncSession,
    warehouse_id: int,
    product_ids: list[int] | None = None,
    *,
    for_update: bool = False,
) -> dict[int, Decimal]:
    
    stmt = select(
        StockItem.product_id,
        StockItem.quantity,
    ).where(StockItem.warehouse_id == warehouse_id)
    if product_ids is not None:
        if not product_ids:
            return {}
        stmt = stmt.where(StockItem.product_id.in_(product_ids))
    if for_update:
        stmt = stmt.with_for_update()

    rows = (await session.execute(stmt)).all()
    totals: dict[int, Decimal] = {}
    for product_id, quantity in rows:
        totals[product_id] = totals.get(product_id, ZERO) + Decimal(str(quantity))
    return totals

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
    movement_type: StockMovementType = StockMovementType.INBOUND_ORDER,
) -> None:
    """Додає кількість на полицю і пише рух приходу; ``existing`` - уже завантажені залишки."""

    key = (shelf_id, product_id, package_type)
    stock_item = existing.get(key)
    if stock_item is None:
        stock_item = StockItem(
            product_id=product_id,
            shelf_id=shelf_id,
            warehouse_id=warehouse_id,
            quantity=quantity,
            package_type=package_type,
        )
        session.add(stock_item)
        existing[key] = stock_item
    else:
        stock_item.quantity = Decimal(str(stock_item.quantity)) + quantity

    session.add(
        StockMovement(
            product_id=product_id,
            shelf_id=shelf_id,
            warehouse_id=warehouse_id,
            quantity=quantity,
            movement_type=movement_type,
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
    user_id: int | None = None,
    order_id: int | None = None,
    movement_type: StockMovementType = StockMovementType.INBOUND_ORDER,
) -> None:
    """Зараховує одну партію на полицю: так завершується крок розміщення LPN."""

    stock_item = await session.scalar(
        select(StockItem)
        .where(
            StockItem.shelf_id == shelf_id,
            StockItem.product_id == product_id,
            StockItem.package_type == package_type,
        )
        .with_for_update()
    )
    existing = {} if stock_item is None else {(shelf_id, product_id, package_type): stock_item}
    _put_on_shelf(
        session,
        existing,
        warehouse_id,
        product_id=product_id,
        package_type=package_type,
        shelf_id=shelf_id,
        quantity=quantity,
        user_id=user_id,
        order_id=order_id,
        movement_type=movement_type,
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
        for item in await get_stock_items(session, warehouse_id, for_update=True)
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

    stock_items.sort(key=lambda item: (item.product_id, item.shelf_id, item.id))
    by_product: dict[int, list[StockItem]] = {}
    for stock_item in stock_items:
        by_product.setdefault(stock_item.product_id, []).append(stock_item)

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
            available = Decimal(str(stock_item.quantity))
            if available <= 0:
                continue
            take = min(available, remaining)

            session.add(
                StockMovement(
                    product_id=product_id,
                    shelf_id=stock_item.shelf_id,
                    warehouse_id=warehouse_id,
                    quantity=-take,
                    movement_type=StockMovementType.OUTBOUND_ORDER,
                    order_id=order_id,
                    created_by_user_id=user_id,
                )
            )

            new_quantity = available - take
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


class MoveStockError(StockError):
    """Помилка переміщення товару між полицями (404 / 409 / 422)."""

    def __init__(self, detail: str, status_code: int = 409):
        self.detail = detail
        self.status_code = status_code
        super().__init__(detail)


@dataclass(frozen=True)
class MoveResult:
    from_shelf_id: int
    from_shelf_code: str
    to_shelf_id: int
    to_shelf_code: str
    to_rack_code: str
    to_shelf_qr: str
    product_id: int
    product_name: str
    quantity: Decimal
    lpn_container_id: int | None = None


async def move_stock(
    session: AsyncSession,
    *,
    user_id: int,
    to_shelf_qr: str,
    warehouse_id: int | None = None,
    lpn_container_id: int | None = None,
    from_shelf_id: int | None = None,
    product_id: int | None = None,
    package_type: str | None = None,
    quantity: Decimal | None = None,
) -> MoveResult:
    """Переміщує LPN-контейнер або кількість товару з однієї полиці на іншу."""

    from app.orders.models import InboundOrderItem

    container: LpnContainer | None = None
    if lpn_container_id is not None:
        container = await session.scalar(
            select(LpnContainer)
            .where(LpnContainer.id == lpn_container_id)
            .with_for_update()
        )
        if container is None:
            raise MoveStockError("LPN-контейнер не знайдено", status_code=404)
        if warehouse_id is not None and container.warehouse_id != warehouse_id:
            raise MoveStockError("LPN-контейнер належить іншому складу", status_code=403)
        if container.status != LpnStatus.STORED or container.shelf_id is None:
            raise MoveStockError(
                "Можна переміщувати лише розміщений (stored) LPN-контейнер",
                status_code=409,
            )
        if container.inbound_order_item_id is None or container.quantity is None:
            raise MoveStockError(
                "LPN-контейнер не містить інформації про товар або кількість",
                status_code=409,
            )
        order_item = await session.get(InboundOrderItem, container.inbound_order_item_id)
        if order_item is None:
            raise MoveStockError("Позицію накладної для LPN не знайдено", status_code=404)
        warehouse_id = container.warehouse_id
        from_shelf_id = container.shelf_id
        product_id = order_item.product_id
        package_type = order_item.package_type
        quantity = Decimal(str(container.quantity))

    assert from_shelf_id is not None
    assert product_id is not None
    assert package_type is not None
    assert quantity is not None

    from_row = (
        await session.execute(
            select(Shelf, Rack)
            .join(Rack, Shelf.rack_id == Rack.id)
            .where(Shelf.id == from_shelf_id)
        )
    ).first()
    if from_row is None:
        raise MoveStockError("Вихідну полицю не знайдено", status_code=404)
    from_shelf, from_rack = from_row

    if warehouse_id is not None and from_rack.warehouse_id != warehouse_id:
        raise MoveStockError("Вихідна полиця належить іншому складу", status_code=403)
    target_warehouse_id = from_rack.warehouse_id

    to_row = (
        await session.execute(
            select(Shelf, Rack)
            .join(Rack, Shelf.rack_id == Rack.id)
            .where(
                Rack.warehouse_id == target_warehouse_id,
                Shelf.qr == to_shelf_qr.strip(),
            )
        )
    ).first()
    if to_row is None:
        raise MoveStockError(
            f"Цільову полицю з QR '{to_shelf_qr}' не знайдено на складі",
            status_code=404,
        )
    to_shelf, to_rack = to_row

    if to_shelf.id == from_shelf.id:
        raise MoveStockError("Товар вже знаходиться на цій полиці", status_code=422)
    if to_shelf.status != ShelfStatus.ACTIVE:
        raise MoveStockError(
            f"Полиця {to_rack.code} · {to_shelf.code} не активна",
            status_code=409,
        )

    stock_item = await session.scalar(
        select(StockItem)
        .where(
            StockItem.shelf_id == from_shelf.id,
            StockItem.product_id == product_id,
            StockItem.package_type == package_type,
        )
        .with_for_update()
    )
    if stock_item is None or Decimal(str(stock_item.quantity)) < quantity:
        available = Decimal(str(stock_item.quantity)) if stock_item else ZERO
        raise MoveStockError(
            f"Недостатньо залишку на полиці {from_shelf.code}: доступно {available}, потрібно {quantity}",
            status_code=409,
        )

    product = await session.get(Product, product_id)
    if product is None:
        raise MoveStockError("Товар не знайдено", status_code=404)

    if not _fits_dimensions(product, to_shelf):
        raise MoveStockError(
            f"Габарити товару перевищують розміри полиці {to_rack.code} · {to_shelf.code}",
            status_code=409,
        )

    used_map = await _used_capacity(session, target_warehouse_id, for_update=True)
    used_vol, used_weight = used_map.get(to_shelf.id, (ZERO, ZERO))
    add_vol = volume_m3(product.width, product.length, product.height) * quantity
    add_weight = Decimal(str(product.weight)) * quantity
    shelf_vol = volume_m3(to_shelf.width, to_shelf.length, to_shelf.height)
    max_weight = Decimal(str(to_shelf.max_weight))

    if used_vol + add_vol > shelf_vol:
        raise MoveStockError(
            f"Недостатньо об'єму на полиці {to_rack.code} · {to_shelf.code}",
            status_code=409,
        )
    if used_weight + add_weight > max_weight:
        raise MoveStockError(
            f"Перевищено максимальну вагу полиці {to_rack.code} · {to_shelf.code}",
            status_code=409,
        )

    remaining = Decimal(str(stock_item.quantity)) - quantity
    if remaining <= 0:
        await session.delete(stock_item)
    else:
        stock_item.quantity = remaining

    session.add(
        StockMovement(
            product_id=product_id,
            shelf_id=from_shelf.id,
            warehouse_id=target_warehouse_id,
            quantity=-quantity,
            movement_type=StockMovementType.MANUAL,
            created_by_user_id=user_id,
        )
    )

    await store_on_shelf(
        session,
        target_warehouse_id,
        product_id=product_id,
        package_type=package_type,
        shelf_id=to_shelf.id,
        quantity=quantity,
        user_id=user_id,
        movement_type=StockMovementType.MANUAL,
    )

    if container is not None:
        container.shelf_id = to_shelf.id

    await session.commit()

    return MoveResult(
        from_shelf_id=from_shelf.id,
        from_shelf_code=from_shelf.code,
        to_shelf_id=to_shelf.id,
        to_shelf_code=to_shelf.code,
        to_rack_code=to_rack.code,
        to_shelf_qr=to_shelf.qr,
        product_id=product_id,
        product_name=product.name,
        quantity=quantity,
        lpn_container_id=container.id if container is not None else None,
    )