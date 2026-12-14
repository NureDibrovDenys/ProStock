from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from logging import Logger

from fastapi import Request
from app.logs import crud as audit_crud

from sqlalchemy import Select, and_, case, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload
from sqlalchemy.orm.interfaces import LoaderOption

from app.core.enums import (
    LpnStatus,
    OrderStatus,
    RoleName,
    UserStatus,
    TaskStatus,
    TaskStepStatus,
    TaskType,
    AuditEventType,
    AuditEntityType,
)
from app.orders.crud import InboundOrderNotFoundError
from app.orders.models import (
    InboundOrder,
    InboundOrderItem,
    OutboundOrder,
    OutboundOrderItem,
)
from app.orders.outbound_crud import OutboundOrderNotFoundError
from app.stock import service as stock_service
from app.stock.models import StockItem
from app.stock.service import InsufficientStockError, Shortage
from app.stock.models import LpnContainer
from app.tasks import priority as priority_service
from app.tasks.models import (
    WarehouseTask,
    WarehouseTaskAssignee,
    WarehouseTaskStep,
)
from app.tasks.priority import StepCandidate
from app.tasks.schemas import PutawayTaskCreate
from app.users.models import User
from app.warehouses.models import Rack, Shelf

logger: Logger = logging.getLogger(__name__)

GLOBAL_ROLES: frozenset[str] = frozenset({
    RoleName.ROOT.value,
    RoleName.ADMIN.value,
})
WAREHOUSE_SCOPED_ROLES: frozenset[str] = frozenset({
    RoleName.WAREHOUSE_MANAGER.value,
    RoleName.WORKER.value,
})
ALLOWED_TASK_ROLES: frozenset[str] = GLOBAL_ROLES | WAREHOUSE_SCOPED_ROLES


class InboundOrderNotConfirmedError(Exception):
    pass


class OutboundOrderNotPickableError(Exception):
    pass


class EmptyOutboundOrderError(Exception):
    pass


class EmptyInboundOrderError(Exception):
    pass


class TaskAlreadyExistsError(Exception):
    def __init__(
        self,
        message: str,
        existing_task_id: int | None = None,
    ) -> None:
        super().__init__(message)
        self.existing_task_id = existing_task_id


class InvalidAssigneeError(Exception):
    pass


class TaskNotFoundError(Exception):
    pass


class TaskAccessDeniedError(Exception):
    pass


@dataclass(slots=True, frozen=True)
class TaskQueueItemRecord:
    task: WarehouseTask
    total_steps: int
    completed_steps: int
    total_planned_quantity: Decimal
    total_actual_quantity: Decimal


def _escape_like_pattern(value: str) -> str:
    """
    Escapes SQL LIKE special characters (%, _, \\) to prevent wildcard abuse.
    """
    return (
        value.replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )


def _role_to_value(role_obj: object) -> str:
    """Перетворює роль (ORM Role, RoleName або рядок) у значення API.

    ORM `Role.name` - це `RoleName`, а в самого enum `.name` дорівнює
    "WORKER". Тому просто `getattr(obj, "name")` дає "WORKER" замість
    "storekeeper" - саме цей рядок і ламав перевірки доступу.
    """
    if role_obj is None:
        return ""

    if isinstance(role_obj, RoleName):
        return role_obj.value

    name = getattr(role_obj, "name", None)
    if isinstance(name, RoleName):
        return name.value
    if isinstance(name, str):
        try:
            return RoleName[name.upper()].value
        except KeyError:
            return name

    return str(role_obj)


def _extract_user_role(user: User) -> str:
    return _role_to_value(getattr(user, "role", None))


def _is_user_active(user: User) -> bool:
    if not getattr(user, "is_active", True):
        return False

    status_val = getattr(user, "status", None)
    if status_val is None:
        return True

    # str(UserStatus.ACTIVE) == "UserStatus.ACTIVE", тому порівнюємо значення
    value = status_val.value if isinstance(status_val, UserStatus) else str(status_val)
    return value.lower() == "active"


async def _load_and_verify_actor(
    session: AsyncSession,
    actor_user_id: int,
) -> tuple[User, str]:
    """
    Loads the acting user from DB and verifies active status, valid role,
    and warehouse assignment (protecting against stale JWT claims).
    """
    stmt = (
        select(User)
        .where(User.id == actor_user_id)
        .options(joinedload(User.role))
    )
    actor: User | None = await session.scalar(stmt)
    if actor is None:
        raise TaskAccessDeniedError("Authenticated user account was not found")

    if not _is_user_active(actor):
        raise TaskAccessDeniedError(
            "User account is deactivated and cannot access warehouse tasks"
        )

    role_name: str = _extract_user_role(actor)
    if role_name not in ALLOWED_TASK_ROLES:
        raise TaskAccessDeniedError(
            "User role does not have permission to access warehouse tasks"
        )

    if role_name in WAREHOUSE_SCOPED_ROLES and actor.warehouse_id is None:
        raise TaskAccessDeniedError(
            "User is not assigned to any warehouse"
        )

    return actor, role_name


def _ensure_actor_can_access_task(
    actor: User,
    role_name: str,
    task: WarehouseTask,
) -> None:
    """
    Enforces warehouse isolation and worker assignment visibility rules:
    - ROOT / ADMIN: access to all warehouses and tasks.
    - WAREHOUSE_MANAGER: access to all tasks within their assigned warehouse.
    - WORKER: access only to tasks in their warehouse that are either assigned
      to them or placed in the general unassigned queue.
    """
    if role_name in WAREHOUSE_SCOPED_ROLES:
        if actor.warehouse_id != task.warehouse_id:
            raise TaskAccessDeniedError(
                "Access denied: task belongs to a different warehouse"
            )

    if role_name == RoleName.WORKER.value:
        assignee_ids: set[int] = {a.user_id for a in task.assignees}
        is_general_queue: bool = len(assignee_ids) == 0
        is_assigned_to_actor: bool = actor.id in assignee_ids
        if not (is_general_queue or is_assigned_to_actor):
            raise TaskAccessDeniedError(
                "Access denied: task is assigned to other storekeeper(s)"
            )


def _default_task_options() -> list[LoaderOption]:
    return [
        # outer join: завдання на відбір не має прихідної накладної
        joinedload(WarehouseTask.inbound_order),
        selectinload(WarehouseTask.assignees),
        selectinload(WarehouseTask.steps).selectinload(WarehouseTaskStep.product),
    ]


async def get_warehouse_task(
    session: AsyncSession,
    task_id: int,
    *,
    options: Sequence[LoaderOption] | None = None,
) -> WarehouseTask | None:
    has_no_custom_options: bool = options is None
    if has_no_custom_options:
        options = _default_task_options()

    task_stmt = (
        select(WarehouseTask)
        .where(WarehouseTask.id == task_id)
        .options(*options)
        .execution_options(populate_existing=True)
    )
    warehouse_task: WarehouseTask | None = await session.scalar(task_stmt)
    return warehouse_task


