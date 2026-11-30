from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.enums import TaskStatus, TaskStepStatus, TaskType
from app.core.validators import StrippedStr, UniquePositiveIds


class PutawayStepOverride(BaseModel):
    model_config = ConfigDict(extra="forbid")

    inbound_order_item_id: int = Field(..., gt=0)
    target_shelf_id: int = Field(..., gt=0)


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
    step_overrides: list[PutawayStepOverride] | None = Field(
        default=None,
        description=(
            "Optional manual assignment of target shelves for items on a waybill"
        ),
    )

    @field_validator("step_overrides")
    @classmethod
    def _unique_item_overrides(
        cls, value: list[PutawayStepOverride] | None
    ) -> list[PutawayStepOverride] | None:
        if not value:
            return value

        item_ids: list[int] = [item.inbound_order_item_id for item in value]
        has_duplicates: bool = len(item_ids) != len(set(item_ids))
        if has_duplicates:
            raise ValueError(
                "Duplicate inbound_order_item_id values in step_overrides are not allowed"
            )

        return value


class TaskStepCompleteInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step_id: int = Field(
        ..., gt=0,
        description="Warehouse task step ID"
    )
    actual_quantity: Decimal = Field(
        ..., ge=Decimal("0.00"), max_digits=10, decimal_places=2,
        description=(
            "Actually placed quantity (0 if items were damaged or missing)"
        ),
    )
    target_shelf_id: int | None = Field(
        default=None,
        gt=0,
        description=(
            "Target shelf ID verified by QR scan; required if step has no "
            "pre-assigned target_shelf_id and actual_quantity > 0"
        ),
    )


class WarehouseTaskCompleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    steps: list[TaskStepCompleteInput] | None = Field(
        default=None, min_length=1, max_length=500,
        description=(
            "Execution results for each task step. If omitted, all steps must already "
            "be completed unless confirm_planned_quantities=True."
        ),
    )
    confirm_planned_quantities: bool = Field(
        default=False,
        description=(
            "When steps are omitted, confirms all pending steps with their planned "
            "quantities on their pre-assigned target shelves."
        ),
    )
    completion_notes: StrippedStr | None = Field(
        default=None,
        max_length=1000,
        description="Optional comment or discrepancy note upon task completion",
    )

    @field_validator("steps")
    @classmethod
    def _unique_step_ids(
        cls, value: list[TaskStepCompleteInput] | None
    ) -> list[TaskStepCompleteInput] | None:
        if not value:
            return value

        step_ids: list[int] = [step.step_id for step in value]
        has_duplicates: bool = len(step_ids) != len(set(step_ids))
        if has_duplicates:
            raise ValueError("Duplicate step_id values in steps are not allowed")

        return value


class WarehouseTaskAssigneeResponse(BaseModel):
    user_id: int
    assigned_at: datetime

    model_config = ConfigDict(from_attributes=True)


class WarehouseTaskStepResponse(BaseModel):
    step_id: int
    inbound_order_item_id: int
    product_id: int
    product_name: str
    sku_code: str
    target_shelf_id: int | None
    completed_by_user_id: int | None
    planned_quantity: Decimal
    actual_quantity: Decimal
    package_type: str
    step_status: TaskStepStatus
    step_order: int = 0

    model_config = ConfigDict(from_attributes=True)


class WarehouseTaskResponse(BaseModel):
    task_id: int
    warehouse_id: int
    inbound_order_id: int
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
    inbound_order_id: int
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


class WarehouseTaskResponse(BaseModel):
    task_id: int
    warehouse_id: int
    inbound_order_id: int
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
    completed_by_user_id: int | None = None
    steps: list[WarehouseTaskStepResponse]
    
    model_config = ConfigDict(from_attributes=True)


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


class StepCompleteRequest(BaseModel):
    """Підтвердження кроку розміщення."""

    model_config = ConfigDict(extra="forbid")

    actual_quantity: Decimal | None = Field(
        default=None,
        ge=0,
        description=(
            "Скільки фактично розміщено; "
            "якщо не вказано - планова кількість кроку"
        ),
    )
