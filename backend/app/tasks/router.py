from fastapi import (
    APIRouter,
    Body,
    Depends,
    HTTPException,
    Path,
    Query,
    status,
    Request,
)

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.core.db import get_async_session
from app.core.enums import (
    RoleName,
    TaskStatus,
    TaskType,
    AuditEventType,
    AuditEntityType,
)
from app.orders import crud as orders_crud
from app.orders.models import InboundOrder
from app.routers.map import _check_warehouse_access
from app.tasks import crud as task_service
from app.tasks.models import WarehouseTask, WarehouseTaskStep
from app.tasks.schemas import (
    LpnScanResponse,
    PutawayTaskCreate,
    WarehouseTaskAssigneeResponse,
    WarehouseTaskQueueItemResponse,
    WarehouseTaskQueueResponse,
    StepCompleteRequest,
    StepScanRequest,
    StepScanResponse,
    TaskQueueResponse,
    WarehouseTaskResponse,
    WarehouseTaskStepResponse,
)

from app.products.models import Product
from app.stock.models import LpnContainer

from app.utils.role_checker import RoleChecker
from app.utils.security import get_current_user


from app.logs import crud as audit_crud

inbound_order_tasks_router: APIRouter = APIRouter(
    prefix="/api/v1/inbound-orders",
    tags=["Inbound Orders", "Warehouse Tasks"],
)

outbound_order_tasks_router: APIRouter = APIRouter(
    prefix="/api/v1/outbound-orders",
    tags=["Outbound Orders", "Warehouse Tasks"],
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


async def _take_on_first_scan(
    session: AsyncSession,
    task: WarehouseTask,
    current_user: dict,
) -> WarehouseTask:
    """Скан нового завдання бере його в роботу, як «Взяти в роботу».

    Мобільний застосунок дає сканувати лише взяте завдання, а це запобіжник
    для інших клієнтів: раніше скан міняв статус, але не додавав виконавця,
    і завдання лишалось у загальній черзі.
    """

    if task.task_status not in (TaskStatus.NEW, TaskStatus.ASSIGNED):
        return task
    try:
        return await task_service.start_task(session, task, _extract_user_id(current_user))
    except task_service.StepStateError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error


def _task_invoice_number(task: WarehouseTask) -> str:
    """Номер накладної завдання: прихідної або вихідної."""

    if task.inbound_order is not None:
        return task.inbound_order.invoice_number
    if task.outbound_order is not None:
        return task.outbound_order.invoice_number
    return ""


def _task_to_response(task: WarehouseTask) -> WarehouseTaskResponse:
    return WarehouseTaskResponse(
        task_id=task.id,
        warehouse_id=task.warehouse_id,
        inbound_order_id=task.inbound_order_id,
        outbound_order_id=task.outbound_order_id,
        invoice_number=_task_invoice_number(task),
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
                outbound_order_item_id=step.outbound_order_item_id,
                product_id=step.product_id,
                product_name=step.product.name if step.product else "",
                sku_code=step.product.sku_code if step.product else "",
                target_shelf_id=step.target_shelf_id,
                target_shelf_code=step.target_shelf.code if step.target_shelf else None,
                target_shelf_qr=step.target_shelf.qr if step.target_shelf else None,
                target_rack_code=(
                    step.target_shelf.rack.code
                    if step.target_shelf and step.target_shelf.rack
                    else None
                ),
                completed_by_user_id=step.completed_by_user_id,
                planned_quantity=step.planned_quantity,
                actual_quantity=step.actual_quantity,
                package_type=step.package_type,
                step_status=step.step_status,
                step_order=step.step_order,
                lpn_container_id=step.lpn_container_id,
                lpn_qr=step.lpn_container.qr if step.lpn_container else None,
                lpn_status=step.lpn_container.status if step.lpn_container else None,
                lpn_accepted_at=step.lpn_accepted_at,
                shelf_confirmed_at=step.shelf_confirmed_at,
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
        outbound_order_id=task.outbound_order_id,
        invoice_number=_task_invoice_number(task),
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
    request: Request,
    order_id: int = Path(
        ..., gt=0, description="Inbound order ID"
    ),
    data: PutawayTaskCreate = Body(default_factory=PutawayTaskCreate),
    current_user: dict = Depends(require_manager_or_admin),
    session: AsyncSession = Depends(get_async_session),
) -> WarehouseTaskResponse:
    user_id: int = _extract_user_id(current_user)

    inbound_order: InboundOrder = (
        await orders_crud.get_inbound_order(session, order_id)
    )
    is_order_missing: bool = inbound_order is None
    if is_order_missing:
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
            request=request,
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
    ) as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(e),
        ) from e

    return _task_to_response(created_task)