async def get_warehouse_task_details_for_user(
    session: AsyncSession,
    task_id: int,
    actor_user_id: int,
) -> WarehouseTask:
    """
    Retrieves full task details after verifying user status, role,
    warehouse isolation, and worker assignment visibility.
    """
    actor, role_name = await _load_and_verify_actor(session, actor_user_id)
    task: WarehouseTask | None = await get_warehouse_task(session, task_id)
    if task is None:
        raise TaskNotFoundError(f"Warehouse task with ID {task_id} was not found")

    _ensure_actor_can_access_task(actor, role_name, task)
    return task


async def get_warehouse_tasks_queue(
    session: AsyncSession,
    actor_user_id: int,
    *,
    warehouse_id: int | None = None,
    task_statuses: Sequence[TaskStatus] | None = None,
    active_only: bool = True,
    task_type: TaskType | None = None,
    inbound_order_id: int | None = None,
    assignee_user_id: int | None = None,
    unassigned_only: bool = False,
    search: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[TaskQueueItemRecord], int]:
    """
    Returns a paginated, prioritized task queue with O(1) SQL queries
    and strict RBAC + warehouse isolation.
    """
    actor, role_name = await _load_and_verify_actor(session, actor_user_id)

    effective_warehouse_id: int | None = warehouse_id
    if role_name in WAREHOUSE_SCOPED_ROLES:
        if warehouse_id is not None and warehouse_id != actor.warehouse_id:
            raise TaskAccessDeniedError(
                "Access denied: cannot query tasks of another warehouse"
            )
        effective_warehouse_id = actor.warehouse_id

    if role_name == RoleName.WORKER.value:
        if assignee_user_id is not None and assignee_user_id != actor.id:
            raise TaskAccessDeniedError(
                "Storekeepers cannot filter tasks assigned to other workers"
            )

    filters = []

    if effective_warehouse_id is not None:
        filters.append(WarehouseTask.warehouse_id == effective_warehouse_id)

    if task_statuses:
        filters.append(WarehouseTask.task_status.in_(set(task_statuses)))
    elif active_only:
        filters.append(
            WarehouseTask.task_status.notin_(
                (TaskStatus.COMPLETED, TaskStatus.CANCELED)
            )
        )

    if task_type is not None:
        filters.append(WarehouseTask.task_type == task_type)

    if inbound_order_id is not None:
        filters.append(WarehouseTask.inbound_order_id == inbound_order_id)

    # Visibility & assignee filters
    if role_name == RoleName.WORKER.value:
        if unassigned_only:
            filters.append(~WarehouseTask.assignees.any())
        elif assignee_user_id is not None:
            filters.append(
                WarehouseTask.assignees.any(
                    WarehouseTaskAssignee.user_id == actor.id
                )
            )
        else:
            # Storekeeper queue: tasks assigned to this worker OR unassigned general queue
            filters.append(
                or_(
                    WarehouseTask.assignees.any(
                        WarehouseTaskAssignee.user_id == actor.id
                    ),
                    ~WarehouseTask.assignees.any(),
                )
            )
    else:
        if unassigned_only:
            filters.append(~WarehouseTask.assignees.any())
        elif assignee_user_id is not None:
            filters.append(
                WarehouseTask.assignees.any(
                    WarehouseTaskAssignee.user_id == assignee_user_id
                )
            )

    if search:
        escaped_search = _escape_like_pattern(search.strip())
        search_conditions = [
            InboundOrder.invoice_number.ilike(
                f"%{escaped_search}%", escape="\\"
            ),
            OutboundOrder.invoice_number.ilike(
                f"%{escaped_search}%", escape="\\"
            ),
        ]
        if search.strip().isdigit():
            search_conditions.append(WarehouseTask.id == int(search.strip()))
        filters.append(or_(*search_conditions))

    where_clause = and_(*filters) if filters else True

    # 1. Exact total count query
    count_stmt = (
        select(func.count(WarehouseTask.id))
        .select_from(WarehouseTask)
        # outer join: завдання на відбір має вихідну накладну, а не прихідну
        .outerjoin(InboundOrder, WarehouseTask.inbound_order_id == InboundOrder.id)
        .outerjoin(OutboundOrder, WarehouseTask.outbound_order_id == OutboundOrder.id)
        .where(where_clause)
    )
    total_count: int = (await session.scalar(count_stmt)) or 0
    if total_count == 0 or offset >= total_count:
        return [], total_count

    # 2. Pre-aggregated step metrics subquery (prevents loading all steps/products for list view)
    step_stats_subquery = (
        select(
            WarehouseTaskStep.warehouse_task_id.label("task_id"),
            func.count(WarehouseTaskStep.id).label("total_steps"),
            func.count(WarehouseTaskStep.id)
            .filter(WarehouseTaskStep.step_status == TaskStepStatus.COMPLETED)
            .label("completed_steps"),
            func.coalesce(
                func.sum(WarehouseTaskStep.planned_quantity), Decimal("0.00")
            ).label("total_planned_quantity"),
            func.coalesce(
                func.sum(WarehouseTaskStep.actual_quantity), Decimal("0.00")
            ).label("total_actual_quantity"),
        )
        .group_by(WarehouseTaskStep.warehouse_task_id)
        .subquery()
    )

    is_finished = WarehouseTask.task_status.in_(
        (TaskStatus.COMPLETED, TaskStatus.CANCELED)
    )
    queue_stmt: Select = (
        select(
            WarehouseTask,
            func.coalesce(step_stats_subquery.c.total_steps, 0).label("total_steps"),
            func.coalesce(step_stats_subquery.c.completed_steps, 0).label("completed_steps"),
            func.coalesce(
                step_stats_subquery.c.total_planned_quantity, Decimal("0.00")
            ).label("total_planned_quantity"),
            func.coalesce(
                step_stats_subquery.c.total_actual_quantity, Decimal("0.00")
            ).label("total_actual_quantity"),
        )
        .outerjoin(InboundOrder, WarehouseTask.inbound_order_id == InboundOrder.id)
        .outerjoin(OutboundOrder, WarehouseTask.outbound_order_id == OutboundOrder.id)
        .outerjoin(
            step_stats_subquery,
            WarehouseTask.id == step_stats_subquery.c.task_id,
        )
        .where(where_clause)
        .options(
            selectinload(WarehouseTask.inbound_order),
            selectinload(WarehouseTask.outbound_order),
            selectinload(WarehouseTask.assignees),
        )
        .order_by(
            # Активні завдання - першими; завершені й скасовані (коли їх просять
            # у фільтрі) - після них, найсвіжіші зверху.
            case((is_finished, 1), else_=0),
            case((is_finished, WarehouseTask.completed_at)).desc().nulls_last(),
            WarehouseTask.priority.desc(),
            WarehouseTask.created_at.asc(),
            WarehouseTask.id.asc(),
        )
        .limit(limit)
        .offset(offset)
    )

    rows = (await session.execute(queue_stmt)).all()
    records: list[TaskQueueItemRecord] = [
        TaskQueueItemRecord(
            task=row[0],
            total_steps=int(row.total_steps),
            completed_steps=int(row.completed_steps),
            total_planned_quantity=Decimal(str(row.total_planned_quantity)),
            total_actual_quantity=Decimal(str(row.total_actual_quantity)),
        )
        for row in rows
    ]
    return records, total_count


