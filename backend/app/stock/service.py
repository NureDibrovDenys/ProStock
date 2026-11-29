
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN
from uuid import uuid4

from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.enums import StockMovementType
from app.core.units import volume_m3
from app.products.models import Product
from app.stock.models import LpnContainer, StockItem, StockMovement
from app.warehouses.models import Rack, Shelf

from collections.abc import Iterator

ZERO = Decimal("0")
QUANTITY_STEP = Decimal("0.01")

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
class IncomingItem:
    product_id: int
    quantity: Decimal
    package_type: str
    inbound_order_item_id: int | None = None 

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

async def _used_capacity(
    session: AsyncSession, warehouse_id: int, *, for_update: bool = False
) -> dict[int, tuple[Decimal, Decimal]]:
    
    from app.products.models import Product

    stmt = select(
        StockItem.shelf_id,
        StockItem.quantity,
        StockItem.product_id,
    ).where(StockItem.warehouse_id == warehouse_id)
    if for_update:
        stmt = stmt.with_for_update()
    rows = (await session.execute(stmt)).all()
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

def _get_capacity_shortage_reason(
    shelves: list[Shelf],
    used: dict[int, tuple[Decimal, Decimal]],
    unit_volume: Decimal,
    unit_weight: Decimal,
    remaining: Decimal,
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
                QUANTITY_STEP, rounding=ROUND_DOWN
            )

        if unit_weight > ZERO:
            total_by_weight += (free_weight / unit_weight).quantize(
                QUANTITY_STEP, rounding=ROUND_DOWN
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

async def place_incoming(
    session: AsyncSession,
    warehouse_id: int,
    items: list[IncomingItem],
    *,
    user_id: int | None = None,
    order_id: int | None = None,
) -> list[CapacityShortage]:
    posting = order_id is not None
    if posting and any(item.inbound_order_item_id is None for item in items):
        raise ValueError("Для проведення потрібен ID кожної позиції накладної")

    shelves = await _active_shelves(session, warehouse_id)
    used = await _used_capacity(session, warehouse_id, for_update=posting)
    products = await get_products(session, [item.product_id for item in items])

    existing = {
        (stock_item.shelf_id, stock_item.product_id, stock_item.package_type): stock_item
        for stock_item in await get_stock_items(
            session, warehouse_id, for_update=posting
        )
    }
    occupied_keys = set(existing)
    shortages: list[CapacityShortage] = []

    for item in items:
        product = products.get(item.product_id)
        if product is None:
            continue

        unit_volume = volume_m3(product.width, product.length, product.height)
        unit_weight = Decimal(str(product.weight))
        placed_by_shelf: dict[int, Decimal] = {}

        ordered_shelves = sorted(
            shelves,
            key=lambda shelf: (
                (shelf.id, item.product_id, item.package_type) not in occupied_keys,
                shelf.id,
            ),
        )

        for quantity in split_into_packages(item.quantity, product.units_per_package):
            units_per_package = product.units_per_package

        for package_quantity in split_into_packages(item.quantity, units_per_package):
            package_remaining = package_quantity

            for shelf in ordered_shelves:
                used_volume, used_weight = used.get(shelf.id, (ZERO, ZERO))
                free_volume = (
                    volume_m3(shelf.width, shelf.length, shelf.height) - used_volume
                )
                free_weight = Decimal(str(shelf.max_weight)) - used_weight

                quantity = package_remaining
                if units_per_package is None:
                    if free_volume <= ZERO or free_weight <= ZERO:
                        continue

                    by_volume = free_volume / unit_volume if unit_volume > ZERO else quantity
                    by_weight = free_weight / unit_weight if unit_weight > ZERO else quantity
                    quantity = min(quantity, by_volume, by_weight).quantize(
                        QUANTITY_STEP, rounding=ROUND_DOWN
                    )
                    if quantity <= ZERO:
                        continue
                elif (
                    unit_volume * quantity > free_volume
                    or unit_weight * quantity > free_weight
                ):
                    continue

                used[shelf.id] = (
                    used_volume + unit_volume * quantity,
                    used_weight + unit_weight * quantity,
                )
                occupied_keys.add((shelf.id, item.product_id, item.package_type))
                placed_by_shelf[shelf.id] = placed_by_shelf.get(shelf.id, ZERO) + quantity

                if posting:
                    await create_lpn_container(
                        session,
                        warehouse_id,
                        inbound_order_item_id=item.inbound_order_item_id,
                        shelf_id=shelf.id,
                        quantity=quantity,
                    )

                package_remaining -= quantity
                if package_remaining == ZERO:
                    break

            if package_remaining > ZERO:
                break

        placed = sum(placed_by_shelf.values(), ZERO)
        if placed < item.quantity:
            reason = _get_capacity_shortage_reason(
                shelves, used, unit_volume, unit_weight, item.quantity - placed
            )
            shortages.append(
                CapacityShortage(
                    product_id=item.product_id,
                    product_name=product.name,
                    sku_code=product.sku_code,
                    requested=item.quantity,
                    placed=placed,
                    reason=reason,
                )
            )

        if not posting:
            continue

        for shelf_id, quantity in placed_by_shelf.items():
            key = (shelf_id, item.product_id, item.package_type)
            stock_item = existing.get(key)

            if stock_item is None:
                stock_item = StockItem(
                    product_id=item.product_id,
                    shelf_id=shelf_id,
                    warehouse_id=warehouse_id,
                    quantity=quantity,
                    package_type=item.package_type,
                )
                session.add(stock_item)
                existing[key] = stock_item
            else:
                stock_item.quantity += quantity

            session.add(
                StockMovement(
                    product_id=item.product_id,
                    shelf_id=shelf_id,
                    warehouse_id=warehouse_id,
                    quantity=quantity,
                    movement_type=StockMovementType.INBOUND_ORDER,
                    order_id=order_id,
                    created_by_user_id=user_id,
                )
            )

    if posting and not shortages:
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
) -> LpnContainer:
    result = await session.execute(
        text(
            "SELECT nextval(CAST(pg_get_serial_sequence("
            "'public.lpn_container', 'lpn_container_id'"
            ") AS regclass))"
        )
    )
    container_id = result.scalar_one()

    container = LpnContainer(
        id=container_id,
        warehouse_id=warehouse_id,
        inbound_order_item_id=inbound_order_item_id,
        shelf_id=shelf_id,
        quantity=quantity,
        qr=f"LPN-{container_id:07d}",
    )

    session.add(container)
    await session.flush()

    return container


def split_into_packages(
    quantity: Decimal,
    units_per_package: int | None,
) -> Iterator[Decimal]:
    if units_per_package is not None and units_per_package <= 0:
        raise ValueError("Кількість одиниць в упаковці має бути додатною")

    package_capacity = (
        quantity if units_per_package is None else Decimal(units_per_package)
    )

    remaining = quantity
    while remaining > 0:
        package_quantity = min(remaining, package_capacity)
        yield package_quantity
        remaining -= package_quantity