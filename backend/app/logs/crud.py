from __future__ import annotations

from datetime import datetime
from ipaddress import ip_address as parse_ip
from typing import Any

from fastapi import Request
from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.enums import AuditEventType, AuditEntityType, StockMovementType
from app.logs.models import AuditLog
from app.products.models import Product
from app.stock.models import StockMovement, LpnContainer
from app.users.models import User
from app.orders.models import InboundOrder, InboundOrderItem
from app.warehouses.models import Rack, Shelf

_SENSITIVE_KEYS: frozenset[str] = frozenset({
    "password",
    "current_password",
    "new_password",
    "old_password",
    "password_hash",
    "token",
    "access_token",
    "refresh_token",
    "token_hash",
    "secret",
    "authorization",
})


def _sanitize_details(data: Any, depth: int = 0) -> Any:
    """
    Masks sensitive fields before saving to JSONB (OWASP A02).
    """
    is_max_depth_exceeded: bool = depth > 5
    if is_max_depth_exceeded:
        return "[TRUNCATED]"
    
    is_mapping: bool = isinstance(data, dict)
    if is_mapping:
        sanitized: dict[str, Any] = {}
        for k, v in data.items():
            key_str: str = str(k)
            
            is_sensitive_key: bool = key_str.lower() in _SENSITIVE_KEYS
            if is_sensitive_key:
                sanitized[key_str] = "***REDACTED***"
            else:
                sanitized[key_str] = _sanitize_details(v, depth + 1)
        return sanitized
    
    is_sequence: bool = isinstance(data, (list, tuple))
    if is_sequence:
        return [
            _sanitize_details(item, depth + 1)
            for item in data[:100]
        ]
    return data


def extract_client_metadata(
    request: Request | None
) -> tuple[str | None, str | None]:
    """
    Validates the client IP and strips control characters from the User-Agent.
    """
    is_missing_request: bool = request is None
    if is_missing_request:
        return None, None

    raw_ip: str | None = None
    forwarded_for: str | None = request.headers.get("x-forwarded-for")
    has_forwarded_header: bool = bool(forwarded_for)
    if has_forwarded_header:
        candidate: str = forwarded_for.split(",")[0].strip()
        try:
            parse_ip(candidate)
            raw_ip = candidate
        except ValueError:
            raw_ip = None

    should_fallback_to_client_host: bool = (
        raw_ip is None and request.client is not None
    )
    if should_fallback_to_client_host:
        raw_ip = request.client.host

    user_agent: str | None = request.headers.get("user-agent")
    has_user_agent: bool = bool(user_agent)
    if has_user_agent:
        user_agent = "".join(ch for ch in user_agent if ch.isprintable())[:255]

    normalised_ip: str | None = raw_ip[:45] if raw_ip else None
    return normalised_ip, user_agent


def _escape_like(value: str) -> str:
    return (
        value
        .replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )


def build_diff(
    before: dict[str, Any],
    after: dict[str, Any]
) -> dict[str, dict[str, Any]]:
    """
    Builds a dictionary containing only modified attributes for update auditing.
    """
    changes: dict[str, dict[str, Any]] = {}
    all_keys: list[str] = sorted(set(before.keys()) | set(after.keys()))

    for key in all_keys:
        is_sensitive_key: bool = key.lower() in _SENSITIVE_KEYS
        if is_sensitive_key:
            continue

        old_val = before.get(key)
        new_val = after.get(key)
        has_value_changed: bool = old_val != new_val
        if has_value_changed:
            changes[key] = {"before": old_val, "after": new_val}

    return changes


async def create_audit_log(
    session: AsyncSession,
    *,
    action: AuditEventType,
    user_id: int | None = None,
    entity_type: AuditEntityType | None = None,
    entity_id: int | None = None,
    details: dict[str, Any] | None = None,
    request: Request | None = None,
    commit: bool = False,
) -> AuditLog:
    ip_addr, user_agent = extract_client_metadata(request)
    safe_details = _sanitize_details(details) if details is not None else None

    entry: AuditLog = AuditLog(
        user_id=user_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        details=safe_details,
        ip_address=ip_addr,
        user_agent=user_agent,
    )
    session.add(entry)
    if commit:
        await session.commit()
    else:
        await session.flush()
    return entry


