"""Схеми звіту оборотності товарів за ABC-аналізом."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

AbcClass = Literal["A", "B", "C"]


class AbcClassSummary(BaseModel):
    """Підсумок по одному класу A/B/C."""

    abc_class: AbcClass = Field(description="Клас товару за ABC-аналізом")
    products_count: int = Field(ge=0, description="Кількість товарів у класі")
    shipped_quantity: Decimal = Field(
        ge=0, description="Сумарно відвантажена кількість за період"
    )
    share: Decimal = Field(
        ge=0, le=1, description="Частка класу в загальному обсязі відвантажень"
    )


class AbcTurnoverItem(BaseModel):
    """Рядок звіту: товар, його клас і внесок в оборот."""

    model_config = ConfigDict(from_attributes=True)

    product_id: int
    sku_code: str
    product_name: str
    unit_of_measure: str
    abc_class: AbcClass
    shipped_quantity: Decimal = Field(ge=0)
    share: Decimal = Field(ge=0, le=1)
    cumulative_share: Decimal = Field(
        ge=0,
        le=1,
        description="Накопичувальна частка разом із цим товаром",
    )
    stock_quantity: Decimal = Field(
        ge=0,
        default=Decimal("0"),
        description="Поточний залишок товару на складі",
    )
    days_of_supply: int | None = Field(
        default=None,
        ge=0,
        description=(
            "На скільки днів вистачить залишку за середньодобовим відвантаженням; "
            "None, якщо відвантажень за період не було"
        ),
    )


class AbcTurnoverReport(BaseModel):
    """Звіт оборотності складу за період із ABC-класифікацією."""

    warehouse_id: int
    period_days: int
    period_start: datetime
    period_end: datetime
    generated_at: datetime
    total_shipped_quantity: Decimal = Field(ge=0)
    products_count: int = Field(ge=0)
    total_items: int = Field(
        ge=0,
        description="Кількість позицій після фільтра за класом (до пагінації)",
    )
    classes: list[AbcClassSummary]
    items: list[AbcTurnoverItem]
