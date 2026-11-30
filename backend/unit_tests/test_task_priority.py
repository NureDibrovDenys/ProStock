"""Юніт-тести ABC-класифікації для пріоритезації розміщення."""

from __future__ import annotations

from decimal import Decimal

from app.tasks.priority import classify_by_volume


def test_abc_splits_by_cumulative_share():
    shipped = {
        1: Decimal("80"),   # 80 % обороту - клас A
        2: Decimal("15"),   # наступні 15 % - клас B
        3: Decimal("5"),    # решта - клас C
    }

    result = classify_by_volume(shipped)

    assert result[1].abc_class == "A"
    assert result[2].abc_class == "B"
    assert result[3].abc_class == "C"


def test_abc_orders_products_by_shipped_quantity():
    shipped = {
        10: Decimal("10"),
        20: Decimal("85"),
        30: Decimal("5"),
    }

    result = classify_by_volume(shipped)

    assert result[20].abc_class == "A"
    assert result[10].abc_class == "B"
    assert result[30].abc_class == "C"


def test_abc_with_single_product_is_class_a():
    result = classify_by_volume({5: Decimal("3")})

    assert result[5].abc_class == "A"
    assert result[5].shipped_quantity == Decimal("3")


def test_abc_with_empty_history_returns_empty_result():
    assert classify_by_volume({}) == {}


def test_abc_keeps_zero_quantity_products_in_c():
    result = classify_by_volume({1: Decimal("10"), 2: Decimal("0")})

    assert result[1].abc_class == "A"
    assert result[2].abc_class == "C"
