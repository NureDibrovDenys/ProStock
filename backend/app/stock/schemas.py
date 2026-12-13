"""Схеми сторінки «Залишки товарів» (контракт - frontend/API.md, розділ «Залишки товарів»)."""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from typing import Annotated


class StockAvailability(str, Enum):
    """Наявність товару: те саме правило, що й бейдж на сторінці."""

    IN_STOCK = "in_stock"  # решта
    LOW = "low"  # 0 < доступно < мінімальний залишок
    OUT_OF_STOCK = "out_of_stock"  # доступно <= 0


class StockBatchRef(BaseModel):
    """Партія - прихідна накладна, з якою товар надійшов (через LPN)."""

    inbound_order_id: int
    invoice_number: str


class StockItemRow(BaseModel):
    """Один товар на складі: суми по всіх полицях і LPN."""

    product_id: int
    sku_code: str
    product_name: str
    category_id: int | None
    category_name: str | None
    unit_of_measure: str
    batches: list[StockBatchRef]
    # Полиці зі стелажем: «R-5 · 1», «R-1-2»
    shelves: list[str]
    on_hand: str
    reserved: str
    available: str
    min_stock_level: str | None
    below_min: bool
    updated_at: datetime | None


class StockSummary(BaseModel):
    """Підсумки по всьому складу без урахування фільтрів."""

    positions: int
    batches: int
    on_hand: str
    reserved: str
    available: str
    below_min: int


class StockItemListResponse(BaseModel):
    items: list[StockItemRow]
    total: int
    page: int
    page_size: int
    pages: int
    summary: StockSummary


class StockPlacementRow(BaseModel):
    """Конкретний залишок: товар на полиці (у LPN-контейнері, якщо він є)."""

    stock_item_id: int
    inbound_order_id: int | None
    batch: str | None
    shelf_id: int
    shelf_code: str
    rack_code: str
    lpn: str | None
    on_hand: str
    reserved: str
    available: str


class StockReservationRow(BaseModel):
    """Скільки товару тримає під себе вихідна накладна."""

    outbound_order_id: int
    invoice_number: str
    quantity: str


class StockItemDetails(StockItemRow):
    placements: list[StockPlacementRow]
    reservations: list[StockReservationRow]


class StockBatchOption(StockBatchRef):
    """Варіант фільтра «Партія». Номер накладної унікальний лише в межах постачальника, тож додаємо його назву."""

    supplier_name: str | None
    received_at: datetime | None


class StockAdjustmentCreate(BaseModel):
    """Абсолютна фактична кількість наявної позиції після інвентаризації."""

    model_config = ConfigDict(extra="forbid")

    expected_quantity: Decimal = Field(gt=0, max_digits=12, decimal_places=3)
    new_quantity: Decimal = Field(ge=0, max_digits=10, decimal_places=2)
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class StockAdjustmentResponse(BaseModel):
    stock_item_id: int
    movement_id: int
    warehouse_id: int
    product_id: int
    shelf_id: int
    lpn_container_id: int | None
    quantity_before: Decimal
    quantity_after: Decimal
    quantity_delta: Decimal
