"""Рекомендація полиць (юніт-тести без БД).

Перевіряємо завдання:
1. place_incoming перевіряє габарити, вільний об'єм, вантажопідйомність і статус
   полиці та обирає найкращий придатний варіант;
2. пробний план (placements) і фактичне розміщення рахує одна й та сама логіка;
   проведення накладної повертає фактичні полиці.
"""
from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

import app.users.models  # noqa: F401  (реєстрація User для mapper-ів SQLAlchemy)
from app.core.enums import LpnStatus, OrderStatus, ShelfStatus
from app.stock import service
from app.orders import posting


def create_product(
    product_id=1,
    width="1",
    length="1",
    height="1",
    weight="10",
    units_per_package=None,
    unit_of_measure="kg",
):
    return SimpleNamespace(
        id=product_id,
        name=f"Product {product_id}",
        sku_code=f"SKU-{product_id}",
        width=Decimal(width),
        length=Decimal(length),
        height=Decimal(height),
        weight=Decimal(weight),
        units_per_package=units_per_package,
        unit_of_measure=unit_of_measure,
    )

def create_shelf(shelf_id, width="2", length="2", height="2", max_weight="100",
                 status=ShelfStatus.ACTIVE, rack_code="A"):
    return SimpleNamespace(
        id=shelf_id,
        code=f"{rack_code}-{shelf_id}",
        rack=SimpleNamespace(code=rack_code),
        width=Decimal(width),
        length=Decimal(length),
        height=Decimal(height),
        max_weight=Decimal(max_weight),
        status=status,
    )


async def run_placement(monkeypatch, shelves, products, items, used=None,
                        existing=None, with_plan=True):
    """Запускає place_incoming на підміненій БД.

    Повертає (shortages, plan, movements, stock_items), де
    plan - список ShelfPlacement, movements - створені рухи (те, що реально
    записується під час проведення).
    """
    session = Mock()
    session.flush = AsyncMock()
    created_items: list = []
    session.add = Mock(side_effect=created_items.append)

    # Статус полиці фільтрується всередині _active_shelves, тож підміняємо
    # SQL-вибірку, але залишаємо реальний фільтр за статусом.
    async def active_shelves(_session, _warehouse_id):
        return [s for s in shelves if s.status == ShelfStatus.ACTIVE]

    monkeypatch.setattr(service, "_active_shelves", active_shelves)
    monkeypatch.setattr(service, "_used_capacity", AsyncMock(return_value=dict(used or {})))
    monkeypatch.setattr(service, "get_products", AsyncMock(return_value={p.id: p for p in products}))
    monkeypatch.setattr(service, "get_stock_items", AsyncMock(return_value=list(existing or [])))
    monkeypatch.setattr(service, "StockItem", Mock(side_effect=lambda **kw: SimpleNamespace(**kw)))
    monkeypatch.setattr(service, "StockMovement", Mock(side_effect=lambda **kw: SimpleNamespace(**kw)))

    plan: list = []
    shortages = await service.place_incoming(
        session, 1, items, user_id=7, order_id=99,
        placements=plan if with_plan else None,
    )
    movements = [o for o in created_items if hasattr(o, "movement_type")]
    stock_items = [o for o in created_items if not hasattr(o, "movement_type")]
    return shortages, plan, movements, stock_items


def qty(value) -> Decimal:
    return Decimal(str(value))


# ---------------------------------------------------------------------------
# 1. Габарити
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "dims, expected",
    [
        (("2", "2", "2"), True),     # рівно по габаритах полиці
        (("1.99", "2", "2"), True),
        (("2.01", "2", "2"), False),
        (("2", "2.01", "2"), False),
        (("2", "2", "2.01"), False),
    ],
)
def test_dimensions_boundaries(dims, expected):
    product = create_product(width=dims[0], length=dims[1], height=dims[2])
    assert service._fits_dimensions(product, create_shelf(1)) is expected


@pytest.mark.asyncio
async def test_tall_product_skips_big_volume_shelf_with_low_height(monkeypatch):
    """Великий об'єм полиці не рятує: висота товару більша за висоту полиці."""
    product = create_product(width="1", length="1", height="3", weight="1")
    wide_low = create_shelf(1, width="10", length="10", height="2")   # 200 м³
    narrow_high = create_shelf(2, width="1", length="1", height="3")  # 3 м³

    shortages, plan, _, _ = await run_placement(
        monkeypatch, [wide_low, narrow_high], [product], [(1, Decimal("1"), "box")]
    )

    assert shortages == []
    assert [p.shelf_id for p in plan] == [2]


