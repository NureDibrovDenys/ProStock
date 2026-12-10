from __future__ import annotations

from decimal import Decimal
from pydantic import BaseModel, Field, model_validator


class ShelfStockItemResponse(BaseModel):
    product_id: int
    product_name: str
    sku_code: str
    package_type: str
    unit_of_measure: str
    quantity: str


class ShelfLpnItemResponse(BaseModel):
    lpn_container_id: int
    qr: str
    product_id: int | None = None
    product_name: str = ""
    sku_code: str = ""
    package_type: str = ""
    quantity: str = "0"
    status: str


class ShelfLookupResponse(BaseModel):
    shelf_id: int
    warehouse_id: int
    rack_id: int
    rack_code: str
    shelf_code: str
    qr: str
    status: str
    inactive_reason: str | None = None
    volume_fill_percent: float = 0.0
    weight_fill_percent: float = 0.0
    used_volume_m3: float = 0.0
    total_volume_m3: float = 0.0
    used_weight_kg: float = 0.0
    max_weight_kg: float = 0.0
    items: list[ShelfStockItemResponse] = Field(default_factory=list)
    lpns: list[ShelfLpnItemResponse] = Field(default_factory=list)


class LpnLookupResponse(BaseModel):
    lpn_container_id: int
    warehouse_id: int
    qr: str
    status: str
    product_id: int | None = None
    product_name: str = ""
    sku_code: str = ""
    package_type: str = ""
    unit_of_measure: str = ""
    quantity: str = "0"
    shelf_id: int | None = None
    shelf_code: str | None = None
    shelf_qr: str | None = None
    rack_code: str | None = None
    task_id: int | None = None
    target_shelf_code: str | None = None
    target_rack_code: str | None = None


class ScanLookupResponse(BaseModel):
    type: str  # "shelf" | "lpn"
    shelf: ShelfLookupResponse | None = None
    lpn: LpnLookupResponse | None = None


class StockMoveRequest(BaseModel):
    to_shelf_qr: str = Field(..., min_length=1, max_length=255)
    lpn_container_id: int | None = Field(default=None, gt=0)
    from_shelf_id: int | None = Field(default=None, gt=0)
    product_id: int | None = Field(default=None, gt=0)
    package_type: str | None = Field(default=None, min_length=1, max_length=30)
    quantity: Decimal | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def validate_source(self) -> "StockMoveRequest":
        if self.lpn_container_id is not None:
            return self
        if (
            self.from_shelf_id is None
            or self.product_id is None
            or not self.package_type
            or self.quantity is None
        ):
            raise ValueError(
                "Вкажіть lpn_container_id або from_shelf_id, product_id, package_type та quantity"
            )
        return self


class StockMoveResponse(BaseModel):
    message: str
    from_shelf_id: int
    from_shelf_code: str
    to_shelf_id: int
    to_shelf_code: str
    to_rack_code: str
    to_shelf_qr: str
    product_id: int
    product_name: str
    quantity: str
    lpn_container_id: int | None = None