async def list_audit_logs(
    session: AsyncSession,
    *,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    user_id: int | None = None,
    action: AuditEventType | None = None,
    entity_type: AuditEntityType | None = None,
    entity_id: int | None = None,
    search: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[AuditLog], int]:
    """
    Returns a filtered page of system logs and the total count.
    """
    conditions: list = []

    if date_from is not None:
        conditions.append(AuditLog.created_at >= date_from)
    if date_to is not None:
        conditions.append(AuditLog.created_at <= date_to)
    if user_id is not None:
        conditions.append(AuditLog.user_id == user_id)
    if action is not None:
        conditions.append(AuditLog.action == action)
    if entity_type is not None:
        conditions.append(AuditLog.entity_type == entity_type)
    if entity_id is not None:
        conditions.append(AuditLog.entity_id == entity_id)

    base_stmt: Select[Any] = (
        select(AuditLog)
        .outerjoin(
            User,
            AuditLog.user_id == User.id
        )
    )

    if search and search.strip():
        pattern: str = f"%{_escape_like(search.strip())}%"
        conditions.append(
            or_(
                User.email.ilike(pattern, escape="\\"),
                User.first_name.ilike(pattern, escape="\\"),
                User.last_name.ilike(pattern, escape="\\"),
                AuditLog.details["email"].astext.ilike(pattern, escape="\\"),
                AuditLog.details["invoice_number"].astext.ilike(pattern, escape="\\"),
                AuditLog.details["sku_code"].astext.ilike(pattern, escape="\\"),
                AuditLog.details["lpn_qr"].astext.ilike(pattern, escape="\\"),
            )
        )

    if conditions:
        base_stmt = base_stmt.where(and_(*conditions))

    total_stmt = (
        select(func.count())
        .select_from(base_stmt.subquery())
    )
    total: int = await session.scalar(total_stmt) or 0

    stmt = (
        base_stmt.options(selectinload(AuditLog.user))
        .order_by(
            AuditLog.created_at.desc(),
            AuditLog.id.desc()
        )
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    items: list = list((await session.scalars(stmt)).unique().all())
    
    return items, total


async def list_stock_movements(
    session: AsyncSession,
    *,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    warehouse_id: int | None = None,
    product_id: int | None = None,
    sku_code: str | None = None,
    inbound_order_id: int | None = None,
    invoice_number: str | None = None,
    lpn_container_id: int | None = None,
    lpn_qr: str | None = None,
    shelf_id: int | None = None,
    shelf_code: str | None = None,
    rack_code: str | None = None,
    order_id: int | None = None,
    user_id: int | None = None,
    movement_type: StockMovementType | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[dict[str, Any]], int]:
    """
    Detailed log of the movement of product units and batches between shelves.
    """
    conditions: list = []

    if date_from is not None:
        conditions.append(StockMovement.created_at >= date_from)
    if date_to is not None:
        conditions.append(StockMovement.created_at <= date_to)
    if warehouse_id is not None:
        conditions.append(StockMovement.warehouse_id == warehouse_id)
    if product_id is not None:
        conditions.append(StockMovement.product_id == product_id)
    if sku_code and sku_code.strip():
        conditions.append(Product.sku_code == sku_code.strip())
    if inbound_order_id is not None:
        conditions.append(InboundOrder.id == inbound_order_id)
    if invoice_number and invoice_number.strip():
        conditions.append(InboundOrder.invoice_number == invoice_number.strip())
    if lpn_container_id is not None:
        conditions.append(StockMovement.lpn_container_id == lpn_container_id)
    if lpn_qr and lpn_qr.strip():
        conditions.append(LpnContainer.qr == lpn_qr.strip())
    if shelf_id is not None:
        conditions.append(StockMovement.shelf_id == shelf_id)
    if shelf_code and shelf_code.strip():
        conditions.append(Shelf.code == shelf_code.strip())
    if rack_code and rack_code.strip():
        conditions.append(Rack.code == rack_code.strip())
    if order_id is not None:
        conditions.append(StockMovement.order_id == order_id)
    if user_id is not None:
        conditions.append(StockMovement.created_by_user_id == user_id)
    if movement_type is not None:
        conditions.append(StockMovement.movement_type == movement_type)

    base_join = (
        select(
            StockMovement.id,
            StockMovement.product_id,
            Product.sku_code,
            Product.name,
            StockMovement.warehouse_id,
            StockMovement.shelf_id,
            Shelf.code,
            Rack.code,
            StockMovement.lpn_container_id,
            LpnContainer.qr,
            InboundOrder.id,
            InboundOrder.invoice_number,
            StockMovement.quantity,
            StockMovement.movement_type,
            StockMovement.order_id,
            StockMovement.created_by_user_id,
            User.email,
            User.first_name,
            User.last_name,
            StockMovement.created_at,
        )
        .join(
            Product,
            StockMovement.product_id == Product.id
        )
        .join(
            Shelf,
            StockMovement.shelf_id == Shelf.id
        )
        .join(
            Rack,
            Shelf.rack_id == Rack.id
        )
        .outerjoin(
            LpnContainer,
            StockMovement.lpn_container_id == LpnContainer.id,
        )
        .outerjoin(
            InboundOrderItem,
            LpnContainer.inbound_order_item_id == InboundOrderItem.id,
        )
        .outerjoin(
            InboundOrder,
            InboundOrderItem.inbound_order_id == InboundOrder.id,
        )
        .outerjoin(
            User,
            StockMovement.created_by_user_id == User.id
        )
    )

    if conditions:
        base_join = base_join.where(and_(*conditions))

    total_stmt = (
        select(func.count())
        .select_from(base_join.subquery())
    )
    total: int = await session.scalar(total_stmt) or 0

    rows = (
        await session.execute(
            base_join.order_by(
                StockMovement.created_at.desc(),
                StockMovement.id.desc(),
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()

    items = [
        {
            "movement_id": row[0],
            "product_id": row[1],
            "sku_code": row[2],
            "product_name": row[3],
            "warehouse_id": row[4],
            "shelf_id": row[5],
            "shelf_code": row[6],
            "rack_code": row[7],
            "lpn_container_id": row[8],
            "lpn_qr": row[9],
            "inbound_order_id": row[10],
            "invoice_number": row[11],
            "quantity": row[12],
            "movement_type": row[13],
            "order_id": row[14],
            "created_by_user_id": row[15],
            "user_email": row[16],
            "user_full_name": f"{row[17]} {row[18]}".strip() if row[17] else None,
            "created_at": row[19],
        }
        for row in rows
    ]
    
    return items, total