@pytest.mark.asyncio
async def test_no_shelf_fits_dimensions_gives_reason_and_empty_plan(monkeypatch):
    product = create_product(width="5")

    shortages, plan, movements, _ = await run_placement(
        monkeypatch, [create_shelf(1), create_shelf(2)], [product], [(1, Decimal("3"), "box")]
    )

    assert plan == []
    assert movements == []
    assert len(shortages) == 1
    assert shortages[0].placed == Decimal("0")
    assert shortages[0].unplaced == Decimal("3")
    assert "габарити" in shortages[0].reason


# ---------------------------------------------------------------------------
# 1. Вільний об'єм
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_free_volume_limits_quantity_on_shelf(monkeypatch):
    product = create_product(weight="1")                 # 1 м³
    shelf = create_shelf(1, width="2", length="2", height="2")  # 8 м³

    shortages, plan, _, _ = await run_placement(
        monkeypatch, [shelf], [product], [(1, Decimal("20"), "box")]
    )

    assert [p.quantity for p in plan] == [Decimal("8")]
    assert shortages[0].placed == Decimal("8")
    assert shortages[0].unplaced == Decimal("12")
    assert "об'єм" in shortages[0].reason


@pytest.mark.asyncio
async def test_used_volume_is_subtracted(monkeypatch):
    product = create_product(weight="1")
    shelf = create_shelf(1)  # 8 м³, зайнято 5

    _, plan, _, _ = await run_placement(
        monkeypatch, [shelf], [product], [(1, Decimal("10"), "box")],
        used={1: (Decimal("5"), Decimal("5"))},
    )

    assert [p.quantity for p in plan] == [Decimal("3")]


@pytest.mark.asyncio
async def test_full_shelf_is_skipped(monkeypatch):
    product = create_product(weight="1")
    full, free = create_shelf(1), create_shelf(2)

    shortages, plan, _, _ = await run_placement(
        monkeypatch, [full, free], [product], [(1, Decimal("2"), "box")],
        used={1: (Decimal("8"), Decimal("8"))},
    )

    assert shortages == []
    assert [(p.shelf_id, p.quantity) for p in plan] == [(2, Decimal("2"))]


# ---------------------------------------------------------------------------
# 1. Вантажопідйомність
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_weight_limit_caps_quantity(monkeypatch):
    product = create_product(weight="30")              # по об'єму влізло б 8
    shelf = create_shelf(1, max_weight="100")          # по вазі лише 3

    shortages, plan, _, _ = await run_placement(
        monkeypatch, [shelf], [product], [(1, Decimal("5"), "box")]
    )

    # Ваговий товар: 100 / 30 = 3,33 (крок кількості 0,01), а не 8 за об'ємом
    assert [p.quantity for p in plan] == [Decimal("3.33")]
    assert shortages[0].unplaced == Decimal("1.67")
    assert "вантажопідйомності" in shortages[0].reason


@pytest.mark.asyncio
async def test_weight_limit_caps_countable_quantity_to_whole_units(monkeypatch):
    product = create_product(weight="30", unit_of_measure="pcs")
    shelf = create_shelf(1, max_weight="100")

    shortages, plan, _, _ = await run_placement(
        monkeypatch, [shelf], [product], [(1, Decimal("5"), "box")]
    )

    # 100 кг / 30 кг = 3,33 - але штуки не діляться: на полицю лягає 3 шт.
    assert [p.quantity for p in plan] == [Decimal("3")]
    assert shortages[0].unplaced == Decimal("2")
    assert "вантажопідйомності" in shortages[0].reason


@pytest.mark.asyncio
async def test_countable_quantity_is_split_between_shelves_in_whole_units(monkeypatch):
    product = create_product(weight="30", unit_of_measure="pcs")
    shelves = [create_shelf(1, max_weight="100"), create_shelf(2, max_weight="100")]

    shortages, plan, _, _ = await run_placement(
        monkeypatch, shelves, [product], [(1, Decimal("6"), "box")]
    )

    assert sorted(p.quantity for p in plan) == [Decimal("3"), Decimal("3")]
    assert shortages == []


