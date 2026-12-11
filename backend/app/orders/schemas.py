from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from pydantic import BaseModel, Field, ConfigDict, field_validator

from app.core.enums import LpnStatus, OrderStatus, OrderType


#: Статуси, які можна поставити накладній вручну; решту ставить система.
MANUAL_ORDER_STATUSES: frozenset[OrderStatus] = frozenset({OrderStatus.DRAFT, OrderStatus.CANCELED})


def _not_completed(value: OrderStatus | None) -> OrderStatus | None:
    # «В обробці», «Сформовано завдання» і «Завершено» відображають реальний рух
    # товару (проведення, завдання, розміщення); виставлені вручну, вони б брехали
    # і заблокували б проведення накладної.
    if value is not None and value not in MANUAL_ORDER_STATUSES:
        raise ValueError(
            f"Статус «{value.value}» встановлює система (проведення накладної, "
            "створення і виконання завдання); вручну - лише «draft» або «canceled»"
        )
    return value

class InboundOrderItemCreate(BaseModel):
    product_id: int
    quantity: Decimal = Field(
        ...,
        gt=Decimal("0"),
        max_digits=10,
        decimal_places=2,
    )
    package_type: str = Field(..., max_length=30)

class InboundOrderItemResponse(BaseModel):
    item_id: int
    product_id: int
    quantity: Decimal
    package_type: str = Field(..., max_length=30)
    
    model_config = ConfigDict(from_attributes=True)

class InboundOrderCreate(BaseModel):
    supplier_id: int
    warehouse_id: int
    invoice_number: str = Field(..., max_length=50)
    expected_delivery_date: datetime
    order_status: OrderStatus = OrderStatus.DRAFT
    items: list[InboundOrderItemCreate] = Field(..., min_length=1)

    _status_not_completed = field_validator("order_status")(_not_completed)

class InboundOrderUpdate(BaseModel):
    supplier_id: int | None = None
    warehouse_id: int | None = None
    invoice_number: str | None = Field(default=None, max_length=50)
    expected_delivery_date: datetime | None = None
    order_status: OrderStatus | None = None
    items: list[InboundOrderItemCreate] | None = None

    _status_not_completed = field_validator("order_status")(_not_completed)

class InboundOrderResponse(BaseModel):
    inbound_order_id: int
    supplier_id: int
    warehouse_id: int
    invoice_number: str
    expected_delivery_date: datetime
    order_status: OrderStatus
    created_by_user_id: int
    created_at: datetime
    items: list[InboundOrderItemResponse]
    
    model_config = ConfigDict(from_attributes=True)

class OutboundOrderItemCreate(BaseModel):
    product_id: int
    quantity: Decimal = Field(
        ...,
        gt=Decimal("0"),
        max_digits=10,
        decimal_places=2,
    )
    package_type: str = Field(..., max_length=30)

class OutboundOrderItemResponse(BaseModel):
    item_id: int
    product_id: int
    quantity: Decimal
    package_type: str = Field(..., max_length=30)

    model_config = ConfigDict(from_attributes=True)

class OutboundOrderCreate(BaseModel):
    recipient_id: int
    warehouse_id: int
    planned_shipment_date: datetime
    invoice_number: str | None = Field(
        default=None,
        max_length=50,
        description="Необовʼязковий: якщо не заданий, бекенд присвоїть номер накладної",
    )
    order_status: OrderStatus = OrderStatus.DRAFT
    items: list[OutboundOrderItemCreate] = Field(..., min_length=1)

    _status_not_completed = field_validator("order_status")(_not_completed)

class OutboundOrderUpdate(BaseModel):
    recipient_id: int | None = None
    warehouse_id: int | None = None
    planned_shipment_date: datetime | None = None
    invoice_number: str | None = Field(default=None, max_length=50)
    order_status: OrderStatus | None = None
    items: list[OutboundOrderItemCreate] | None = Field(default=None, min_length=1)

    _status_not_completed = field_validator("order_status")(_not_completed)

class OutboundOrderResponse(BaseModel):
    outbound_order_id: int
    recipient_id: int
    warehouse_id: int
    invoice_number: str
    planned_shipment_date: datetime
    order_status: OrderStatus
    created_by_user_id: int
    created_at: datetime
    items: list[OutboundOrderItemResponse]

    model_config = ConfigDict(from_attributes=True)

class ShortageItem(BaseModel):
    

    product_id: int
    product_name: str
    sku_code: str
    requested: str
    available: str
    shortage: str

class CapacityShortageItem(BaseModel):
    

    product_id: int
    product_name: str
    sku_code: str
    requested: str
    placed: str
    unplaced: str
    reason: str

class ShelfPlacementItem(BaseModel):
    """Рекомендована (у пробному плані) або фактична полиця для частини позиції."""

    product_id: int
    package_type: str
    shelf_id: int
    shelf_code: str
    rack_code: str
    quantity: str

class PostOrderResult(BaseModel):
    

    order_id: int
    order_type: OrderType
    order_status: OrderStatus
    posted_at: datetime
    items_count: int
    total_quantity: str
    processed_quantity: str
    # Для прихідної: куди фактично ліг товар (той самий алгоритм, що й у пробному плані)
    placements: list[ShelfPlacementItem] = []

class OrderListItem(BaseModel):
    

    order_type: OrderType
    order_id: int
    number: str
    invoice_number: str
    counterparty_id: int
    counterparty_name: str
    warehouse_id: int
    order_status: OrderStatus
    date: datetime
    items_count: int
    total_quantity: str

class OrderListResponse(BaseModel):
    items: list[OrderListItem]
    total: int
    page: int
    page_size: int
    pages: int

class StockLevelResponse(BaseModel):
    product_id: int
    product_name: str
    sku_code: str
    unit_of_measure: str
    actual: str
    available: str
    reserved: str = "0"

class StockDetailResponse(BaseModel):
    """Деталізований залишок товару на полиці."""

    stock_item_id: int

    product_id: int
    product_name: str
    sku_code: str
    unit_of_measure: str

    category_id: int
    category_name: str

    warehouse_id: int
    shelf_id: int
    shelf_code: str
    rack_code: str

    package_type: str

    lpn_container_id: int | None = None
    lpn_qr: str | None = None

    inbound_order_id: int | None = None
    invoice_number: str | None = None

    actual: str
    reserved: str
    available: str

class StockDetailListResponse(BaseModel):
    """Список деталізованих залишків із пагінацією."""

    items: list[StockDetailResponse]
    total: int
    page: int
    page_size: int
    pages: int

class CapacityCheckResponse(BaseModel):
    

    fits: bool
    required_m3: float
    free_m3: float
    total_m3: float
    required_weight_kg: float = 0.0
    free_weight_kg: float = 0.0
    shortages: list[CapacityShortageItem] = []
    # Пробний план: на які полиці ляже кожна позиція при проведенні зараз
    placements: list[ShelfPlacementItem] = []


class LpnContainerResponse(BaseModel):
    """LPN-контейнер (етикетка) для друку."""

    lpn_container_id: int
    qr: str
    quantity: Decimal | None = None
    shelf_id: int | None = None
    shelf_code: str | None = None
    rack_code: str | None = None
    product_name: str
    sku_code: str
    status: LpnStatus
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)