async def _lock_and_load_inbound_order(
    session: AsyncSession,
    inbound_order_id: int,
) -> InboundOrder:
    """
    Locks the inbound order row (FOR UPDATE) to prevent race conditions.

    Uses `of=InboundOrder` to lock exclusively the order row rather than
    adjacent supplier or product tables (prevents deadlocks in Postgres).
    """
    order_stmt = (
        select(InboundOrder)
        .where(InboundOrder.id == inbound_order_id)
        .options(
            selectinload(InboundOrder.items)
            .selectinload(InboundOrderItem.product),
        )
        .with_for_update(of=InboundOrder)
        .execution_options(populate_existing=True)
    )
    inbound_order: InboundOrder | None = await session.scalar(order_stmt)

    is_order_missing: bool = inbound_order is None
    if is_order_missing:
        raise InboundOrderNotFoundError(
            f"Inbound order with ID {inbound_order_id} was not found"
        )
    return inbound_order


#: Завдання створюється з проведеної, але ще не розміщеної накладної.
#: READY - якщо попереднє завдання скасували і менеджер формує нове.
TASKABLE_ORDER_STATUSES: tuple[OrderStatus, ...] = (OrderStatus.IN_PROGRESS, OrderStatus.READY)


def _ensure_order_confirmed(order: InboundOrder) -> None:
    is_not_confirmed: bool = order.order_status not in TASKABLE_ORDER_STATUSES
    if is_not_confirmed:
        raise InboundOrderNotConfirmedError(
            f"Order {order.invoice_number} has status '{order.order_status.value}'. "
            "Tasks can only be generated from a posted order that is awaiting put-away"
        )

    has_no_items: bool = not order.items
    if has_no_items:
        raise EmptyInboundOrderError(
            f"Order {order.invoice_number} contains no line items"
        )


async def _planned_containers(
    session: AsyncSession,
    order: InboundOrder,
) -> list[LpnContainer]:
    """LPN накладної, які ще чекають розміщення: з них будуються кроки завдання."""

    item_ids: list[int] = [item.id for item in order.items]
    stmt = (
        select(LpnContainer)
        .where(
            LpnContainer.inbound_order_item_id.in_(item_ids),
            LpnContainer.status == LpnStatus.PLANNED,
        )
        .order_by(LpnContainer.id)
    )
    return list((await session.scalars(stmt)).all())


async def _ensure_no_active_task(
    session: AsyncSession,
    inbound_order_id: int,
    invoice_number: str,
) -> None:
    active_task_stmt = (
        select(WarehouseTask.id)
        .where(
            WarehouseTask.inbound_order_id == inbound_order_id,
            WarehouseTask.task_status != TaskStatus.CANCELED,
        )
    )
    existing_task_id: int | None = await session.scalar(active_task_stmt)

    has_active_task: bool = existing_task_id is not None
    if has_active_task:
        raise TaskAlreadyExistsError(
            f"An active task #{existing_task_id} already exists "
            f"for order {invoice_number}",
            existing_task_id=existing_task_id,
        )


async def _validate_assignees(
    session: AsyncSession,
    assignee_user_ids: Sequence[int],
    warehouse_id: int,
) -> None:
    """
    Validates in a single SQL query that all storekeepers exist, are active,
    have the WORKER role, and belong to the order's warehouse.
    """
    requested_ids: set[int] = set(assignee_user_ids)
    users_stmt = (
        select(User)
        .where(User.id.in_(requested_ids))
        .options(joinedload(User.role))
    )
    users: Sequence[User] = (await session.scalars(users_stmt)).all()
    users_by_id: dict[int, User] = {user.id: user for user in users}

    missing_ids: set[int] = requested_ids - set(users_by_id.keys())
    if missing_ids:
        raise InvalidAssigneeError(
            f"Users with IDs {sorted(missing_ids)} were not found"
        )

    for user_id in assignee_user_ids:
        assignee = users_by_id[user_id]
        if not _is_user_active(assignee):
            raise InvalidAssigneeError(
                f"User with ID {user_id} is deactivated and cannot perform tasks"
            )

        user_role = _extract_user_role(assignee)
        is_not_storekeeper: bool = user_role != RoleName.WORKER.value
        if is_not_storekeeper:
            raise InvalidAssigneeError(
                "Put-away tasks can only be assigned to a user with the storekeeper role"
            )
        
        is_different_warehouse = assignee.warehouse_id != warehouse_id
        if is_different_warehouse:
            raise InvalidAssigneeError(
                "The selected storekeeper is assigned to a different warehouse"
            )