@pytest.mark.asyncio
async def test_countable_remainder_that_fits_is_placed_as_is(monkeypatch):
    # Дробову кількість штук у накладній не губимо: якщо вона влазить, кладемо всю.
    product = create_product(weight="1", unit_of_measure="pcs")
    shelf = create_shelf(1, max_weight="100")

    shortages, plan, _, _ = await run_placement(
        monkeypatch, [shelf], [product], [(1, Decimal("2.5"), "box")]
    )

    assert [p.quantity for p in plan] == [Decimal("2.5")]
    assert shortages == []


@pytest.mark.parametrize(
    ("unit", "expected"),
    [("pcs", "1"), ("box", "1"), ("pallet", "1"), ("kg", "0.01"), ("pound", "0.01"), ("other", "0.01")],
)
def test_quantity_step_depends_on_unit_of_measure(unit, expected):
    assert service.quantity_step(create_product(unit_of_measure=unit)) == Decimal(expected)


@pytest.mark.asyncio
async def test_used_weight_is_subtracted(monkeypatch):
    product = create_product(weight="10")
    shelf = create_shelf(1, max_weight="100")

    _, plan, _, _ = await run_placement(
        monkeypatch, [shelf], [product], [(1, Decimal("10"), "box")],
        used={1: (Decimal("1"), Decimal("85"))},
    )

    assert [p.quantity for p in plan] == [Decimal("1.50")]   # (100 - 85) / 10


@pytest.mark.asyncio
async def test_shelf_without_weight_reserve_is_skipped(monkeypatch):
    product = create_product(weight="10")
    overloaded, ok = create_shelf(1, max_weight="50"), create_shelf(2, max_weight="50")

    _, plan, _, _ = await run_placement(
        monkeypatch, [overloaded, ok], [product], [(1, Decimal("2"), "box")],
        used={1: (Decimal("1"), Decimal("50"))},
    )

    assert [p.shelf_id for p in plan] == [2]


@pytest.mark.asyncio
async def test_volume_and_weight_shortage_reason(monkeypatch):
    product = create_product(weight="60")
    shelf = create_shelf(1, width="1", length="1", height="1", max_weight="100")

    shortages, _, _, _ = await run_placement(
        monkeypatch, [shelf], [product], [(1, Decimal("5"), "box")]
    )

    assert shortages[0].reason == "недостатньо вільного об'єму та вантажопідйомності полиць"


# ---------------------------------------------------------------------------
# 1. Статус полиці
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_inactive_shelf_is_never_recommended(monkeypatch):
    product = create_product(weight="1")
    inactive = create_shelf(1, status=ShelfStatus.INACTIVE)   # id менший - був би першим
    active = create_shelf(2)

    shortages, plan, _, _ = await run_placement(
        monkeypatch, [inactive, active], [product], [(1, Decimal("2"), "box")]
    )

    assert shortages == []
    assert {p.shelf_id for p in plan} == {2}


@pytest.mark.asyncio
async def test_only_inactive_shelves_means_no_active_shelf_reason(monkeypatch):
    product = create_product()

    shortages, plan, _, _ = await run_placement(
        monkeypatch, [create_shelf(1, status=ShelfStatus.INACTIVE)], [product],
        [(1, Decimal("1"), "box")],
    )

    assert plan == []
    assert "активної полиці" in shortages[0].reason


@pytest.mark.asyncio
async def test_active_shelves_query_filters_by_status():
    """_active_shelves лишає тільки ACTIVE (SQL-вибірку підміняємо результатом)."""
    shelves = [
        create_shelf(1, status=ShelfStatus.INACTIVE),
        create_shelf(2, status=ShelfStatus.ACTIVE),
        create_shelf(3, status=ShelfStatus.OCCUPIED),
    ]
    session = Mock()
    session.scalars = AsyncMock(return_value=Mock(all=Mock(return_value=shelves)))

    result = await service._active_shelves(session, 1)

    assert [s.id for s in result] == [2]


# ---------------------------------------------------------------------------
# 1. «Найкращий» варіант
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_best_fit_prefers_tightest_suitable_shelf(monkeypatch):
    product = create_product(weight="1")
    big, medium, small = (
        create_shelf(1, width="4"),   # 16 м³
        create_shelf(2, width="3"),   # 12 м³
        create_shelf(3, width="2"),   # 8 м³
    )

    _, plan, _, _ = await run_placement(
        monkeypatch, [big, medium, small], [product], [(1, Decimal("1"), "box")]
    )

    assert [p.shelf_id for p in plan] == [3]


