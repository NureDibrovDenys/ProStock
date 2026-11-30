from fastapi import APIRouter, Body, Depends, HTTPException, Path, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_async_session
from app.core.enums import RoleName, TaskStatus, TaskType
from app.orders import crud as orders_crud
from app.orders.models import InboundOrder
from app.routers.map import _check_warehouse_access
from app.tasks import crud as task_service
from app.tasks.models import WarehouseTask
from app.tasks.schemas import (
    PutawayTaskCreate,
    WarehouseTaskAssigneeResponse,
    WarehouseTaskCompleteRequest,
    WarehouseTaskQueueItemResponse,
    WarehouseTaskQueueResponse,
    WarehouseTaskResponse,
    WarehouseTaskStepResponse,
)
from app.utils.role_checker import RoleChecker

inbound_order_tasks_router: APIRouter = APIRouter(
    prefix="/api/v1/inbound-orders",
    tags=["Inbound Orders", "Warehouse Tasks"],
)

warehouse_tasks_router: APIRouter = APIRouter(
    prefix="/api/v1/tasks",
    tags=["Warehouse Tasks"],
)

require_manager_or_admin: RoleChecker = RoleChecker(
    RoleName.ROOT.value,
    RoleName.ADMIN.value,
    RoleName.WAREHOUSE_MANAGER.value,
)

require_warehouse_staff: RoleChecker = RoleChecker(
    RoleName.ROOT.value,
    RoleName.ADMIN.value,
    RoleName.WAREHOUSE_MANAGER.value,
    RoleName.WORKER.value,
)


def _extract_user_id(current_user: dict) -> int:
    """
    Safely extracts the user ID from the auth token without an unsafe fallback.
    """
    user_id = current_user.get("id")
    is_invalid_user_id: bool = (
        not isinstance(user_id, int)
        or isinstance(user_id, bool)
        or user_id <= 0
    )
    if is_invalid_user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid user identifier in authorization token",
        )
    return user_id


def _resolve_task_completed_by_user_id(task: WarehouseTask) -> int | None:
    if task.task_status != TaskStatus.COMPLETED:
        return None
    
    for step in reversed(task.steps):
        if step.completed_by_user_id is not None:
            return step.completed_by_user_id
    
    return None


def _task_to_response(task: WarehouseTask) -> WarehouseTaskResponse:
    return WarehouseTaskResponse(
        task_id=task.id,
        warehouse_id=task.warehouse_id,
        inbound_order_id=task.inbound_order_id,
        invoice_number=task.inbound_order.invoice_number,
        task_type=task.task_type,
        task_status=task.task_status,
        priority=task.priority,
        assignees=[
            WarehouseTaskAssigneeResponse(
                user_id=assignee.user_id,
                assigned_at=assignee.assigned_at,
            )
            for assignee in task.assignees
        ],
        created_by_user_id=task.created_by_user_id,
        notes=task.notes,
        created_at=task.created_at,
        started_at=task.started_at,
        completed_at=task.completed_at,
        completed_by_user_id=_resolve_task_completed_by_user_id(task),
        steps=[
            WarehouseTaskStepResponse(
                step_id=step.id,
                inbound_order_item_id=step.inbound_order_item_id,
                product_id=step.product_id,
                product_name=step.product.name if step.product else "",
                sku_code=step.product.sku_code if step.product else "",
                target_shelf_id=step.target_shelf_id,
                completed_by_user_id=step.completed_by_user_id,
                planned_quantity=step.planned_quantity,
                actual_quantity=step.actual_quantity,
                package_type=step.package_type,
                step_status=step.step_status,
            )
            for step in task.steps
        ],
    )


def _queue_record_to_response(
    record: task_service.TaskQueueItemRecord,
) -> WarehouseTaskQueueItemResponse:
    task = record.task
    return WarehouseTaskQueueItemResponse(
        task_id=task.id,
        warehouse_id=task.warehouse_id,
        inbound_order_id=task.inbound_order_id,
        invoice_number=task.inbound_order.invoice_number,
        task_type=task.task_type,
        task_status=task.task_status,
        priority=task.priority,
        assignees=[
            WarehouseTaskAssigneeResponse(
                user_id=assignee.user_id,
                assigned_at=assignee.assigned_at,
            )
            for assignee in task.assignees
        ],
        created_by_user_id=task.created_by_user_id,
        notes=task.notes,
        created_at=task.created_at,
        started_at=task.started_at,
        completed_at=task.completed_at,
        total_steps=record.total_steps,
        completed_steps=record.completed_steps,
        total_planned_quantity=record.total_planned_quantity,
        total_actual_quantity=record.total_actual_quantity,
    )


@inbound_order_tasks_router.post(
    "/{order_id}/tasks",
    response_model=WarehouseTaskResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Generate a storekeeper task from a confirmed inbound order",
    description=(
        "Creates a put-away task based on a confirmed inbound order. "
        "Protected against duplicate task creation."
    ),
)
async def create_task_from_inbound_order(
    order_id: int = Path(
        ..., gt=0, description="Inbound order ID"
    ),
    data: PutawayTaskCreate = Body(default_factory=PutawayTaskCreate),
    current_user: dict = Depends(require_manager_or_admin),
    session: AsyncSession = Depends(get_async_session),
) -> WarehouseTaskResponse:
    user_id: int = _extract_user_id(current_user)

    inbound_order: InboundOrder | None = (
        await orders_crud.get_inbound_order(session, order_id)
    )
    if inbound_order is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Inbound order with ID {order_id} was not found",
        )

    _check_warehouse_access(current_user, inbound_order.warehouse_id)

    try:
        created_task: WarehouseTask = await task_service.create_putaway_task_from_inbound_order(
            session=session,
            inbound_order_id=order_id,
            data=data,
            created_by_user_id=user_id,
        )
    except task_service.InboundOrderNotFoundError as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(e),
        ) from e
    except (
        task_service.InboundOrderNotConfirmedError,
        task_service.TaskAlreadyExistsError,
    ) as e:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(e),
        ) from e
    except (
        task_service.EmptyInboundOrderError,
        task_service.InvalidAssigneeError,
        task_service.InvalidStepOverrideError,
    ) as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(e),
        ) from e

    return _task_to_response(created_task)