@outbound_order_tasks_router.post(
    "/{order_id}/tasks",
    response_model=WarehouseTaskResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Створити завдання на відбір із вихідної накладної",
    description=(
        "Формує кроки відбору «полиця + LPN + кількість» за FIFO-залишками "
        "у порядку обходу складу. Накладна переходить у статус ready."
    ),
)
async def create_pick_task_from_outbound_order(
    request: Request,
    order_id: int = Path(..., gt=0),
    data: PutawayTaskCreate = Body(default_factory=PutawayTaskCreate),
    current_user: dict = Depends(require_manager_or_admin),
    session: AsyncSession = Depends(get_async_session),
) -> WarehouseTaskResponse:
    try:
        created_task: WarehouseTask = (
            await task_service.create_pick_task_from_outbound_order(
                session,
                order_id,
                data,
                _extract_user_id(current_user),
                request=request,
            )
        )
    except task_service.OutboundOrderNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(error),
        ) from error
    except (
        task_service.OutboundOrderNotPickableError,
        task_service.EmptyOutboundOrderError,
        task_service.TaskAlreadyExistsError,
        task_service.InvalidAssigneeError,
        task_service.InsufficientStockError,
    ) as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(error),
        ) from error

    return _task_to_response(created_task)


@outbound_order_tasks_router.get(
    "/{order_id}/task",
    response_model=WarehouseTaskResponse,
    summary="Активне завдання на відбір для вихідної накладної",
)
async def get_outbound_order_task(
    order_id: int = Path(..., gt=0),
    current_user: dict = Depends(get_current_user),
    session: AsyncSession = Depends(get_async_session),
) -> WarehouseTaskResponse:
    task: WarehouseTask | None = (
        await task_service.get_active_task_for_outbound_order(session, order_id)
    )
    if task is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Для цієї вихідної накладної немає активного завдання",
        )
    _check_warehouse_access(current_user, task.warehouse_id)
    return _task_to_response(task)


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


tasks_router: APIRouter = APIRouter()
tasks_router.include_router(inbound_order_tasks_router)
tasks_router.include_router(outbound_order_tasks_router)
tasks_router.include_router(warehouse_tasks_router)


# ── Черга та виконання завдань комірника ────────────────────────────────────


def _is_storekeeper(current_user: dict) -> bool:
    return current_user.get("role") == RoleName.WORKER.value


def _warehouse_scope(current_user: dict, requested: int | None) -> int:
    """Склад, у межах якого працює користувач."""

    if _is_storekeeper(current_user):
        own_warehouse = current_user.get("warehouse_id")
        if own_warehouse is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    "Ваш обліковий запис не прив'язаний до жодного складу. "
                    "Зверніться до адміністратора."
                ),
            )
        return int(own_warehouse)

    scope: int | None = requested or current_user.get("warehouse_id")
    if scope is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Вкажіть warehouse_id, щоб отримати чергу завдань",
        )
    _check_warehouse_access(current_user, int(scope))
    return int(scope)


async def _load_task(
    session: AsyncSession,
    task_id: int,
) -> WarehouseTask:
    task: WarehouseTask | None = await task_service.get_task_for_user(
        session, task_id
    )
    if task is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Завдання {task_id} не знайдено",
        )
    return task


def _ensure_storekeeper_can_work(current_user: dict, task: WarehouseTask) -> None:
    """Комірник працює лише зі своїми завданнями або із загальної черги."""

    if not _is_storekeeper(current_user):
        return

    user_id = _extract_user_id(current_user)
    assignees = {assignee.user_id for assignee in task.assignees}
    if assignees and user_id not in assignees:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Завдання призначене іншому комірнику",
        )