async def create_putaway_task_from_inbound_order(
    session: AsyncSession,
    inbound_order_id: int,
    data: PutawayTaskCreate,
    created_by_user_id: int,
    *,
    request: Request | None = None,
) -> WarehouseTask:
    """
    Creates a put-away task from a posted inbound order: one step per LPN container.

    Target shelf and quantity of each step come from the container (the posting
    plan that reserved the space), so the storekeeper puts exactly what was reserved.
    """
    # 1. Pessimistically lock the order row
    locked_order: InboundOrder = await _lock_and_load_inbound_order(
        session, inbound_order_id
    )

    # 2. Verify business status and presence of line items
    _ensure_order_confirmed(locked_order)

    # 3. Ensure no active duplicate task exists
    await _ensure_no_active_task(
        session,
        locked_order.id,
        locked_order.invoice_number,
    )

    assignee_ids: list[int] = list(data.assignee_user_ids) if data.assignee_user_ids else []
    has_assignees: bool = len(assignee_ids) > 0
    if has_assignees:
        await _validate_assignees(
            session,
            assignee_user_ids=assignee_ids,
            warehouse_id=locked_order.warehouse_id,
        )

    # 5. Кроки - LPN, що чекають розміщення; полиця й кількість - з плану проведення
    containers: list[LpnContainer] = await _planned_containers(session, locked_order)
    if not containers:
        raise EmptyInboundOrderError(
            f"Order {locked_order.invoice_number} has no LPN containers awaiting put-away"
        )
    item_by_id = {item.id: item for item in locked_order.items}

    # 6. Order the steps: ABC-пріоритет товару, потім відстань до входу
    candidates: list[StepCandidate] = [
        StepCandidate(
            inbound_order_item_id=container.inbound_order_item_id,
            product_id=item_by_id[container.inbound_order_item_id].product_id,
            target_shelf_id=container.shelf_id,
            planned_quantity=container.quantity,
            lpn_container_id=container.id,
        )
        for container in containers
    ]
    ordered_candidates: list[StepCandidate] = await priority_service.order_steps(
        session,
        locked_order.warehouse_id,
        candidates,
    )

    initial_status = (
        TaskStatus.ASSIGNED if has_assignees else TaskStatus.NEW
    )

    task: WarehouseTask = WarehouseTask(
        warehouse_id=locked_order.warehouse_id,
        inbound_order_id=locked_order.id,
        task_type=TaskType.PUTAWAY,
        task_status=initial_status,
        priority=data.priority,
        created_by_user_id=created_by_user_id,
        notes=data.notes,
    )
    session.add(task)

    try:
        await session.flush()

        steps: list[WarehouseTaskStep] = [
            WarehouseTaskStep(
                warehouse_task_id=task.id,
                inbound_order_item_id=candidate.inbound_order_item_id,
                product_id=candidate.product_id,
                target_shelf_id=candidate.target_shelf_id,
                lpn_container_id=candidate.lpn_container_id,
                planned_quantity=candidate.planned_quantity,
                actual_quantity=Decimal("0.00"),
                package_type=item_by_id[candidate.inbound_order_item_id].package_type,
                step_status=TaskStepStatus.PENDING,
                step_order=index,
            )
            for index, candidate in enumerate(ordered_candidates)
        ]
        session.add_all(steps)
        locked_order.order_status = OrderStatus.READY

        if assignee_ids:
            session.add_all(
                [
                    WarehouseTaskAssignee(
                        warehouse_task_id=task.id,
                        user_id=assignee_id,
                        assigned_at=datetime.now(tz=timezone.utc),
                    )
                    for assignee_id in assignee_ids
                ]
            )

        await audit_crud.create_audit_log(
            session,
            action=AuditEventType.TASK_CREATED,
            user_id=created_by_user_id,
            entity_type=AuditEntityType.WAREHOUSE_TASK,
            entity_id=task.id,
            details={
                "task_type": task.task_type.value,
                "task_status": task.task_status.value,
                "warehouse_id": task.warehouse_id,
                "inbound_order_id": locked_order.id,
                "invoice_number": locked_order.invoice_number,
                "priority": task.priority,
                "assignee_user_ids": assignee_ids,
                "steps_count": len(steps),
            },
            request=request,
            commit=False,
        )

        await session.commit()
    except IntegrityError as e:
        await session.rollback()
        original_error = getattr(e, "orig", None)
        is_unique_violation: bool = bool(
            original_error
            and getattr(original_error, "sqlstate", None) == "23505"
        )
        if is_unique_violation:
            logger.warning(
                "Attempt to create duplicate task for inbound order id=%s by user_id=%s",
                inbound_order_id,
                created_by_user_id,
            )
            raise TaskAlreadyExistsError(
                f"A task has already been created for order {locked_order.invoice_number}"
            ) from e
        raise

    logger.info(
        "Created put-away task task_id=%s for order id=%s (warehouse=%s, created_by=%s)",
        task.id,
        locked_order.id,
        locked_order.warehouse_id,
        created_by_user_id,
    )

    created_task: WarehouseTask | None = await get_warehouse_task(session, task.id)
    if created_task is None:
        raise TaskNotFoundError(f"Warehouse task with ID {task.id} was not found")
    return created_task


# ── Черга комірника та виконання кроків ─────────────────────────────────────


class StepNotFoundError(Exception):
    pass


class StepStateError(Exception):
    pass


class ShelfQrNotFoundError(Exception):
    def __init__(self, qr: str) -> None:
        super().__init__(f"Полицю з QR-кодом {qr!r} не знайдено на цьому складі")
        self.qr = qr


class QrMismatchError(Exception):
    def __init__(self, expected_shelf: Shelf, scanned_shelf: Shelf) -> None:
        super().__init__(
            "QR-код не відповідає цільовій полиці: "
            f"очікували {expected_shelf.code}, відскановано {scanned_shelf.code}"
        )
        self.expected_shelf_code = expected_shelf.code
        self.scanned_shelf_code = scanned_shelf.code


class LpnQrNotFoundError(Exception):
    def __init__(self, qr: str) -> None:
        super().__init__(f"LPN з QR-кодом {qr!r} не знайдено")
        self.qr = qr


class LpnMismatchError(Exception):
    """Відскановано LPN іншого кроку чи іншої накладної."""

    def __init__(self, expected_qr: str, scanned_qr: str) -> None:
        super().__init__(
            "LPN не відповідає кроку: "
            f"очікували {expected_qr}, відскановано {scanned_qr}"
        )
        self.expected_qr = expected_qr
        self.scanned_qr = scanned_qr


SCAN_LPN_FIRST: str = "Спершу відскануйте LPN"
SCAN_SHELF_FIRST: str = "Спершу відскануйте QR полиці"


@dataclass(slots=True, frozen=True)
class LpnScanResult:
    step: WarehouseTaskStep
    container: LpnContainer
    target_shelf: Shelf | None
    target_rack_code: str | None


async def list_warehouse_tasks(
    session: AsyncSession,
    *,
    warehouse_id: int,
    statuses: Sequence[TaskStatus] | None = None,
    user_id: int | None = None,
    only_own_or_queue: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[WarehouseTask], int]:
    """Черга завдань складу.

    ``only_own_or_queue`` - режим комірника: бачить завдання, призначені йому,
    та ще нікому не призначені (загальна черга).
    """

    conditions = [WarehouseTask.warehouse_id == warehouse_id]
    if statuses:
        conditions.append(WarehouseTask.task_status.in_(list(statuses)))

    if only_own_or_queue:
        assigned_to_user = (
            select(WarehouseTaskAssignee.id)
            .where(
                WarehouseTaskAssignee.warehouse_task_id == WarehouseTask.id,
                WarehouseTaskAssignee.user_id == user_id,
            )
            .exists()
        )
        has_any_assignee = (
            select(WarehouseTaskAssignee.id)
            .where(
                WarehouseTaskAssignee.warehouse_task_id == WarehouseTask.id,
            )
            .exists()
        )
        conditions.append(or_(assigned_to_user, ~has_any_assignee))

    total: int = int(
        await session.scalar(
            select(func.count())
            .select_from(WarehouseTask)
            .where(*conditions)
        )
        or 0
    )

    stmt = (
        select(WarehouseTask)
        .where(*conditions)
        .options(*_default_task_options())
        .order_by(
            WarehouseTask.priority.desc(),
            WarehouseTask.created_at.asc(),
            WarehouseTask.id.asc(),
        )
        .limit(limit)
        .offset(offset)
    )
    tasks = list((await session.scalars(stmt)).unique().all())
    return tasks, total


async def get_task_for_user(
    session: AsyncSession,
    task_id: int,
) -> WarehouseTask | None:
    return await get_warehouse_task(session, task_id)


