"""Експорт залишків у CSV (UTF-8 BOM, «;») та Excel - так само, як каталог товарів."""
from __future__ import annotations

import csv
import io
from datetime import datetime
from decimal import Decimal

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app.stock.listing import ProductStock, decimal_str

COLUMNS = [
    "SKU",
    "Товар",
    "Категорія",
    "Партії",
    "Полиці",
    "Фактично",
    "Резерв",
    "Доступно",
    "Мін. залишок",
    "Од.",
    "Оновлено",
    "Нижче мінімуму",
]
# Номери колонок (з 1) «Фактично», «Резерв», «Доступно», «Мін. залишок»
NUMERIC_COLUMNS = {6, 7, 8, 9}

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _safe_text(value: str) -> str:
    return f"'{value}" if value.startswith(_FORMULA_PREFIXES) else value


def _row(item: ProductStock) -> list[object]:
    row = [
        item.sku_code,
        item.product_name,
        item.category_name or "",
        ", ".join(invoice for _, invoice in item.batches),
        ", ".join(item.shelves),
        decimal_str(item.on_hand),
        decimal_str(item.reserved),
        decimal_str(item.available),
        decimal_str(item.min_stock_level) or "",
        item.unit_of_measure,
        item.updated_at.strftime("%Y-%m-%d %H:%M") if item.updated_at else "",
        "так" if item.below_min else "ні",
    ]

    return [
        value if column in NUMERIC_COLUMNS else _safe_text(value)
        for column, value in enumerate(row, start=1)
    ]


def build_csv(items: list[ProductStock]) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n")
    writer.writerow(COLUMNS)
    for item in items:
        writer.writerow(_row(item))
    # BOM, щоб Excel правильно відкрив кирилицю
    return ("﻿" + buffer.getvalue()).encode("utf-8")


def build_xlsx(items: list[ProductStock]) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Залишки"

    header_fill = PatternFill("solid", fgColor="656B46")
    header_font = Font(bold=True, color="FFFFFF")
    below_min_fill = PatternFill("solid", fgColor="FDF0B8")

    for column, title in enumerate(COLUMNS, start=1):
        cell = sheet.cell(row=1, column=column, value=title)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
        sheet.column_dimensions[get_column_letter(column)].width = max(12, len(title) + 4)
    sheet.column_dimensions["B"].width = 36

    for row_index, item in enumerate(items, start=2):
        for column, value in enumerate(_row(item), start=1):
            # Кількості - числами, щоб в Excel їх можна було сумувати й сортувати
            if column in NUMERIC_COLUMNS and value != "":
                value = Decimal(str(value))
            cell = sheet.cell(row=row_index, column=column, value=value)
            # Те саме підсвічування, що й на сторінці
            if item.below_min:
                cell.fill = below_min_fill

    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(COLUMNS))}{max(1, len(items) + 1)}"

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def export_filename(extension: str) -> str:
    return f"stock_{datetime.now().strftime('%Y%m%d_%H%M%S')}.{extension}"