@pytest.mark.asyncio
async def test_best_fit_uses_free_volume_not_total_volume(monkeypatch):
    """Велика, але частково зайнята полиця «тісніша» за порожню меншу."""
    product = create_product(weight="1")
    big_but_busy = create_shelf(1, width="4")        # 16 м³, вільно 4
    small_empty = create_shelf(2, width="2")         # 8 м³, вільно 8

    _, plan, _, _ = await run_placement(
        monkeypatch, [big_but_busy, small_empty], [product], [(1, Decimal("1"), "box")],
        used={1: (Decimal("12"), Decimal("12"))},
    )

    assert [p.shelf_id for p in plan] == [1]


@pytest.mark.asyncio
async def test_equal_candidates_are_ordered_by_shelf_id(monkeypatch):
    product = create_product(weight="1")
    shelves = [create_shelf(5), create_shelf(2), create_shelf(9)]

    _, plan, _, _ = await run_placement(
        monkeypatch, shelves, [product], [(1, Decimal("1"), "box")]
    )

    assert [p.shelf_id for p in plan] == [2]


@pytest.mark.asyncio
async def test_overflow_goes_to_next_best_shelf(monkeypatch):
    product = create_product(weight="1")
    first, second = create_shelf(1, width="1"), create_shelf(2, width="2")  # 4 м³ і 8 м³

    shortages, plan, _, _ = await run_placement(
        monkeypatch, [second, first], [product], [(1, Decimal("10"), "box")]
    )

    assert shortages == []
    assert [(p.shelf_id, p.quantity) for p in plan] == [(1, Decimal("4")), (2, Decimal("6"))]


@pytest.mark.asyncio
async def test_larger_items_are_placed_first(monkeypatch):
    """Спершу найбільший товар: він займає єдину придатну полицю, дрібний - решту."""
    small = create_product(1, weight="1")
    large = create_product(2, width="2", length="2", height="2", weight="1")
    tight, roomy = create_shelf(1, width="2"), create_shelf(2, width="4")

    shortages, plan, _, _ = await run_placement(
        monkeypatch, [tight, roomy], [small, large],
        [(1, Decimal("1"), "box"), (2, Decimal("1"), "box")],
    )

    assert shortages == []
    assert [p.product_id for p in plan] == [2, 1]
    assert plan[0].shelf_id == 1


@pytest.mark.asyncio
async def test_fractional_quantity_is_rounded_down_to_step(monkeypatch):
    product = create_product(weight="1")
    shelf = create_shelf(1, width="1", length="1", height="1", max_weight="100")  # 1 м³

    _, plan, _, _ = await run_placement(
        monkeypatch, [shelf], [product], [(1, Decimal("0.555"), "box")]
    )

    assert plan[0].quantity == Decimal("0.55")


# ---------------------------------------------------------------------------
# 1. Інваріанти: нічого не перевищуємо
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "product_kwargs, shelf_specs, quantity",
    [
        (dict(width="0.5", length="0.5", height="0.2", weight="10"),
         [dict(width="2", length="1", height="1", max_weight="500"),
          dict(width="2", length="1", height="1", max_weight="500")], "70"),
        (dict(width="0.7", length="0.4", height="0.3", weight="12.5"),
         [dict(width="1", length="1", height="1", max_weight="40"),
          dict(width="3", length="1", height="1", max_weight="60"),
          dict(width="0.5", length="1", height="1", max_weight="999")], "25"),
        (dict(width="1", length="1", height="1", weight="3.3"),
         [dict(width="1.5", length="1.5", height="1.5", max_weight="10")], "9"),
    ],
)
@pytest.mark.asyncio
async def test_plan_never_exceeds_shelf_capacity(monkeypatch, product_kwargs, shelf_specs, quantity):
    product = create_product(**product_kwargs)
    shelves = [create_shelf(i + 1, **spec) for i, spec in enumerate(shelf_specs)]

    shortages, plan, _, _ = await run_placement(
        monkeypatch, shelves, [product], [(1, Decimal(quantity), "box")]
    )

    unit_volume = product.width * product.length * product.height
    by_id = {s.id: s for s in shelves}
    per_shelf: dict[int, Decimal] = {}
    for p in plan:
        per_shelf[p.shelf_id] = per_shelf.get(p.shelf_id, Decimal("0")) + p.quantity
    for shelf_id, placed in per_shelf.items():
        shelf = by_id[shelf_id]
        assert placed * unit_volume <= shelf.width * shelf.length * shelf.height
        assert placed * product.weight <= shelf.max_weight
        assert service._fits_dimensions(product, shelf)

    total = sum(per_shelf.values(), Decimal("0"))
    unplaced = sum((s.unplaced for s in shortages), Decimal("0"))
    assert total + unplaced == Decimal(quantity)


