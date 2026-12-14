
from __future__ import annotations

from fastapi import Request

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import AuditEventType, AuditEntityType, LpnStatus, OrderStatus
from app.orders.models import InboundOrder, OutboundOrder
from app.stock import service as stock_service
from app.logs.crud import create_audit_log

class OrderCannotBePostedError(Exception):
    pass

async def _lock_order_status(
    session: AsyncSession,
    order_id: int,
    model: type[InboundOrder] | type[OutboundOrder],
) -> OrderStatus:
    
    status = await session.scalar(
        select(model.order_status)
        .where(model.id == order_id)
        .with_for_update()
    )
    if status is None:
        raise OrderCannotBePostedError(f"Накладну {order_id} не знайдено")
    return status

class OrderCannotBeCanceledError(Exception):
    pass


async def _create_lpn_containers(
    session: AsyncSession,
    order: InboundOrder,
    placements: list[stock_service.ShelfPlacement],
) -> None:
    """Кожна частка плану розміщення - LPN-контейнер з власним QR, що резервує місце на полиці."""

    items_by_key = {
        (item.product_id, item.package_type): item for item in order.items
    }
    for placement in placements:
        item = items_by_key.get((placement.product_id, placement.package_type))
        if item is None:
            continue
        await stock_service.create_lpn_container(
            session,
            order.warehouse_id,
            inbound_order_item_id=item.id,
            shelf_id=placement.shelf_id,
            quantity=placement.quantity,
            status=LpnStatus.PLANNED,
        )


def _ensure_draft(order_status: OrderStatus, invoice_number: str) -> None:
    if order_status != OrderStatus.DRAFT:
        raise OrderCannotBePostedError(
            f"Накладну {invoice_number} не можна провести: "
            f"статус «{order_status.value}» (провести можна лише чернетку)"
        )

async def post_inbound_order(
    session: AsyncSession,
    order: InboundOrder,
    user_id: int,
    placements: list[stock_service.ShelfPlacement] | None = None,
    request: Request | None = None,
) -> InboundOrder:
    """Проводить прихідну накладну: резервує місце на полицях і створює LPN.

    Товар на полиці ще не зараховується - це робить комірник, підтверджуючи
    крок розміщення (скан LPN, потім QR полиці). Накладна переходить у
    «В обробці». placements - якщо передано, сюди потрапить план розміщення.
    """
    status = await _lock_order_status(session, order.id, InboundOrder)
    _ensure_draft(status, order.invoice_number)

    items = [
        (item.product_id, Decimal(str(item.quantity)), item.package_type)
        for item in order.items
    ]
    if not items:
        raise OrderCannotBePostedError("Накладна без позицій не може бути проведена")

    plan, shortages = await stock_service.plan_incoming(
        session, order.warehouse_id, items, lock=True
    )
    if shortages:
        raise stock_service.InsufficientCapacityError(shortages)

    if placements is not None:
        placements.extend(plan)
    await _create_lpn_containers(session, order, plan)

    order.order_status = OrderStatus.IN_PROGRESS
    await create_audit_log(
        session,
        action=AuditEventType.ORDER_POSTED,
        user_id=user_id,
        entity_type=AuditEntityType.INBOUND_ORDER,
        entity_id=order.id,
        details={
            "invoice_number": order.invoice_number,
            "warehouse_id": order.warehouse_id,
            "lpn_count": len(plan),
        },
        request=request,
        commit=False,
    )
    await session.commit()
    return order


async def cancel_posted_inbound_order(
    session: AsyncSession,
    order: InboundOrder,
    *,
    user_id: int | None = None,
    request: Request | None = None,
) -> InboundOrder:
    """Скасовує проведену, але ще не розміщену накладну.

    Завдання комірника скасовується, LPN - теж, резерв місця на полицях
    звільняється. Якщо хоч один контейнер уже на полиці, скасувати не можна:
    залишок уже зараховано.
    """
    from app.core.enums import TaskStatus, TaskStepStatus
    from app.orders.models import InboundOrderItem
    from app.stock.models import LpnContainer
    from app.tasks.models import WarehouseTask, WarehouseTaskStep

    status = await _lock_order_status(session, order.id, InboundOrder)
    if status not in (OrderStatus.IN_PROGRESS, OrderStatus.READY):
        raise OrderCannotBeCanceledError(
            f"Накладна {order.invoice_number} у статусі «{status.value}» - "
            "скасувати як проведену її не можна"
        )

    containers = list(
        (
            await session.scalars(
                select(LpnContainer)
                .join(InboundOrderItem, LpnContainer.inbound_order_item_id == InboundOrderItem.id)
                .where(InboundOrderItem.inbound_order_id == order.id)
                .with_for_update(of=LpnContainer)
            )
        ).all()
    )
    stored = [container.qr for container in containers if container.status == LpnStatus.STORED]
    if stored:
        raise OrderCannotBeCanceledError(
            f"Накладну {order.invoice_number} не можна скасувати: "
            f"контейнери {', '.join(stored)} уже розміщені на полицях"
        )

    for container in containers:
        container.status = LpnStatus.CANCELED

    tasks = list(
        (
            await session.scalars(
                select(WarehouseTask)
                .where(
                    WarehouseTask.inbound_order_id == order.id,
                    WarehouseTask.task_status != TaskStatus.CANCELED,
                )
                .with_for_update()
            )
        ).all()
    )
    for task in tasks:
        task.task_status = TaskStatus.CANCELED
    if tasks:
        steps = (
            await session.scalars(
                select(WarehouseTaskStep).where(
                    WarehouseTaskStep.warehouse_task_id.in_([task.id for task in tasks]),
                    WarehouseTaskStep.step_status == TaskStepStatus.PENDING,
                )
            )
        ).all()
        for step in steps:
            step.step_status = TaskStepStatus.CANCELED

    order.order_status = OrderStatus.CANCELED
    await create_audit_log(
        session,
        action=AuditEventType.ORDER_CANCELLED,
        user_id=user_id,
        entity_type=AuditEntityType.INBOUND_ORDER,
        entity_id=order.id,
        details={
            "invoice_number": order.invoice_number,
            "warehouse_id": order.warehouse_id,
            "canceled_containers": len(containers),
        },
        request=request,
        commit=False,
    )
    await session.commit()
    return order