@inbound_order_tasks_router.get(
    "/{order_id}/task",
    response_model=WarehouseTaskResponse,
    summary="Завдання комірника, створене з накладної",
)
async def get_order_task(
    order_id: int = Path(..., gt=0, description="Inbound order ID"),
    current_user: dict = Depends(get_current_user),
    session: AsyncSession = Depends(get_async_session),
) -> WarehouseTaskResponse:
    inbound_order: InboundOrder | None = await orders_crud.get_inbound_order(
        session, order_id
    )
    if inbound_order is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Inbound order with ID {order_id} was not found",
        )

    _check_warehouse_access(current_user, inbound_order.warehouse_id)

    task: WarehouseTask | None = await task_service.get_active_task_for_order(
        session, order_id
    )
    if task is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Для накладної {inbound_order.invoice_number} завдання ще не створене",
        )
    return _task_to_response(task)


@warehouse_tasks_router.post(
    "/{task_id}/start",
    response_model=WarehouseTaskResponse,
    summary="Взяти завдання в роботу",
)
async def start_task(
    task_id: int = Path(..., gt=0),
    current_user: dict = Depends(get_current_user),
    session: AsyncSession = Depends(get_async_session),
) -> WarehouseTaskResponse:
    task: WarehouseTask = await _load_task(session, task_id)
    _check_warehouse_access(current_user, task.warehouse_id)
    _ensure_storekeeper_can_work(current_user, task)

    try:
        task = await task_service.start_task(
            session, task, _extract_user_id(current_user)
        )
    except task_service.StepStateError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error),
        ) from error
    return _task_to_response(task)


@warehouse_tasks_router.post(
    "/{task_id}/steps/{step_id}/lpn",
    response_model=LpnScanResponse,
    summary="Прийняти LPN-контейнер кроку розміщення",
    description=(
        "Перше сканування кроку: QR має збігатися з LPN кроку. "
        "Після цього можна сканувати QR цільової полиці. "
        "Повторне сканування того самого LPN повертає 200."
    ),
)
async def accept_lpn(
    task_id: int = Path(..., gt=0),
    step_id: int = Path(..., gt=0),
    data: StepScanRequest = Body(...),
    current_user: dict = Depends(get_current_user),
    session: AsyncSession = Depends(get_async_session),
) -> LpnScanResponse:
    task: WarehouseTask = await _load_task(session, task_id)
    _check_warehouse_access(current_user, task.warehouse_id)
    _ensure_storekeeper_can_work(current_user, task)
    task = await _take_on_first_scan(session, task, current_user)

    try:
        result = await task_service.accept_lpn(session, task, step_id, data.qr)
    except (task_service.StepNotFoundError, task_service.LpnQrNotFoundError) as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(error),
        ) from error
    except (task_service.LpnMismatchError, task_service.StepStateError) as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error),
        ) from error

    step = result.step
    return LpnScanResponse(
        task_id=task.id,
        step_id=step.id,
        step_status=step.step_status,
        lpn_container_id=result.container.id,
        lpn_qr=result.container.qr,
        lpn_status=result.container.status,
        lpn_accepted_at=step.lpn_accepted_at,
        product_id=step.product_id,
        product_name=step.product.name if step.product else "",
        sku_code=step.product.sku_code if step.product else "",
        planned_quantity=step.planned_quantity,
        package_type=step.package_type,
        target_shelf_id=step.target_shelf_id,
        target_shelf_code=result.target_shelf.code if result.target_shelf else None,
        target_rack_code=result.target_rack_code,
    )