# ---------------------------------------------------------------------------
# 2. План = фактичне розміщення (той самий алгоритм)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_plan_items_describe_shelf_and_rack(monkeypatch):
    product = create_product(weight="1")
    shelf = create_shelf(4, rack_code="R7")

    _, plan, _, _ = await run_placement(
        monkeypatch, [shelf], [product], [(1, Decimal("2"), "pallet")]
    )

    assert len(plan) == 1
    item = plan[0]
    assert (item.product_id, item.package_type) == (1, "pallet")
    assert (item.shelf_id, item.shelf_code, item.rack_code) == (4, "R7-4", "R7")
    assert item.quantity == Decimal("2")


@pytest.mark.asyncio
async def test_plan_equals_recorded_movements(monkeypatch):
    """Кожен елемент плану має рівно один відповідний StockMovement (і навпаки)."""
    product = create_product(weight="1")
    shelves = [create_shelf(1, width="1"), create_shelf(2, width="2")]

    _, plan, movements, stock_items = await run_placement(
        monkeypatch, shelves, [product], [(1, Decimal("9"), "box")]
    )

    assert [(p.shelf_id, p.quantity) for p in plan] == [(m.destination_shelf_id, m.quantity) for m in movements]
    assert all(m.source_shelf_id is None for m in movements)
    assert [(p.shelf_id, p.quantity) for p in plan] == [(i.shelf_id, i.quantity) for i in stock_items]
    assert all(m.order_id == 99 and m.created_by_user_id == 7 for m in movements)


@pytest.mark.asyncio
async def test_plan_does_not_depend_on_collecting_placements(monkeypatch):
    """Параметр placements лише збирає результат і не впливає на рішення."""
    product = create_product(weight="3")
    shelves = [create_shelf(1, width="1", max_weight="20"), create_shelf(2, max_weight="50")]
    items = [(1, Decimal("30"), "box")]

    with_plan = await run_placement(monkeypatch, shelves, [product], items, with_plan=True)
    without_plan = await run_placement(monkeypatch, shelves, [product], items, with_plan=False)

    assert [(m.destination_shelf_id, m.quantity) for m in with_plan[2]] == [
        (m.destination_shelf_id, m.quantity) for m in without_plan[2]
    ]
    assert with_plan[0] == without_plan[0]
    assert without_plan[1] == []


@pytest.mark.asyncio
async def test_repeated_planning_is_deterministic(monkeypatch):
    product = create_product(weight="2")
    shelves = [create_shelf(i, width=str(i)) for i in (3, 1, 2)]
    items = [(1, Decimal("17"), "box")]

    first = (await run_placement(monkeypatch, shelves, [product], items))[1]
    second = (await run_placement(monkeypatch, shelves, [product], items))[1]

    assert first == second


@pytest.mark.asyncio
async def test_package_types_are_planned_separately(monkeypatch):
    product = create_product(weight="1")

    _, plan, _, _ = await run_placement(
        monkeypatch, [create_shelf(1)], [product],
        [(1, Decimal("2"), "box"), (1, Decimal("3"), "pallet")],
    )

    assert sorted((p.package_type, p.quantity) for p in plan) == [("box", Decimal("2")), ("pallet", Decimal("3"))]


@pytest.mark.asyncio
async def test_existing_stock_item_is_incremented_not_duplicated(monkeypatch):
    product = create_product(weight="1")
    # Залишок без LPN (внесений до появи контейнерів) - лише такі доповнюються, а не дублюються
    existing = SimpleNamespace(
        shelf_id=1, product_id=1, package_type="box", quantity=Decimal("4"), lpn_container_id=None
    )

    _, plan, _, new_items = await run_placement(
        monkeypatch, [create_shelf(1)], [product], [(1, Decimal("3"), "box")],
        used={1: (Decimal("4"), Decimal("4"))}, existing=[existing],
    )

    assert new_items == []
    assert existing.quantity == Decimal("7")
    assert [p.quantity for p in plan] == [Decimal("3")]   # у плані тільки нова частина


@pytest.mark.asyncio
async def test_partial_plan_matches_shortage(monkeypatch):
    product = create_product(weight="1")

    shortages, plan, _, _ = await run_placement(
        monkeypatch, [create_shelf(1)], [product], [(1, Decimal("11"), "box")]
    )

    assert sum(p.quantity for p in plan) == shortages[0].placed == Decimal("8")
    assert shortages[0].requested == Decimal("11")