async def start_task(
    session: AsyncSession,
    task: WarehouseTask,
    user_id: int,
) -> WarehouseTask:
    """Комірник бере завдання в роботу."""

    is_finished: bool = task.task_status in (
        TaskStatus.COMPLETED,
        TaskStatus.CANCELED,
    )
    if is_finished:
        raise StepStateError(
            f"Завдання вже у статусі {task.task_status.value} і не може бути розпочате"
        )

    is_assignee: bool = any(
        assignee.user_id == user_id for assignee in task.assignees
    )
    if not is_assignee:
        task.assignees.append(WarehouseTaskAssignee(user_id=user_id))

    if task.task_status != TaskStatus.IN_PROGRESS:
        task.task_status = TaskStatus.IN_PROGRESS
        task.started_at = datetime.now(tz=timezone.utc)

    await session.commit()
    refreshed = await get_warehouse_task(session, task.id)
    assert refreshed is not None
    return refreshed


def _find_step(task: WarehouseTask, step_id: int) -> WarehouseTaskStep:
    step = next((item for item in task.steps if item.id == step_id), None)
    if step is None:
        raise StepNotFoundError(
            f"Крок {step_id} не знайдено в завданні {task.id}"
        )
    return step


async def _next_pending_step(
    task: WarehouseTask,
    after_step: WarehouseTaskStep,
) -> WarehouseTaskStep | None:
    pending = [
        item
        for item in task.steps
        if item.step_status == TaskStepStatus.PENDING and item.id != after_step.id
    ]
    pending.sort(key=lambda item: (item.step_order, item.id))
    return pending[0] if pending else None


async def _next_pending_step_id(
    task: WarehouseTask,
    after_step: WarehouseTaskStep,
) -> int | None:
    """Номер наступного кроку для відповіді на скан (схема чекає id, а не об'єкт)."""

    next_step = await _next_pending_step(task, after_step)
    return next_step.id if next_step is not None else None


def _ensure_task_open(task: WarehouseTask) -> None:
    is_finished: bool = task.task_status in (TaskStatus.COMPLETED, TaskStatus.CANCELED)
    if is_finished:
        raise StepStateError(
            f"Завдання вже у статусі {task.task_status.value}"
        )


def _ensure_step_pending(step: WarehouseTaskStep) -> None:
    if step.step_status != TaskStepStatus.PENDING:
        raise StepStateError(
            f"Крок {step.id} вже у статусі {step.step_status.value}"
        )


def _mark_task_started(task: WarehouseTask) -> None:
    if task.started_at is None:
        task.started_at = datetime.now(tz=timezone.utc)
    if task.task_status in (TaskStatus.NEW, TaskStatus.ASSIGNED):
        task.task_status = TaskStatus.IN_PROGRESS


async def _find_shelf_by_qr(
    session: AsyncSession,
    warehouse_id: int,
    qr: str,
) -> Shelf | None:
    shelf_stmt = (
        select(Shelf)
        .join(Rack, Shelf.rack_id == Rack.id)
        .where(
            Shelf.qr == qr,
            Rack.warehouse_id == warehouse_id,
        )
    )
    return await session.scalar(shelf_stmt)


