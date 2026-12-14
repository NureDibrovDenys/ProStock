from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from app.core.enums import LpnStatus, TaskStatus, TaskStepStatus, TaskType
from app.core.validators import StrippedStr, UniquePositiveIds


class PutawayTaskCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assignee_user_ids: UniquePositiveIds | None = Field(
        default=None, max_length=20,
        description=(
            "List of warehouse worker IDs; "
            "if empty or None, the task is added to the general queue."
        ),
    )
    priority: int = Field(
        default=1, ge=1, le=100,
        description="Execution priority (from 1 to 100)",
    )
    notes: StrippedStr | None = Field(
        default=None, max_length=2000,
        description="Manager's comment for warehouse staff",
    )


class WarehouseTaskAssigneeResponse(BaseModel):
    user_id: int
    assigned_at: datetime

    model_config = ConfigDict(from_attributes=True)


class WarehouseTaskStepResponse(BaseModel):
    step_id: int
    inbound_order_item_id: int | None
    outbound_order_item_id: int | None = None
    product_id: int
    product_name: str
    sku_code: str
    target_shelf_id: int | None
    target_shelf_code: str | None = None
    target_shelf_qr: str | None = None
    target_rack_code: str | None = None
    completed_by_user_id: int | None
    planned_quantity: Decimal
    actual_quantity: Decimal
    package_type: str
    step_status: TaskStepStatus
    step_order: int = 0
    lpn_container_id: int | None = None
    lpn_qr: str | None = None
    lpn_status: LpnStatus | None = None
    lpn_accepted_at: datetime | None = None
    shelf_confirmed_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)


class WarehouseTaskResponse(BaseModel):
    task_id: int
    warehouse_id: int
    inbound_order_id: int | None
    outbound_order_id: int | None = None
    invoice_number: str
    task_type: TaskType
    task_status: TaskStatus
    priority: int
    assignees: list[WarehouseTaskAssigneeResponse]
    created_by_user_id: int
    notes: str | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    steps: list[WarehouseTaskStepResponse]

    model_config = ConfigDict(from_attributes=True)


class WarehouseTaskQueueItemResponse(BaseModel):
    task_id: int
    warehouse_id: int
    inbound_order_id: int | None
    outbound_order_id: int | None = None
    invoice_number: str
    task_type: TaskType
    task_status: TaskStatus
    priority: int
    assignees: list[WarehouseTaskAssigneeResponse]
    created_by_user_id: int
    notes: str | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    total_steps: int
    completed_steps: int
    total_planned_quantity: Decimal
    total_actual_quantity: Decimal

    model_config = ConfigDict(from_attributes=True)


class WarehouseTaskQueueResponse(BaseModel):
    items: list[WarehouseTaskQueueItemResponse]
    total: int
    limit: int
    offset: int


class TaskQueueResponse(BaseModel):
    """Сторінка черги завдань комірника."""

    total: int
    items: list[WarehouseTaskResponse]


class StepScanRequest(BaseModel):
    """Сканування QR полиці (або LPN) на кроці розміщення."""

    model_config = ConfigDict(extra="forbid")

    qr: StrippedStr = Field(
        ...,
        min_length=1,
        max_length=100,
        description="Значення QR-коду, зчитане з полиці або короба",
    )


class StepScanResponse(BaseModel):
    """Результат перевірки сканування."""

    matched: bool
    task_id: int
    step_id: int
    shelf_id: int
    shelf_code: str
    rack_code: str
    step_status: TaskStepStatus
    next_step_id: int | None


class LpnScanResponse(BaseModel):
    """LPN прийнято: що в контейнері і куди його нести."""

    task_id: int
    step_id: int
    step_status: TaskStepStatus
    lpn_container_id: int
    lpn_qr: str
    lpn_status: LpnStatus
    lpn_accepted_at: datetime
    product_id: int
    product_name: str
    sku_code: str
    planned_quantity: Decimal
    package_type: str
    target_shelf_id: int | None
    target_shelf_code: str | None
    target_rack_code: str | None


class StepCompleteRequest(BaseModel):
    """Підтвердження кроку розміщення або відбору."""

    model_config = ConfigDict(extra="forbid")

    actual_quantity: Decimal | None = Field(
        default=None,
        ge=0,
        description=(
            "Скільки фактично розміщено чи відібрано; "
            "якщо не вказано - планова кількість кроку. "
            "Для відбору - від 0 до планової, нестача лишається на полиці"
        ),
    )