@warehouse_tasks_router.get(
    "",
    response_model=WarehouseTaskQueueResponse,
    status_code=status.HTTP_200_OK,
    summary="Get prioritized warehouse task queue",
    description=(
        "Returns a paginated queue of warehouse tasks scoped by the user's role "
        "and assigned warehouse. Storekeepers only see tasks assigned to them "
        "or available in their warehouse's general queue."
    ),
)
async def get_tasks_queue(
    warehouse_id: int | None = Query(
        default=None, gt=0,
        description="Filter by warehouse ID (restricted to assigned warehouse for non-global roles)",
    ),
    task_status: list[TaskStatus] | None = Query(
        default=None,
        description="Filter by one or more task statuses",
    ),
    active_only: bool = Query(
        default=True,
        description="When task_status is omitted, exclude completed and canceled tasks",
    ),
    task_type: TaskType | None = Query(
        default=None,
        description="Filter by task type",
    ),
    inbound_order_id: int | None = Query(
        default=None, gt=0,
        description="Filter by inbound order ID",
    ),
    assignee_user_id: int | None = Query(
        default=None, gt=0,
        description="Filter by assigned storekeeper user ID",
    ),
    unassigned_only: bool = Query(
        default=False,
        description="Return only unassigned tasks from the general queue",
    ),
    search: str | None = Query(
        default=None, min_length=1, max_length=100,
        description="Search by inbound order invoice number or exact task ID",
    ),
    limit: int = Query(
        default=20, ge=1, le=100,
        description="Page size"
    ),
    offset: int = Query(
        default=0, ge=0,
        description="Pagination offset"
    ),
    current_user: dict = Depends(require_warehouse_staff),
    session: AsyncSession = Depends(get_async_session),
) -> WarehouseTaskQueueResponse:
    user_id: int = _extract_user_id(current_user)

    if warehouse_id is not None:
        _check_warehouse_access(current_user, warehouse_id)

    try:
        records, total = await task_service.get_warehouse_tasks_queue(
            session=session,
            actor_user_id=user_id,
            warehouse_id=warehouse_id,
            task_statuses=task_status,
            active_only=active_only,
            task_type=task_type,
            inbound_order_id=inbound_order_id,
            assignee_user_id=assignee_user_id,
            unassigned_only=unassigned_only,
            search=search,
            limit=limit,
            offset=offset,
        )
    except task_service.TaskAccessDeniedError as e:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(e),
        ) from e

    return WarehouseTaskQueueResponse(
        items=[_queue_record_to_response(record) for record in records],
        total=total,
        limit=limit,
        offset=offset,
    )


@warehouse_tasks_router.get(
    "/{task_id}",
    response_model=WarehouseTaskResponse,
    status_code=status.HTTP_200_OK,
    summary="Get warehouse task details",
    description=(
        "Returns full details of a warehouse task including all steps, SKUs, "
        "target shelves, and assignees, verifying role and warehouse access."
    ),
)
async def get_task_details(
    task_id: int = Path(
        ..., gt=0,
        description="Warehouse task ID"
    ),
    current_user: dict = Depends(require_warehouse_staff),
    session: AsyncSession = Depends(get_async_session),
) -> WarehouseTaskResponse:
    user_id: int = _extract_user_id(current_user)

    try:
        task: WarehouseTask = await task_service.get_warehouse_task_details_for_user(
            session=session,
            task_id=task_id,
            actor_user_id=user_id,
        )
    except task_service.TaskNotFoundError as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(e),
        ) from e
    except task_service.TaskAccessDeniedError as e:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(e),
        ) from e

    _check_warehouse_access(current_user, task.warehouse_id)
    return _task_to_response(task)


@warehouse_tasks_router.post(
    "/{task_id}/complete",
    response_model=WarehouseTaskResponse,
    status_code=status.HTTP_200_OK,
    summary="Complete a warehouse task and update shelf stock balances",
    description=(
        "Atomically validates step quantities and target shelves, locks affected "
        "rows against concurrent updates, increments warehouse shelf stock balances, "
        "and marks the task as completed."
    ),
)
async def complete_task(
    task_id: int = Path(
        ..., gt=0,
        description="Warehouse task ID"
    ),
    data: WarehouseTaskCompleteRequest = Body(
        default_factory=WarehouseTaskCompleteRequest
    ),
    current_user: dict = Depends(require_warehouse_staff),
    session: AsyncSession = Depends(get_async_session),
) -> WarehouseTaskResponse:
    user_id: int = _extract_user_id(current_user)

    try:
        completed_task: WarehouseTask = await task_service.complete_warehouse_task(
            session=session,
            task_id=task_id,
            actor_user_id=user_id,
            data=data,
        )
    except task_service.TaskNotFoundError as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(e),
        ) from e
    except task_service.TaskAccessDeniedError as e:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(e),
        ) from e
    except task_service.TaskInvalidStateError as e:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(e),
        ) from e
    except task_service.TaskCompletionValidationError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(e),
        ) from e

    return _task_to_response(completed_task)


tasks_router: APIRouter = APIRouter()
tasks_router.include_router(inbound_order_tasks_router)
tasks_router.include_router(warehouse_tasks_router)