async def cancel_posted_outbound_order(
    session: AsyncSession,
    order: OutboundOrder,
    *,
    user_id: int | None = None,
    request: Request | None = None,
) -> OutboundOrder:
    """Скасовує вихідну накладну, по якій уже сформовано завдання на відбір.

    Завдання і його кроки скасовуються, резерв товару звільняється. Якщо хоч
    один крок уже виконано, скасувати не можна: товар уже списано з полиць.
    """
    from app.core.enums import TaskStatus, TaskStepStatus
    from app.tasks.models import WarehouseTask, WarehouseTaskStep

    status = await _lock_order_status(session, order.id, OutboundOrder)
    if status not in (OrderStatus.IN_PROGRESS, OrderStatus.READY):
        raise OrderCannotBeCanceledError(
            f"Накладна {order.invoice_number} у статусі «{status.value}» - "
            "скасувати як проведену її не можна"
        )

    tasks = list(
        (
            await session.scalars(
                select(WarehouseTask)
                .where(
                    WarehouseTask.outbound_order_id == order.id,
                    WarehouseTask.task_status != TaskStatus.CANCELED,
                )
                .with_for_update()
            )
        ).all()
    )
    task_ids = [task.id for task in tasks]
    steps = (
        list(
            (
                await session.scalars(
                    select(WarehouseTaskStep)
                    .where(WarehouseTaskStep.warehouse_task_id.in_(task_ids))
                    .with_for_update()
                )
            ).all()
        )
        if task_ids
        else []
    )
    if any(step.step_status == TaskStepStatus.COMPLETED for step in steps):
        raise OrderCannotBeCanceledError(
            f"Накладну {order.invoice_number} не можна скасувати: "
            "частину товару вже відібрано з полиць"
        )

    for task in tasks:
        task.task_status = TaskStatus.CANCELED
    for step in steps:
        if step.step_status == TaskStepStatus.PENDING:
            step.step_status = TaskStepStatus.CANCELED
    await stock_service.release_order_reservations(
        session, [item.id for item in order.items]
    )

    order.order_status = OrderStatus.CANCELED
    await create_audit_log(
        session,
        action=AuditEventType.ORDER_CANCELLED,
        user_id=user_id,
        entity_type=AuditEntityType.OUTBOUND_ORDER,
        entity_id=order.id,
        details={
            "invoice_number": order.invoice_number,
            "warehouse_id": order.warehouse_id,
            "canceled_tasks": len(tasks),
        },
        request=request,
        commit=False,
    )
    await session.commit()
    return order


async def post_outbound_order(
    session: AsyncSession,
    order: OutboundOrder,
    user_id: int,
    *,
    request: Request | None = None,
) -> OutboundOrder:
    
    status = await _lock_order_status(session, order.id, OutboundOrder)
    _ensure_draft(status, order.invoice_number)

    items = [
        (item.product_id, Decimal(str(item.quantity)), item.package_type)
        for item in order.items
    ]
    if not items:
        raise OrderCannotBePostedError("Накладна без позицій не може бути проведена")

    await stock_service.remove_outgoing(
        session,
        order.warehouse_id,
        items,
        user_id=user_id,
        order_id=order.id,
    )

    order.order_status = OrderStatus.COMPLETED
    await create_audit_log(
        session,
        action=AuditEventType.ORDER_POSTED,
        user_id=user_id,
        entity_type=AuditEntityType.OUTBOUND_ORDER,
        entity_id=order.id,
        details={
            "invoice_number": order.invoice_number,
            "warehouse_id": order.warehouse_id,
            "items_count": len(items),
        },
        request=request,
        commit=False,
    )
    await session.commit()
    return order
