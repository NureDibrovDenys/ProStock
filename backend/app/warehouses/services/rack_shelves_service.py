"""
Синхронізація полиць стелажа з його параметрами на мапі складу.

Стелаж на мапі задає шаблон полиці: довжина і глибина як у стелажа, висота - його висота,
поділена на кількість полиць, вантажопідйомність - shelf_max_weight. Під час збереження мапи:

- бракує полиць до shelves_count - створюються нові за шаблоном;
- полиць більше - видаляються зайві порожні (з товаром - відмова);
- змінився шаблон - оновлюються лише ті поля полиць, що досі дорівнюють старому шаблону,
  тож полиці, відредаговані вручну на сторінці стелажа, зберігають свої розміри.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.warehouses.models import Rack, Shelf, shelf_code_order

_CENTS = Decimal("0.01")
_FIELDS = ("width", "length", "height", "max_weight")


@dataclass(frozen=True)
class ShelfTemplate:
    width: Decimal
    length: Decimal
    height: Decimal
    max_weight: Decimal

    @classmethod
    def of(cls, rack: Rack) -> ShelfTemplate:
        height = Decimal(str(rack.height))
        if rack.shelves_count:
            height = (height / rack.shelves_count).quantize(_CENTS, rounding=ROUND_DOWN)
        return cls(
            width=Decimal(str(rack.width)),
            length=Decimal(str(rack.length)),
            height=height,
            max_weight=Decimal(str(rack.shelf_max_weight)),
        )


class ShelvesWithStockRemoved(Exception):
    """Кількість полиць зменшили, а порожніх полиць для видалення не вистачає."""

    def __init__(self, rack_codes: list[str]):
        self.rack_codes = rack_codes
        super().__init__(
            "Не можна зменшити кількість полиць у стелажах "
            f"{', '.join(rack_codes)}: на полицях лежить товар. "
            "Спершу відвантажте або перемістіть його."
        )


def _apply_template(shelves: list[Shelf], old: ShelfTemplate, new: ShelfTemplate) -> None:
    for field in _FIELDS:
        old_value, new_value = getattr(old, field), getattr(new, field)
        if old_value == new_value:
            continue
        for shelf in shelves:
            if Decimal(str(getattr(shelf, field))) == old_value:
                setattr(shelf, field, new_value)


async def _shelves_with_stock(session: AsyncSession, shelf_ids: list[int]) -> set[int]:
    from app.stock.models import StockItem

    if not shelf_ids:
        return set()
    rows = await session.scalars(
        select(StockItem.shelf_id).where(StockItem.shelf_id.in_(shelf_ids)).distinct()
    )
    return set(rows.all())


async def sync_rack_shelves(
    session: AsyncSession,
    warehouse_id: int,
    racks: list[Rack],
    previous: dict[int, ShelfTemplate],
) -> None:
    """
    Приводить полиці стелажів до їхніх параметрів на мапі.

    previous - шаблони стелажів до збереження (за rack_id); у нових стелажів шаблону немає.
    Полиці стелажів мають бути завантажені заздалегідь (selectinload).
    """
    # Без autoflush нові стелажі лишаються pending, і їхня (порожня) колекція полиць
    # не намагається довантажитися ліниво - в async-сесії це впало б
    with session.no_autoflush:
        await _sync(session, warehouse_id, racks, previous)


async def _sync(
    session: AsyncSession,
    warehouse_id: int,
    racks: list[Rack],
    previous: dict[int, ShelfTemplate],
) -> None:
    shrinking = [rack for rack in racks if len(rack.shelves) > rack.shelves_count]
    stocked = await _shelves_with_stock(
        session, [shelf.id for rack in shrinking for shelf in rack.shelves]
    )
    growing = any(len(rack.shelves) < rack.shelves_count for rack in racks)
    taken_qrs = set((await session.scalars(select(Shelf.qr))).all()) if growing else set()

    blocked: list[str] = []
    for rack in racks:
        template = ShelfTemplate.of(rack)
        old = previous.get(rack.id) if rack.id is not None else None
        if old is not None:
            _apply_template(list(rack.shelves), old, template)

        extra = len(rack.shelves) - rack.shelves_count
        if extra > 0:
            removable = sorted(
                (s for s in rack.shelves if s.id not in stocked and not s.is_occupied),
                key=shelf_code_order,
                reverse=True,
            )
            if len(removable) < extra:
                blocked.append(rack.code)
                continue
            for shelf in removable[:extra]:
                rack.shelves.remove(shelf)  # delete-orphan видалить запис
        elif extra < 0:
            codes = {shelf.code for shelf in rack.shelves}
            number = 0
            for _ in range(-extra):
                number += 1
                while str(number) in codes:
                    number += 1
                code = str(number)
                codes.add(code)
                qr = _free_qr(taken_qrs, warehouse_id, rack.code, code)
                taken_qrs.add(qr)
                rack.shelves.append(
                    Shelf(
                        code=code,
                        qr=qr,
                        width=template.width,
                        length=template.length,
                        height=template.height,
                        max_weight=template.max_weight,
                    )
                )

    if blocked:
        raise ShelvesWithStockRemoved(sorted(blocked))


def _free_qr(taken: set[str], warehouse_id: int, rack_code: str, shelf_code: str) -> str:
    # Формат як у ручному створенні полиці; QR унікальний глобально, а коди стелажів -
    # ні, тож при збігу (той самий код стелажа на іншому складі) додаємо склад і лічильник
    qr = f"R{rack_code}-{shelf_code}"
    if qr not in taken:
        return qr
    qr = f"W{warehouse_id}-R{rack_code}-{shelf_code}"
    suffix = 2
    candidate = qr
    while candidate in taken:
        candidate = f"{qr}-{suffix}"
        suffix += 1
    return candidate