# ---------------------------------------------------------------------------
# 2. Проведення накладної використовує той самий алгоритм
# ---------------------------------------------------------------------------

def make_order(status=OrderStatus.DRAFT, items=None):
    items = items if items is not None else [
        SimpleNamespace(id=10, product_id=1, quantity=Decimal("5"), package_type="box"),
    ]
    return SimpleNamespace(
        id=1, invoice_number="INV-1", warehouse_id=3, order_status=status, items=items,
    )


def patch_posting(monkeypatch, *, shortages=None, plan=None, status=OrderStatus.DRAFT):
    monkeypatch.setattr(posting, "_lock_order_status", AsyncMock(return_value=status))

    async def fake_plan(session, warehouse_id, items, *, lock=False):
        return list(plan or []), list(shortages or [])

    place = AsyncMock(side_effect=fake_plan)
    monkeypatch.setattr(posting.stock_service, "plan_incoming", place)
    create_lpn = AsyncMock()
    monkeypatch.setattr(posting.stock_service, "create_lpn_container", create_lpn)
    # запис у журнал перевіряють інтеграційні тести; тут сесія — мок
    monkeypatch.setattr(posting, "create_audit_log", AsyncMock())
    return place, create_lpn


def shelf_placement(shelf_id, quantity, product_id=1, package_type="box"):
    return service.ShelfPlacement(
        product_id=product_id, package_type=package_type, shelf_id=shelf_id,
        shelf_code=f"A-{shelf_id}", rack_code="A", quantity=Decimal(quantity),
    )


@pytest.mark.asyncio
async def test_posting_reserves_plan_with_planned_lpns(monkeypatch):
    """Проведення лише планує й резервує: товар на полицю ставить комірник."""
    plan = [shelf_placement(1, "3"), shelf_placement(2, "2")]
    place, create_lpn = patch_posting(monkeypatch, plan=plan)
    session = Mock(commit=AsyncMock())
    order, result = make_order(), []

    posted = await posting.post_inbound_order(session, order, user_id=5, placements=result)

    place.assert_awaited_once()
    args, kwargs = place.await_args
    assert args[1] == 3 and args[2] == [(1, Decimal("5"), "box")]
    assert kwargs["lock"] is True
    assert result == plan
    assert posted.order_status == OrderStatus.IN_PROGRESS
    session.commit.assert_awaited_once()
    # по одному запланованому LPN-контейнеру на кожну полицю плану
    assert [
        (c.kwargs["shelf_id"], c.kwargs["quantity"], c.kwargs["status"])
        for c in create_lpn.await_args_list
    ] == [
        (1, Decimal("3"), LpnStatus.PLANNED), (2, Decimal("2"), LpnStatus.PLANNED),
    ]


@pytest.mark.asyncio
async def test_posting_without_capacity_changes_nothing(monkeypatch):
    shortage = service.CapacityShortage(
        product_id=1, product_name="P", sku_code="S", requested=Decimal("5"),
        placed=Decimal("2"), reason="недостатньо вільного об'єму на полицях",
    )
    _, create_lpn = patch_posting(monkeypatch, shortages=[shortage], plan=[shelf_placement(1, "2")])
    session = Mock(commit=AsyncMock())
    order, result = make_order(), []

    with pytest.raises(service.InsufficientCapacityError) as exc:
        await posting.post_inbound_order(session, order, user_id=5, placements=result)

    assert exc.value.shortages == [shortage]
    assert order.order_status == OrderStatus.DRAFT
    assert result == []                       # неповне розміщення не віддаємо як фактичне
    create_lpn.assert_not_awaited()
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_posting_non_draft_is_rejected_before_placing(monkeypatch):
    place, _ = patch_posting(monkeypatch, status=OrderStatus.COMPLETED)

    with pytest.raises(posting.OrderCannotBePostedError):
        await posting.post_inbound_order(Mock(commit=AsyncMock()), make_order(OrderStatus.COMPLETED), 1)

    place.assert_not_awaited()


@pytest.mark.asyncio
async def test_posting_empty_order_is_rejected(monkeypatch):
    place, _ = patch_posting(monkeypatch)

    with pytest.raises(posting.OrderCannotBePostedError):
        await posting.post_inbound_order(Mock(commit=AsyncMock()), make_order(items=[]), 1)

    place.assert_not_awaited()
