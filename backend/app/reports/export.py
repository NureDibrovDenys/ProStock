"""Експорт звіту оборотності (ABC) у CSV (UTF-8 BOM, «;»)."""
from __future__ import annotations

import csv
import io
from decimal import Decimal

from app.reports.schemas import AbcTurnoverItem

COLUMNS = [
    "SKU",
    "Товар",
    "Од.",
    "Клас",
    "Відвантажено",
    "Частка, %",
    "Накопичувальна частка, %",
    "Залишок",
    "Днів запасу",
]
NUMERIC_COLUMNS = {5, 6, 7, 8, 9}

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _safe_text(value: str) -> str:
    return f"'{value}" if value.startswith(_FORMULA_PREFIXES) else value


def _percent_str(share: Decimal) -> str:
    return f"{(share * Decimal('100')):.2f}"


def _decimal_str(value: Decimal) -> str:
    normalized = value.normalize()
    if normalized == 0:
        return "0"
    return format(normalized, "f")


def _row(item: AbcTurnoverItem) -> list[str]:
    row = [
        item.sku_code,
        item.product_name,
        item.unit_of_measure,
        item.abc_class,
        _decimal_str(item.shipped_quantity),
        _percent_str(item.share),
        _percent_str(item.cumulative_share),
        _decimal_str(item.stock_quantity),
        "" if item.days_of_supply is None else str(item.days_of_supply),
    ]
    return [
        value if column in NUMERIC_COLUMNS else _safe_text(value)
        for column, value in enumerate(row, start=1)
    ]


def build_csv(items: list[AbcTurnoverItem]) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n")
    writer.writerow(COLUMNS)
    for item in items:
        writer.writerow(_row(item))
    # BOM, щоб Excel правильно відкрив кирилицю
    return ("\ufeff" + buffer.getvalue()).encode("utf-8")