@warehouse_tasks_router.post(
    "/{task_id}/steps/{step_id}/scan",
    response_model=StepScanResponse,
    summary="Перевірити QR полиці на кроці розміщення",
)
async def scan_step(
    task_id: int = Path(..., gt=0),
    step_id: int = Path(..., gt=0),
    data: StepScanRequest = Body(...),
    current_user: dict = Depends(get_current_user),
    session: AsyncSession = Depends(get_async_session),
) -> StepScanResponse:
    task: WarehouseTask = await _load_task(session, task_id)
    _check_warehouse_access(current_user, task.warehouse_id)
    _ensure_storekeeper_can_work(current_user, task)
    task = await _take_on_first_scan(session, task, current_user)

    try:
        if task.task_type == TaskType.PICKING:
            step, shelf, rack_code, next_step_id = await task_service.scan_pick_step(
                session, task, step_id, data.qr
            )
        else:
            step, shelf, rack_code, next_step_id = await task_service.scan_step(
                session, task, step_id, data.qr
            )
    except task_service.StepNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(error),
        ) from error
    except task_service.ShelfQrNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(error),
        ) from error
    except (task_service.QrMismatchError, task_service.StepStateError) as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error),
        ) from error

    return StepScanResponse(
        matched=True,
        task_id=task.id,
        step_id=step.id,
        shelf_id=shelf.id,
        shelf_code=shelf.code,
        rack_code=rack_code,
        step_status=step.step_status,
        next_step_id=next_step_id,
    )


@warehouse_tasks_router.post(
    "/{task_id}/steps/{step_id}/complete",
    response_model=WarehouseTaskResponse,
    summary="Підтвердити крок розміщення або відбору",
    description=(
        "Позначає крок виконаним. Для відбору actual_quantity - скільки "
        "фактично взято (від 0 до планової, за замовчуванням планова); "
        "списується лише вона. Коли всі кроки підтверджені, "
        "завдання автоматично стає completed."
    ),
)
async def complete_step(
    request: Request,
    task_id: int = Path(..., gt=0),
    step_id: int = Path(..., gt=0),
    data: StepCompleteRequest = Body(default_factory=StepCompleteRequest),
    current_user: dict = Depends(get_current_user),
    session: AsyncSession = Depends(get_async_session),
) -> WarehouseTaskResponse:
    task: WarehouseTask = await _load_task(session, task_id)
    _check_warehouse_access(current_user, task.warehouse_id)
    _ensure_storekeeper_can_work(current_user, task)

    try:
        if task.task_type == TaskType.PICKING:
            task = await task_service.complete_pick_step(
                session,
                task,
                step_id,
                _extract_user_id(current_user),
                data.actual_quantity,
            )
        else:
            task = await task_service.complete_step(
                session,
                task,
                step_id,
                _extract_user_id(current_user),
                data.actual_quantity,
            )
         #отримуємо інформацію про заверешений крок   
        completed_step:  WarehouseTaskStep | None = next(
            (s for s in task.steps if s.id == step_id),
            None
        )
            
        lpn_value: str | None = None
        if completed_step and completed_step.lpn_container:
            lpn_value = getattr(completed_step.lpn_container, "qr", None)
        
        #записуємо успішне завершення складської операції
        await audit_crud.create_audit_log(
            session,
            action=AuditEventType.TASK_STEP_COMPLETED,
            user_id=_extract_user_id(current_user),
            entity_type=AuditEntityType.WAREHOUSE_TASK_STEP,
            entity_id=step_id,
            details={
                "task_id": task.id,
                # Дашборд складу відбирає операції за warehouse_id і підписує їх за task_type
                "warehouse_id": task.warehouse_id,
                "task_type": task.task_type.value,
                "inbound_order_id": task.inbound_order_id,
                "product_id": completed_step.product_id if completed_step else None,
                "sku_code": completed_step.product.sku_code if completed_step else None,
                "target_shelf_id": completed_step.target_shelf_id if completed_step else None,
                "lpn_container_id": completed_step.lpn_container_id if completed_step else None,
                "lpn_qr": lpn_value,
                "quantity": str(completed_step.actual_quantity) if completed_step else None,
                "planned_quantity": str(completed_step.planned_quantity) if completed_step else None,
                "task_status": task.task_status.value,
            },
            request=request,
            commit=True,
        )
    except task_service.StepNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(error),
        ) from error
    except task_service.StepStateError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error),
        ) from error
    return _task_to_response(task)