async def accept_lpn(
    session: AsyncSession,
    task: WarehouseTask,
    step_id: int,
    qr: str,
) -> LpnScanResult:
    """Комірник сканує LPN кроку: контейнер прийнято, далі - QR полиці.

    Повторне сканування того самого LPN нічого не змінює і не є помилкою.
    """

    _ensure_task_open(task)
    step: WarehouseTaskStep = _find_step(task, step_id)
    _ensure_step_pending(step)

    if step.lpn_container_id is None:
        raise StepStateError(
            f"Крок {step_id} не має LPN-контейнера; відскануйте QR полиці"
        )

    container: LpnContainer | None = await session.scalar(
        select(LpnContainer)
        .where(LpnContainer.id == step.lpn_container_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if container is None:
        raise StepStateError(f"LPN-контейнер кроку {step_id} не знайдено")

    if qr != container.qr:
        other: LpnContainer | None = await session.scalar(
            select(LpnContainer).where(LpnContainer.qr == qr)
        )
        if other is not None:
            raise LpnMismatchError(container.qr, qr)
        if await _find_shelf_by_qr(session, task.warehouse_id, qr) is not None:
            raise StepStateError(f"{SCAN_LPN_FIRST}, а потім QR полиці")
        raise LpnQrNotFoundError(qr)

    if step.lpn_accepted_at is None:
        step.lpn_accepted_at = datetime.now(tz=timezone.utc)
        if container.status == LpnStatus.PLANNED:
            container.status = LpnStatus.RECEIVED
        _mark_task_started(task)
        await session.commit()

    target_shelf: Shelf | None = None
    rack_code: str | None = None
    if step.target_shelf_id is not None:
        target_shelf = await session.get(Shelf, step.target_shelf_id)
        if target_shelf is not None:
            rack: Rack | None = await session.get(Rack, target_shelf.rack_id)
            rack_code = rack.code if rack else None

    return LpnScanResult(
        step=step,
        container=container,
        target_shelf=target_shelf,
        target_rack_code=rack_code,
    )


async def scan_step(
    session: AsyncSession,
    task: WarehouseTask,
    step_id: int,
    qr: str,
) -> tuple[WarehouseTaskStep, Shelf, str, int | None]:
    """Перевіряє QR полиці для кроку розміщення.

    Для кроку з LPN полицю сканують лише після LPN, і лише цільову.
    """

    _ensure_task_open(task)
    step: WarehouseTaskStep = _find_step(task, step_id)
    _ensure_step_pending(step)

    has_lpn: bool = step.lpn_container_id is not None
    if has_lpn and step.lpn_accepted_at is None:
        raise StepStateError(SCAN_LPN_FIRST)

    shelf: Shelf | None = await _find_shelf_by_qr(session, task.warehouse_id, qr)
    if shelf is None:
        raise ShelfQrNotFoundError(qr)

    if step.target_shelf_id is not None and step.target_shelf_id != shelf.id:
        expected: Shelf | None = await session.get(Shelf, step.target_shelf_id)
        if expected is not None:
            raise QrMismatchError(expected, shelf)

    if step.target_shelf_id is None:
        if has_lpn:
            raise StepStateError(
                f"Крок {step_id} не має цільової полиці; повідомте менеджера"
            )
        step.target_shelf_id = shelf.id

    if step.shelf_confirmed_at is None:
        step.shelf_confirmed_at = datetime.now(tz=timezone.utc)

    await session.commit()

    rack: Rack | None = await session.get(Rack, shelf.rack_id)
    next_step: WarehouseTaskStep | None = await _next_pending_step(task, step)
    return step, shelf, rack.code if rack else "", next_step.id if next_step else None


async def complete_step(
    session: AsyncSession,
    task: WarehouseTask,
    step_id: int,
    user_id: int,
    actual_quantity: Decimal | None = None,
) -> WarehouseTask:
    """Підтверджує крок: товар LPN зараховується на полицю.

    Коли всі кроки виконані, завдання закривається, а накладна стає «Завершено».
    """

    _ensure_task_open(task)
    _find_step(task, step_id)
    # Блокуємо рядок кроку: два одночасні підтвердження не мають двічі покласти товар.
    step: WarehouseTaskStep = await session.scalar(
        select(WarehouseTaskStep)
        .where(WarehouseTaskStep.id == step_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )

    _ensure_step_pending(step)

    if step.lpn_container_id is not None and step.lpn_accepted_at is None:
        raise StepStateError(SCAN_LPN_FIRST)

    has_no_shelf_scan: bool = step.target_shelf_id is None or step.shelf_confirmed_at is None
    if has_no_shelf_scan:
        raise StepStateError(SCAN_SHELF_FIRST)

    # Часткове розміщення поки не підтримується: кладемо рівно те, що в контейнері.
    planned: Decimal = Decimal(str(step.planned_quantity))
    if actual_quantity is not None and Decimal(str(actual_quantity)) != planned:
        raise StepStateError(
            f"Фактична кількість має дорівнювати кількості в контейнері ({planned}); "
            "про розбіжність повідомте менеджера через «Проблема з кроком»"
        )

    container: LpnContainer | None = None

    if step.lpn_container_id is not None:
        container = await session.scalar(
            select(LpnContainer)
            .where(LpnContainer.id == step.lpn_container_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )

        if container is None:
            raise StepStateError("LPN-контейнер не знайдено")

        if container.status != LpnStatus.RECEIVED:
            raise StepStateError(
                "LPN-контейнер не перебуває у статусі RECEIVED"
            )

    if container is not None:
        await stock_service.store_on_shelf(
            session,
            task.warehouse_id,
            product_id=step.product_id,
            package_type=step.package_type,
            shelf_id=step.target_shelf_id,
            quantity=planned,
            lpn_container_id=container.id,
            user_id=user_id,
            order_id=task.inbound_order_id,
        )

        container.status = LpnStatus.STORED
        container.shelf_id = step.target_shelf_id

    step.actual_quantity = planned
    step.completed_by_user_id = user_id
    step.step_status = TaskStepStatus.COMPLETED
    _mark_task_started(task)

    all_completed: bool = all(
        item.step_status == TaskStepStatus.COMPLETED for item in task.steps
    )
    if all_completed:
        task.task_status = TaskStatus.COMPLETED
        task.completed_at = datetime.now(tz=timezone.utc)
        order: InboundOrder | None = await session.get(InboundOrder, task.inbound_order_id)
        if order is not None and order.order_status in TASKABLE_ORDER_STATUSES:
            order.order_status = OrderStatus.COMPLETED

    await session.commit()
    refreshed = await get_warehouse_task(session, task.id)
    assert refreshed is not None
    return refreshed


async def get_active_task_for_order(
    session: AsyncSession,
    inbound_order_id: int,
) -> WarehouseTask | None:
    """Активне (не скасоване) завдання для прихідної накладної."""

    stmt = (
        select(WarehouseTask)
        .where(
            WarehouseTask.inbound_order_id == inbound_order_id,
            WarehouseTask.task_status != TaskStatus.CANCELED,
        )
        .options(*_default_task_options())
        .order_by(WarehouseTask.id.desc())
        .limit(1)
    )
    return await session.scalar(stmt)


# ── Відбір за вихідною накладною ───────────────────────────────────────────


@dataclass(frozen=True)
class PickPlanStep:
    """Крок відбору: що, звідки і скільки взяти."""

    outbound_order_item_id: int
    product_id: int
    shelf_id: int
    lpn_container_id: int | None
    planned_quantity: Decimal
    # (stock_item_id, кількість) - що саме резервує крок
    reservations: tuple[tuple[int, Decimal], ...] = ()


@dataclass(frozen=True)
class PickTaskPlan:
    steps: list[PickPlanStep]


async def _lock_and_load_outbound_order(
    session: AsyncSession,
    outbound_order_id: int,
) -> OutboundOrder:
    order: OutboundOrder | None = await session.scalar(
        select(OutboundOrder)
        .where(OutboundOrder.id == outbound_order_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if order is None:
        raise OutboundOrderNotFoundError(
            f"Outbound order with ID {outbound_order_id} was not found"
        )
    return order


def _ensure_outbound_pickable(order: OutboundOrder) -> None:
    if order.order_status not in (OrderStatus.DRAFT, OrderStatus.IN_PROGRESS):
        raise OutboundOrderNotPickableError(
            "Відбір неможливий для цієї накладної "
            f"(поточний статус: {order.order_status.value})"
        )


async def _ensure_no_active_pick_task(
    session: AsyncSession,
    outbound_order_id: int,
) -> None:
    stmt = (
        select(WarehouseTask)
        .where(
            WarehouseTask.outbound_order_id == outbound_order_id,
            WarehouseTask.task_status != TaskStatus.CANCELED,
        )
        .with_for_update()
    )
    if await session.scalar(stmt) is not None:
        raise TaskAlreadyExistsError(
            "Для цієї вихідної накладної вже є активне завдання на відбір"
        )


async def _allocate_pick_steps(
    session: AsyncSession,
    order: OutboundOrder,
) -> list[PickPlanStep]:
    """Розкладає позиції накладної по рядках залишку за FIFO і резервує їх.

    Спершу найстаріші LPN, потім залишок без контейнера. З кожного рядка
    береться лише вільне - фізична кількість мінус уже зарезервоване під
    інші незавершені завдання на відбір, - тож один товар не обіцяють двом
    накладним. Рядки блокуються до кінця транзакції: два одночасні
    формування завдань розподіляють залишок по черзі.
    """

    items = list(
        (
            await session.scalars(
                select(OutboundOrderItem)
                .where(OutboundOrderItem.outbound_order_id == order.id)
                .order_by(OutboundOrderItem.id)
            )
        ).all()
    )
    if not items:
        raise EmptyOutboundOrderError("Вихідна накладна не містить позицій")

    product_ids: set[int] = {item.product_id for item in items}
    rows = (
        await session.execute(
            select(StockItem, LpnContainer)
            .outerjoin(LpnContainer, LpnContainer.id == StockItem.lpn_container_id)
            .where(
                StockItem.warehouse_id == order.warehouse_id,
                StockItem.product_id.in_(product_ids),
                StockItem.quantity > 0,
            )
            .order_by(StockItem.id)
            .with_for_update(of=StockItem)
        )
    ).all()
    # LPN на полиці - тільки «stored»; залишок без контейнера береться після всіх LPN.
    stock: list[StockItem] = [
        stock_item
        for stock_item, container in sorted(
            (
                (stock_item, container)
                for stock_item, container in rows
                if container is None or container.status == LpnStatus.STORED
            ),
            key=lambda row: (
                row[1] is None,
                row[1].created_at if row[1] is not None else row[0].created_at,
                row[1].id if row[1] is not None else row[0].id,
            ),
        )
    ]
    reserved = await stock_service.reserved_by_stock_item(
        session, [stock_item.id for stock_item in stock]
    )
    free: dict[int, Decimal] = {
        stock_item.id: Decimal(str(stock_item.quantity)) - reserved.get(stock_item.id, Decimal("0"))
        for stock_item in stock
    }

    # Кілька рядків без LPN на одній полиці - один крок: комірник бере з полиці.
    steps: dict[tuple[int, int, int | None], PickPlanStep] = {}
    for item in items:
        remaining: Decimal = Decimal(str(item.quantity))
        for stock_item in stock:
            if remaining <= 0:
                break
            if (
                stock_item.product_id != item.product_id
                or stock_item.package_type != item.package_type
            ):
                continue
            take: Decimal = min(remaining, free[stock_item.id])
            if take <= 0:
                continue
            free[stock_item.id] -= take
            remaining -= take

            key = (item.id, int(stock_item.shelf_id), stock_item.lpn_container_id)
            previous = steps.get(key)
            steps[key] = PickPlanStep(
                outbound_order_item_id=item.id,
                product_id=item.product_id,
                shelf_id=int(stock_item.shelf_id),
                lpn_container_id=stock_item.lpn_container_id,
                planned_quantity=(previous.planned_quantity if previous else Decimal("0")) + take,
                reservations=(previous.reservations if previous else ()) + ((stock_item.id, take),),
            )

        if remaining > 0:
            raise InsufficientStockError(
                [
                    Shortage(
                        product_id=item.product_id,
                        product_name="",
                        sku_code="",
                        requested=Decimal(str(item.quantity)),
                        available=Decimal(str(item.quantity)) - remaining,
                    )
                ]
            )

    candidates = [
        StepCandidate(
            inbound_order_item_id=step.outbound_order_item_id,
            product_id=step.product_id,
            target_shelf_id=step.shelf_id,
            planned_quantity=step.planned_quantity,
            lpn_container_id=step.lpn_container_id,
        )
        for step in steps.values()
    ]
    ordered = await priority_service.order_steps(
        session, order.warehouse_id, candidates
    )
    return [
        steps[
            (
                candidate.inbound_order_item_id,
                candidate.target_shelf_id,
                candidate.lpn_container_id,
            )
        ]
        for candidate in ordered
    ]


async def create_pick_task_from_outbound_order(
    session: AsyncSession,
    outbound_order_id: int,
    data: PutawayTaskCreate,
    created_by_user_id: int,
    *,
    request: Request | None = None,
) -> WarehouseTask:
    """Створює завдання на відбір для вихідної накладної."""

    order: OutboundOrder = await _lock_and_load_outbound_order(
        session, outbound_order_id
    )
    _ensure_outbound_pickable(order)
    await _ensure_no_active_pick_task(session, outbound_order_id)

    assignee_ids: list[int] = (
        list(data.assignee_user_ids) if data.assignee_user_ids else []
    )
    if assignee_ids:
        await _validate_assignees(
            session,
            assignee_user_ids=assignee_ids,
            warehouse_id=order.warehouse_id,
        )

    plan: list[PickPlanStep] = await _allocate_pick_steps(session, order)

    task = WarehouseTask(
        task_type=TaskType.PICKING,
        outbound_order_id=order.id,
        warehouse_id=order.warehouse_id,
        priority=data.priority,
        notes=data.notes,
        created_by_user_id=created_by_user_id,
    )
    session.add(task)
    await session.flush()

    for index, step in enumerate(plan, start=1):
        session.add(
            WarehouseTaskStep(
                warehouse_task_id=task.id,
                outbound_order_item_id=step.outbound_order_item_id,
                product_id=step.product_id,
                package_type="box",
                target_shelf_id=step.shelf_id,
                lpn_container_id=step.lpn_container_id,
                planned_quantity=step.planned_quantity,
                actual_quantity=Decimal("0.00"),
                step_order=index,
            )
        )
        for stock_item_id, quantity in step.reservations:
            stock_service.reserve_stock(
                session,
                stock_item_id=stock_item_id,
                outbound_order_item_id=step.outbound_order_item_id,
                quantity=quantity,
            )

    has_assignees: bool = len(assignee_ids) > 0
    if has_assignees:
        for user_id in assignee_ids:
            session.add(
                WarehouseTaskAssignee(warehouse_task_id=task.id, user_id=user_id)
            )
        task.task_status = TaskStatus.ASSIGNED

    order.order_status = OrderStatus.IN_PROGRESS
    logger.info(
        "Створено завдання на відбір %s для вихідної накладної %s: %s крок(ів)",
        task.id,
        order.id,
        len(plan),
    )

    try:
        await audit_crud.create_audit_log(
            session,
            action=AuditEventType.TASK_CREATED,
            user_id=created_by_user_id,
            entity_type=AuditEntityType.WAREHOUSE_TASK,
            entity_id=task.id,
            details={
                "task_type": task.task_type.value,
                "task_status": task.task_status.value,
                "warehouse_id": task.warehouse_id,
                "outbound_order_id": order.id,
                "invoice_number": order.invoice_number,
                "priority": task.priority,
                "assignee_user_ids": assignee_ids,
                "steps_count": len(plan),
            },
            request=request,
            commit=False,
        )
        # Проведення вихідної накладної тепер і є формування завдання на відбір;
        # дашборд рахує проведені накладні саме за цією подією.
        await audit_crud.create_audit_log(
            session,
            action=AuditEventType.ORDER_POSTED,
            user_id=created_by_user_id,
            entity_type=AuditEntityType.OUTBOUND_ORDER,
            entity_id=order.id,
            details={
                "invoice_number": order.invoice_number,
                "warehouse_id": order.warehouse_id,
                "task_id": task.id,
            },
            request=request,
            commit=False,
        )

        await session.commit()

    except IntegrityError as error:
        await session.rollback()
        raise TaskAlreadyExistsError(
            "Для цієї вихідної накладної вже є активне завдання на відбір"
        ) from error

    refreshed = await get_warehouse_task(session, task.id)
    assert refreshed is not None
    return refreshed


async def scan_pick_step(
    session: AsyncSession,
    task: WarehouseTask,
    step_id: int,
    qr: str,
) -> tuple[WarehouseTaskStep, Shelf, str, int | None]:
    """Сканування кроку відбору: спершу полиця, потім LPN."""

    step: WarehouseTaskStep | None = next(
        (item for item in task.steps if item.id == step_id), None
    )
    if step is None:
        raise StepNotFoundError(f"Step with ID {step_id} was not found")

    target_shelf: Shelf | None = None
    rack_code: str = ""
    if step.target_shelf_id is not None:
        target_shelf = await session.get(Shelf, step.target_shelf_id)
        if target_shelf is not None and target_shelf.rack_id is not None:
            rack = await session.get(Rack, target_shelf.rack_id)
            rack_code = rack.code if rack is not None else ""

    scanned_shelf: Shelf | None = await _find_shelf_by_qr(
        session, task.warehouse_id, qr
    )

    if scanned_shelf is not None:
        if step.shelf_confirmed_at is not None:
            raise StepStateError("Полицю цього кроку вже підтверджено")
        if target_shelf is None or scanned_shelf.id != target_shelf.id:
            # QrMismatchError приймає полиці, а не текст: раніше тут був TypeError (500).
            scanned_rack = (
                await session.get(Rack, scanned_shelf.rack_id)
                if scanned_shelf.rack_id is not None
                else None
            )
            scanned_label = (
                f"{scanned_rack.code} · {scanned_shelf.code}"
                if scanned_rack is not None
                else scanned_shelf.code
            )
            expected_label = (
                f"{rack_code} · {target_shelf.code}".lstrip(" ·")
                if target_shelf is not None
                else "інша полиця"
            )
            raise StepStateError(
                f"Не та полиця: потрібна {expected_label}, відскановано {scanned_label}"
            )
        step.shelf_confirmed_at = datetime.now(tz=timezone.utc)
        _mark_task_started(task)
        await session.commit()
        return (
            step,
            scanned_shelf,
            rack_code,
            await _next_pending_step_id(task, step),
        )

    container: LpnContainer | None = await session.scalar(
        select(LpnContainer).where(
            LpnContainer.warehouse_id == task.warehouse_id,
            LpnContainer.qr == qr,
        )
    )
    if container is None:
        raise ShelfQrNotFoundError(f"QR {qr!r} не знайдено на цьому складі")

    if step.shelf_confirmed_at is None:
        raise StepStateError("Спершу відскануйте полицю, потім LPN")

    if step.lpn_container_id is not None and container.id != step.lpn_container_id:
        expected_lpn = await session.get(LpnContainer, step.lpn_container_id)
        raise StepStateError(
            "Не той LPN-контейнер: потрібен "
            f"{expected_lpn.qr if expected_lpn is not None else 'інший'}, "
            f"відскановано {container.qr}"
        )
    if step.lpn_accepted_at is not None:
        raise StepStateError("LPN цього кроку вже підтверджено")

    step.lpn_accepted_at = datetime.now(tz=timezone.utc)
    if target_shelf is not None:
        container.shelf_id = container.shelf_id or target_shelf.id
    await session.commit()
    return (
        step,
        target_shelf,
        rack_code,
        await _next_pending_step_id(task, step),
    )


async def complete_pick_step(
    session: AsyncSession,
    task: WarehouseTask,
    step_id: int,
    user_id: int,
    actual_quantity: Decimal | None = None,
) -> WarehouseTask:
    """Списує фактично відібране за кроком і завершує накладну на останньому.

    ``actual_quantity`` - скільки комірник реально взяв: від 0 до планової
    кількості кроку; не вказано - планова. Фактична кількість списується як
    відвантаження, а нестача (планова мінус фактична) - окремою корекцією
    залишку. Контейнер, у якому нічого не лишилось, отримує статус «shipped».
    """

    _ensure_task_open(task)
    _find_step(task, step_id)
    # Блокуємо рядок кроку: два одночасні підтвердження не мають двічі списати товар.
    step: WarehouseTaskStep = await session.scalar(
        select(WarehouseTaskStep)
        .where(WarehouseTaskStep.id == step_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if step.step_status == TaskStepStatus.COMPLETED:
        raise StepStateError("Цей крок уже підтверджено")
    if step.shelf_confirmed_at is None:
        raise StepStateError("Спершу відскануйте полицю цього кроку")
    if step.lpn_container_id is not None and step.lpn_accepted_at is None:
        raise StepStateError("Спершу відскануйте LPN цього кроку")

    planned: Decimal = Decimal(str(step.planned_quantity))
    quantity: Decimal = (
        planned if actual_quantity is None else Decimal(str(actual_quantity))
    )
    if quantity > planned:
        raise StepStateError(
            f"Фактична кількість не може перевищувати заплановану ({planned})"
        )

    # Резерв кроку більше не потрібен: відібране списується, нестача - корекцією.
    if step.outbound_order_item_id is not None:
        await stock_service.release_step_reservation(
            session,
            outbound_order_item_id=step.outbound_order_item_id,
            product_id=step.product_id,
            shelf_id=step.target_shelf_id,
            lpn_container_id=step.lpn_container_id,
        )

    if quantity > 0:
        try:
            await stock_service.pick_from_shelf(
                session,
                task.warehouse_id,
                product_id=step.product_id,
                package_type=step.package_type or "box",
                shelf_id=step.target_shelf_id,
                quantity=quantity,
                lpn_container_id=step.lpn_container_id,
                user_id=user_id,
                order_id=task.outbound_order_id,
            )
        except stock_service.InsufficientStockError as error:
            available = error.shortages[0].available if error.shortages else Decimal("0")
            raise StepStateError(
                f"На полиці за обліком лише {available}; "
                "вкажіть фактично відібрану кількість"
            ) from error

    # Чого не знайшли на полиці, того там і немає: списуємо різницю корекцією,
    # щоб залишок за обліком збігся з полицею і не потрапив у наступний відбір.
    written_off: Decimal = await stock_service.write_off_pick_shortage(
        session,
        task.warehouse_id,
        product_id=step.product_id,
        package_type=step.package_type or "box",
        shelf_id=step.target_shelf_id,
        quantity=planned - quantity,
        lpn_container_id=step.lpn_container_id,
        user_id=user_id,
    )

    if step.lpn_container_id is not None:
        container: LpnContainer | None = await session.scalar(
            select(LpnContainer)
            .where(LpnContainer.id == step.lpn_container_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if container is not None:
            left: Decimal = max(
                Decimal("0"),
                Decimal(str(container.quantity)) - quantity - written_off,
            )
            container.quantity = left
            if left == 0:
                container.status = LpnStatus.SHIPPED

    step.actual_quantity = quantity
    step.completed_by_user_id = user_id
    step.step_status = TaskStepStatus.COMPLETED
    step.completed_at = datetime.now(tz=timezone.utc)
    _mark_task_started(task)

    pending: WarehouseTaskStep | None = await _next_pending_step(task, step)
    if pending is None:
        task.task_status = TaskStatus.COMPLETED
        task.completed_at = datetime.now(tz=timezone.utc)
        await _complete_outbound_order(session, task)

    await session.commit()
    refreshed = await get_warehouse_task(session, task.id)
    assert refreshed is not None
    return refreshed


async def _complete_outbound_order(
    session: AsyncSession,
    task: WarehouseTask,
) -> None:
    if task.outbound_order_id is None:
        return
    order: OutboundOrder | None = await session.get(
        OutboundOrder, task.outbound_order_id
    )
    if order is None:
        return
    order.order_status = OrderStatus.COMPLETED


async def get_active_task_for_outbound_order(
    session: AsyncSession,
    outbound_order_id: int,
) -> WarehouseTask | None:
    """Активне (не скасоване) завдання для вихідної накладної."""

    stmt = (
        select(WarehouseTask)
        .where(
            WarehouseTask.outbound_order_id == outbound_order_id,
            WarehouseTask.task_status != TaskStatus.CANCELED,
        )
        .options(*_default_task_options())
        .order_by(WarehouseTask.id.desc())
        .limit(1)
    )
    return await session.scalar(stmt)
