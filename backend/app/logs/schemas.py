from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.core.enums import AuditEventType, AuditEntityType, StockMovementType


class AuditLogUserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: int = Field(validation_alias="id")
    user_email: str = Field(validation_alias="email")
    first_name: str
    last_name: str


class AuditLogRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    audit_log_id: int = Field(validation_alias="id")
    action: AuditEventType
    entity_type: AuditEntityType | None = None
    entity_id: int | None = None
    details: dict[str, Any] | None = None
    ip_address: str | None = None
    user_agent: str | None = None
    created_at: datetime
    user: AuditLogUserRead | None = None


class AuditLogListResponse(BaseModel):
    items: list[AuditLogRead]
    total: int = Field(ge=0)
    page: int = Field(ge=1)
    page_size: int = Field(ge=1)
    pages: int = Field(ge=1)


class StockMovementLogRead(BaseModel):
    movement_id: int
    product_id: int
    sku_code: str
    product_name: str
    warehouse_id: int
    source_shelf_id: int | None = None
    source_shelf_code: str | None = None
    source_rack_code: str | None = None
    destination_shelf_id: int | None = None
    destination_shelf_code: str | None = None
    destination_rack_code: str | None = None
    lpn_container_id: int | None = None
    lpn_qr: str | None = None
    inbound_order_id: int | None = None
    invoice_number: str | None = None
    quantity: Decimal
    movement_type: StockMovementType
    order_id: int | None = None
    created_by_user_id: int | None = None
    user_email: str | None = None
    user_full_name: str | None = None
    created_at: datetime


class StockMovementLogListResponse(BaseModel):
    items: list[StockMovementLogRead]
    total: int = Field(ge=0)
    page: int = Field(ge=1)
    page_size: int = Field(ge=1)
    pages: int = Field(ge=1)
