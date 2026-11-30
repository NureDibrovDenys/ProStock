from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from logging import Logger

from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload
from sqlalchemy.orm.interfaces import LoaderOption

from app.core.enums import (
    OrderStatus,
    RoleName,
    ShelfStatus,
    TaskStatus,
    TaskStepStatus,
    TaskType,
)
from app.orders.crud import InboundOrderNotFoundError
from app.orders.models import InboundOrder, InboundOrderItem
from app.stock.models import StockItem
from app.tasks.models import WarehouseTask, WarehouseTaskAssignee, WarehouseTaskStep
from app.tasks.schemas import PutawayTaskCreate, WarehouseTaskCompleteRequest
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


class InvalidStepOverrideError(Exception):
    pass


class TaskNotFoundError(Exception):
    pass


class TaskAccessDeniedError(Exception):
    pass


class TaskInvalidStateError(Exception):
    pass


class TaskCompletionValidationError(Exception):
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


def _extract_user_role(user: User) -> str:
    role_obj = getattr(user, "role", None)
    role_name = getattr(role_obj, "name", role_obj)
    return str(role_name) if role_name is not None else ""


def _is_user_active(user: User) -> bool:
    if not getattr(user, "is_active", True):
        return False
    status_val = getattr(user, "status", None)
    if status_val is not None and str(status_val).lower() != "active":
        return False
    return True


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
        joinedload(
            WarehouseTask.inbound_order,
            innerjoin=True,
        ),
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
            )
        ]
        if search.strip().isdigit():
            search_conditions.append(WarehouseTask.id == int(search.strip()))
        filters.append(or_(*search_conditions))

    where_clause = and_(*filters) if filters else True

    # 1. Exact total count query
    count_stmt = (
        select(func.count(WarehouseTask.id))
        .select_from(WarehouseTask)
        .join(InboundOrder, WarehouseTask.inbound_order_id == InboundOrder.id)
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
        .join(InboundOrder, WarehouseTask.inbound_order_id == InboundOrder.id)
        .outerjoin(
            step_stats_subquery,
            WarehouseTask.id == step_stats_subquery.c.task_id,
        )
        .where(where_clause)
        .options(
            joinedload(
                WarehouseTask.inbound_order,
                innerjoin=True
            ),
            selectinload(WarehouseTask.assignees),
        )
        .order_by(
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


async def _log_task_completion(
    session: AsyncSession,
    *,
    task: WarehouseTask,
    actor: User,
    role_name: str,
    completed_at: datetime
) -> None:
    """
    Records structured audit information about who completed the task and when.
    Executed inside the active DB transaction prior to commit.
    """
    completed_at_iso: str = completed_at.isoformat()
    action_description: str = (
        f"TASK COMPLETED: task_id={task.id}, "
        f"inbound_order_id={task.inbound_order.id}, "
        f"completed_by_user_id={actor.id}, "
        f"completed_at={completed_at_iso}"
    )
    
    logger.info(
        "Task completed: task_id=%s warehouse_id=%s inbound_order_id=%s "
        "completed_by_user_id=%s role=%s completed_at=%s",
        task.id,
        task.warehouse_id,
        task.inbound_order_id,
        actor.id,
        role_name,
        completed_at_iso,
        extra={
            "event": "warehouse_task_completed",
            "task_id": task.id,
            "warehouse_id": task.warehouse_id,
            "inbound_order_id": task.inbound_order_id,
            "completed_by_user_id": actor.id,
            "actor_role": role_name,
            "completed_at": completed_at_iso,
        }
    )


async def complete_warehouse_task(
    session: AsyncSession,
    task_id: int,
    actor_user_id: int,
    data: WarehouseTaskCompleteRequest,
) -> WarehouseTask:
    """
    Atomically completes a warehouse put-away task with pessimistic locking,
    role & warehouse verification, shelf validation, and inventory stock updates.
    """
    actor, role_name = await _load_and_verify_actor(session, actor_user_id)

    # 1. Pessimistically lock the task row to prevent concurrent double-completion
    lock_task_stmt = (
        select(WarehouseTask)
        .where(WarehouseTask.id == task_id)
        .options(
            joinedload(WarehouseTask.inbound_order, innerjoin=True),
            selectinload(WarehouseTask.assignees),
            selectinload(WarehouseTask.steps).selectinload(WarehouseTaskStep.product),
        )
        .with_for_update(of=WarehouseTask)
        .execution_options(populate_existing=True)
    )
    task: WarehouseTask | None = await session.scalar(lock_task_stmt)

    if task is None:
        raise TaskNotFoundError(f"Warehouse task with ID {task_id} was not found")

    # 2. Verify warehouse isolation & worker assignment
    _ensure_actor_can_access_task(actor, role_name, task)

    # 3. Verify task lifecycle state
    if task.task_status == TaskStatus.COMPLETED:
        raise TaskInvalidStateError(
            f"Warehouse task #{task.id} has already been completed"
        )
    if task.task_status == TaskStatus.CANCELED:
        raise TaskInvalidStateError(
            f"Warehouse task #{task.id} is canceled and cannot be completed"
        )

    if not task.steps:
        raise TaskCompletionValidationError(
            f"Warehouse task #{task.id} has no steps to complete"
        )

    steps_by_id: dict[int, WarehouseTaskStep] = {
        step.id: step for step in task.steps
    }

    # Resolve final (actual_quantity, target_shelf_id) per step
    resolved_step_updates: dict[int, tuple[Decimal, int | None]] = {}

    if data.steps is not None:
        submitted_step_ids: set[int] = {item.step_id for item in data.steps}
        foreign_step_ids: set[int] = submitted_step_ids - set(steps_by_id.keys())
        if foreign_step_ids:
            raise TaskCompletionValidationError(
                f"Step IDs {sorted(foreign_step_ids)} do not belong to task #{task.id}"
            )

        for item in data.steps:
            step = steps_by_id[item.step_id]
            resolved_shelf_id = (
                item.target_shelf_id
                if item.target_shelf_id is not None
                else step.target_shelf_id
            )
            if item.actual_quantity > Decimal("0.00") and resolved_shelf_id is None:
                raise TaskCompletionValidationError(
                    f"Target shelf ID is required for step #{step.id} "
                    f"when actual_quantity > 0"
                )
            resolved_step_updates[step.id] = (item.actual_quantity, resolved_shelf_id)

        # Ensure any steps omitted from payload were already completed beforehand
        unsubmitted_step_ids: set[int] = set(steps_by_id.keys()) - submitted_step_ids
        for omitted_id in unsubmitted_step_ids:
            omitted_step = steps_by_id[omitted_id]
            if omitted_step.step_status != TaskStepStatus.COMPLETED:
                raise TaskCompletionValidationError(
                    f"Step #{omitted_step.id} is still '{omitted_step.step_status.value}'. "
                    "All steps must be provided or already completed"
                )
            if (
                omitted_step.actual_quantity > Decimal("0.00")
                and omitted_step.target_shelf_id is None
            ):
                raise TaskCompletionValidationError(
                    f"Completed step #{omitted_step.id} is missing target_shelf_id"
                )
            resolved_step_updates[omitted_step.id] = (
                omitted_step.actual_quantity,
                omitted_step.target_shelf_id,
            )
    else:
        for step in task.steps:
            if step.step_status == TaskStepStatus.COMPLETED:
                if (
                    step.actual_quantity > Decimal("0.00")
                    and step.target_shelf_id is None
                ):
                    raise TaskCompletionValidationError(
                        f"Step #{step.id} is missing target_shelf_id"
                    )
                resolved_step_updates[step.id] = (
                    step.actual_quantity,
                    step.target_shelf_id,
                )
            elif data.confirm_planned_quantities:
                if step.target_shelf_id is None:
                    raise TaskCompletionValidationError(
                        f"Cannot auto-confirm step #{step.id}: target_shelf_id is not assigned"
                    )
                resolved_step_updates[step.id] = (
                    step.planned_quantity,
                    step.target_shelf_id,
                )
            else:
                raise TaskCompletionValidationError(
                    f"Step #{step.id} is not completed yet. Provide step results "
                    "or set confirm_planned_quantities=True"
                )

    # 4. Validate and lock all target shelves in deterministic ID order (prevents deadlocks)
    required_shelf_ids: set[int] = {
        shelf_id
        for actual_qty, shelf_id in resolved_step_updates.values()
        if actual_qty > Decimal("0.00") and shelf_id is not None
    }

    locked_shelves_by_id: dict[int, Shelf] = {}
    if required_shelf_ids:
        sorted_shelf_ids: list[int] = sorted(required_shelf_ids)
        shelves_stmt = (
            select(Shelf)
            .join(Rack, Shelf.rack_id == Rack.id)
            .where(
                Shelf.id.in_(sorted_shelf_ids),
                Rack.warehouse_id == task.warehouse_id,
                Shelf.status == ShelfStatus.ACTIVE,
            )
            .order_by(Shelf.id.asc())
            .with_for_update(of=Shelf)
        )
        locked_shelves = (await session.scalars(shelves_stmt)).all()
        locked_shelves_by_id = {shelf.id: shelf for shelf in locked_shelves}

        invalid_shelf_ids: set[int] = required_shelf_ids - set(locked_shelves_by_id.keys())
        if invalid_shelf_ids:
            raise TaskCompletionValidationError(
                f"Target shelves {sorted(invalid_shelf_ids)} were not found, "
                f"are inactive, or belong to another warehouse"
            )

    # 5. Aggregate placed quantities per (shelf_id, product_id) and update StockItem rows
    stock_deltas: dict[tuple[int, int], Decimal] = defaultdict(lambda: Decimal("0.00"))
    for step_id, (actual_qty, shelf_id) in resolved_step_updates.items():
        if actual_qty > Decimal("0.00") and shelf_id is not None:
            step = steps_by_id[step_id]
            stock_deltas[(shelf_id, step.product_id)] += actual_qty

    if stock_deltas:
        target_product_ids: list[int] = sorted({pid for _, pid in stock_deltas.keys()})
        target_stock_shelf_ids: list[int] = sorted({sid for sid, _ in stock_deltas.keys()})

        existing_stock_stmt = (
            select(StockItem)
            .where(
                StockItem.shelf_id.in_(target_stock_shelf_ids),
                StockItem.product_id.in_(target_product_ids),
            )
            .order_by(StockItem.id.asc())
            .with_for_update(of=StockItem)
        )
        existing_stock_rows = (await session.scalars(existing_stock_stmt)).all()

        stock_by_pair: dict[tuple[int, int], StockItem] = {}
        for stock_row in existing_stock_rows:
            pair = (stock_row.shelf_id, stock_row.product_id)
            if pair not in stock_by_pair:
                stock_by_pair[pair] = stock_row

        for (shelf_id, product_id), delta_qty in sorted(stock_deltas.items()):
            existing_stock = stock_by_pair.get((shelf_id, product_id))
            if existing_stock is not None:
                existing_stock.quantity = existing_stock.quantity + delta_qty
            else:
                session.add(
                    StockItem(
                        product_id=product_id,
                        shelf_id=shelf_id,
                        quantity=delta_qty,
                    )
                )

            shelf_obj = locked_shelves_by_id.get(shelf_id)
            if shelf_obj is not None and hasattr(shelf_obj, "is_occupied"):
                shelf_obj.is_occupied = True

    # 6. Persist step and task completion states
    now: datetime = datetime.now(timezone.utc)
    for step_id, (actual_qty, shelf_id) in resolved_step_updates.items():
        step = steps_by_id[step_id]
        step.actual_quantity = actual_qty
        if shelf_id is not None:
            step.target_shelf_id = shelf_id
        step.completed_by_user_id = actor.id
        step.step_status = TaskStepStatus.COMPLETED

    # If a storekeeper picked up an unassigned task from the general queue, record them
    if role_name == RoleName.WORKER.value and not task.assignees:
        session.add(
            WarehouseTaskAssignee(
                warehouse_task_id=task.id,
                user_id=actor.id,
            )
        )

    if task.started_at is None:
        task.started_at = now
    task.completed_at = now
    task.task_status = TaskStatus.COMPLETED

    if data.completion_notes:
        if task.notes:
            task.notes = f"{task.notes}\n[Completion note]: {data.completion_notes}"
        else:
            task.notes = data.completion_notes
    
    await _log_task_completion(
        session,
        task=task,
        actor=actor,
        role_name=role_name,
        completed_at=now,
    )
    
    await session.commit()

    completed_task: WarehouseTask | None = await get_warehouse_task(session, task.id)
    if completed_task is None:
        raise TaskNotFoundError(f"Warehouse task with ID {task_id} was not found")
    return completed_task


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


def _ensure_order_confirmed(order: InboundOrder) -> None:
    is_not_confirmed: bool = order.order_status != OrderStatus.COMPLETED
    if is_not_confirmed:
        raise InboundOrderNotConfirmedError(
            f"Order {order.invoice_number} has status '{order.order_status.value}'. "
            "Tasks can only be generated from a confirmed order"
        )

    has_no_items: bool = not order.items
    if has_no_items:
        raise EmptyInboundOrderError(
            f"Order {order.invoice_number} contains no line items"
        )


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
        if user_role != RoleName.WORKER.value:
            raise InvalidAssigneeError(
                f"User with ID {user_id} does not have the storekeeper role"
            )

        if assignee.warehouse_id != warehouse_id:
            raise InvalidAssigneeError(
                f"Storekeeper with ID {user_id} is assigned to a different warehouse"
            )


async def _resolve_target_shelves(
    session: AsyncSession,
    order: InboundOrder,
    data: PutawayTaskCreate,
) -> dict[int, int | None]:
    """
    Determines target shelves for all order items without N+1 queries.
    """
    order_item_ids: set[int] = {item.id for item in order.items}
    manual_map: dict[int, int] = {}

    has_step_overrides: bool = bool(data.step_overrides)
    if has_step_overrides:
        for override in data.step_overrides:
            is_foreign_item = (
                override.inbound_order_item_id not in order_item_ids
            )
            if is_foreign_item:
                raise InvalidStepOverrideError(
                    f"Item ID {override.inbound_order_item_id} "
                    f"does not belong to order {order.invoice_number}"
                )
            manual_map[override.inbound_order_item_id] = override.target_shelf_id

        requested_shelf_ids: set[int] = set(manual_map.values())
        valid_shelves_stmt = (
            select(Shelf.id)
            .join(Rack, Shelf.rack_id == Rack.id)
            .where(
                Shelf.id.in_(requested_shelf_ids),
                Rack.warehouse_id == order.warehouse_id,
                Shelf.status == ShelfStatus.ACTIVE,
            )
        )
        valid_shelves_result = await session.scalars(valid_shelves_stmt)
        valid_shelf_ids: set[int] = set(valid_shelves_result.all())
        invalid_shelves: set[int] = requested_shelf_ids - valid_shelf_ids

        if invalid_shelves:
            raise InvalidStepOverrideError(
                f"Shelves {sorted(invalid_shelves)} were not found, are inactive, "
                f"or belong to another warehouse"
            )

    unresolved_product_ids: set[int] = {
        item.product_id
        for item in order.items
        if item.id not in manual_map
    }
    suggested_shelf_by_product: dict[int, int] = {}

    if unresolved_product_ids:
        stock_shelves_stmt = (
            select(
                StockItem.product_id,
                StockItem.shelf_id,
                func.sum(StockItem.quantity).label("total_quantity"),
            )
            .join(Shelf, StockItem.shelf_id == Shelf.id)
            .join(Rack, Shelf.rack_id == Rack.id)
            .where(
                Rack.warehouse_id == order.warehouse_id,
                Shelf.status == ShelfStatus.ACTIVE,
                StockItem.product_id.in_(unresolved_product_ids),
                StockItem.quantity > 0,
            )
            .group_by(
                StockItem.product_id,
                StockItem.shelf_id,
            )
            .order_by(
                StockItem.product_id,
                func.sum(StockItem.quantity).desc(),
            )
        )
        stock_shelf_rows = (await session.execute(stock_shelves_stmt)).all()
        for row in stock_shelf_rows:
            if row.product_id not in suggested_shelf_by_product:
                suggested_shelf_by_product[row.product_id] = row.shelf_id

    resolved_shelves: dict[int, int | None] = {}
    for item in order.items:
        if item.id in manual_map:
            resolved_shelves[item.id] = manual_map[item.id]
        else:
            resolved_shelves[item.id] = suggested_shelf_by_product.get(item.product_id)

    return resolved_shelves


async def create_putaway_task_from_inbound_order(
    session: AsyncSession,
    inbound_order_id: int,
    data: PutawayTaskCreate,
    created_by_user_id: int,
) -> WarehouseTask:
    """
    Creates a put-away task from a confirmed inbound order.
    """
    locked_order: InboundOrder = await _lock_and_load_inbound_order(
        session, inbound_order_id
    )
    _ensure_order_confirmed(locked_order)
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

    target_shelves_by_item: dict[int, int | None] = (
        await _resolve_target_shelves(session, locked_order, data)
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

        if has_assignees:
            session.add_all(
                [
                    WarehouseTaskAssignee(
                        warehouse_task_id=task.id,
                        user_id=assignee_id,
                    )
                    for assignee_id in assignee_ids
                ]
            )

        steps: list[WarehouseTaskStep] = [
            WarehouseTaskStep(
                warehouse_task_id=task.id,
                inbound_order_item_id=item.id,
                product_id=item.product_id,
                target_shelf_id=target_shelves_by_item.get(item.id),
                planned_quantity=item.quantity,
                actual_quantity=Decimal("0.00"),
                package_type=item.package_type,
                step_status=TaskStepStatus.PENDING,
            )
            for item in locked_order.items
        ]
        session.add_all(steps)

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
