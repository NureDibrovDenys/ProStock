from decimal import Decimal

from app.stock.listing import decimal_str, shelf_label


def test_short_shelf_code_gets_rack_prefix():
    assert shelf_label("R-5", "1") == "R-5 · 1"


def test_shelf_code_with_rack_inside_stays_as_is():
    assert shelf_label("R-1", "R-1-2") == "R-1-2"
    assert shelf_label("r-1", "R-1") == "R-1"


def test_similar_rack_prefix_is_not_treated_as_same_rack():
    # «R-21-1» належить стелажу R-21, а не R-2
    assert shelf_label("R-2", "R-21-1") == "R-2 · R-21-1"


def test_missing_rack_returns_shelf_code():
    assert shelf_label(None, "A-02") == "A-02"


def test_decimal_str_drops_trailing_zeros_without_exponent():
    assert decimal_str(Decimal("1200.000")) == "1200"
    assert decimal_str(Decimal("12.500")) == "12.5"
    assert decimal_str(Decimal("0.000")) == "0"
    assert decimal_str(None) is None
