"""Картки дашборду: зміна заповненості за тиждень, співробітники складу і хто на зміні.

Фронтенд дашборду виводить fill_change_week, on_shift та employees_total;
ці тести перевіряють, що GET /warehouses/{id}/dashboard їх рахує.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from httpx import AsyncClient
from sqlalchemy import select

from app.core.db import async_session_maker
from app.core.enums import AuditEventType, RoleName, StockMovementType, UserStatus
from app.logs.models import AuditLog
from app.stock.models import StockItem, StockMovement
from app.users.models import Role, User
from tests.utils import (
    ADMIN,
    API,
    auth,
    create_category,
    create_product,
    create_supplier,
    create_warehouse_with_shelves,
    login,
    post_and_put_away,
    unique,
)

# Полиця 2 м³; товар 0,1 м³ за одиницю: 10 од. = 1 м³ = 50 % полиці
SHELF = [{"code": "S-1", "width": "2", "length": "1", "height": "1", "max_weight": "1000"}]
ITEM = {"width": 0.5, "length": 0.5, "height": 0.4, "weight": 1.0}


async def _dashboard(client: AsyncClient, token: str, warehouse_id: int) -> dict:
    response = await client.get(f"{API}/warehouses/{warehouse_id}/dashboard", headers=auth(token))
    assert response.status_code == 200, response.text
    return response.json()


async def _stocked_warehouse(client: AsyncClient, token: str, movements: list[tuple[int, int]]) -> dict:
    """Склад з одним товаром на полиці. movements: (кількість зі знаком, скільки днів тому)."""

    warehouse = await create_warehouse_with_shelves(SHELF)
    category_id = await create_category(client, token)
    product_id = await create_product(client, token, category_id, name="Ящик", **ITEM)
    shelf_id = warehouse["shelf_ids"][0]
    on_hand = sum(quantity for quantity, _ in movements)

    async with async_session_maker() as session:
        session.add(StockItem(
            product_id=product_id, shelf_id=shelf_id, warehouse_id=warehouse["warehouse_id"],
            quantity=Decimal(on_hand), package_type="box",
        ))
        for quantity, days_ago in movements:
            session.add(StockMovement(
                product_id=product_id, warehouse_id=warehouse["warehouse_id"],
                destination_shelf_id=shelf_id if quantity > 0 else None,
                source_shelf_id=shelf_id if quantity < 0 else None,
                quantity=Decimal(quantity),
                movement_type=StockMovementType.INBOUND_ORDER if quantity > 0 else StockMovementType.OUTBOUND_ORDER,
                created_at=datetime.now(timezone.utc) - timedelta(days=days_ago),
            ))
        await session.commit()
    return warehouse


async def _add_employee(warehouse_id: int, *, status: UserStatus = UserStatus.ACTIVE) -> int:
    async with async_session_maker() as session:
        role_id = (await session.scalars(select(Role.id).where(Role.name == RoleName.WORKER))).one()
        user = User(
            email=f"{unique('staff')}@prostock.test", password_hash="x", first_name="Тест",
            last_name="Комірник", role_id=role_id, status=status, warehouse_id=warehouse_id,
        )
        session.add(user)
        await session.commit()
        return user.id


async def _log_action(user_id: int, *, days_ago: int = 0) -> None:
    async with async_session_maker() as session:
        session.add(AuditLog(
            user_id=user_id, action=AuditEventType.LOGIN_SUCCESS,
            created_at=datetime.now(timezone.utc) - timedelta(days=days_ago),
        ))
        await session.commit()


async def test_fill_change_week_counts_only_last_seven_days(client: AsyncClient):
    token = await login(client, ADMIN)
    # 10 од. прийшли місяць тому (50 %), ще 6 - вчора (+30 %), 2 відвантажили сьогодні (-10 %)
    warehouse = await _stocked_warehouse(client, token, [(10, 30), (6, 1), (-2, 0)])

    data = await _dashboard(client, token, warehouse["warehouse_id"])

    assert data["fill_percent"] == 70.0
    assert data["fill_change_week"] == 20.0


async def test_fill_change_week_is_negative_when_stock_left(client: AsyncClient):
    token = await login(client, ADMIN)
    warehouse = await _stocked_warehouse(client, token, [(10, 20), (-4, 2)])

    data = await _dashboard(client, token, warehouse["warehouse_id"])

    assert data["fill_percent"] == 30.0
    assert data["fill_change_week"] == -20.0


async def test_empty_warehouse_has_zero_stats(client: AsyncClient):
    token = await login(client, ADMIN)
    warehouse = await create_warehouse_with_shelves(SHELF)

    data = await _dashboard(client, token, warehouse["warehouse_id"])

    assert (data["fill_change_week"], data["employees_total"], data["on_shift"]) == (0.0, 0, 0)


async def test_storekeeper_put_away_shows_in_today_operations(client: AsyncClient):
    """Крок розміщення комірника потрапляє в лічильник і «Останні операції» свого складу."""

    token = await login(client, ADMIN)
    warehouse = await create_warehouse_with_shelves(SHELF)
    other = await create_warehouse_with_shelves(SHELF)
    category_id = await create_category(client, token)
    product_id = await create_product(client, token, category_id, name="Ящик", **ITEM)
    sku = (await client.get(f"{API}/products/{product_id}", headers=auth(token))).json()["sku_code"]
    order = await client.post(
        f"{API}/inbound-orders", headers=auth(token),
        json={
            "supplier_id": await create_supplier(client, token),
            "warehouse_id": warehouse["warehouse_id"],
            "invoice_number": unique("INV"),
            "expected_delivery_date": "2026-12-01T00:00:00Z",
            "items": [{"product_id": product_id, "quantity": "5", "package_type": "box"}],
        },
    )
    assert order.status_code == 201, order.text
    before = await _dashboard(client, token, warehouse["warehouse_id"])

    await post_and_put_away(client, token, order.json()["inbound_order_id"])

    data = await _dashboard(client, token, warehouse["warehouse_id"])
    assert data["operations_today"] > before["operations_today"]
    op = data["recent_operations"][0]
    assert op["action"] == f"Розміщено товар (SKU: {sku})"
    assert op["operation_type"] == "putaway"
    assert op["sku_code"] == sku
    assert op["invoice_number"] is None
    # Операції чужого складу сюди не потрапляють
    assert (await _dashboard(client, token, other["warehouse_id"]))["operations_today"] == 0


async def test_rack_fill_includes_popover_details(client: AsyncClient):
    token = await login(client, ADMIN)
    warehouse = await _stocked_warehouse(client, token, [(10, 1)])

    data = await _dashboard(client, token, warehouse["warehouse_id"])
    assert len(data["rack_fill"]) == 1
    rack = data["rack_fill"][0]
    assert rack["fill_percent"] == 50.0
    assert rack["volume_fill_percent"] == 50.0
    assert rack["used_volume_m3"] == 1.0
    assert rack["total_volume_m3"] == 2.0
    assert rack["used_weight_kg"] == 10.0
    assert rack["total_max_weight_kg"] == 1000.0
    assert rack["weight_fill_percent"] == 1.0
    assert rack["shelves_count"] == 1
    assert rack["shelves_used"] == 1
    assert rack["overloaded"] is False


async def test_staff_counts_active_employees_and_who_worked_today(client: AsyncClient):
    token = await login(client, ADMIN)
    warehouse = await create_warehouse_with_shelves(SHELF)
    warehouse_id = warehouse["warehouse_id"]

    worked_today = await _add_employee(warehouse_id)
    worked_yesterday = await _add_employee(warehouse_id)
    await _add_employee(warehouse_id)  # сьогодні ще нічого не робив
    blocked = await _add_employee(warehouse_id, status=UserStatus.BLOCKED)
    other_warehouse = await create_warehouse_with_shelves(SHELF)
    stranger = await _add_employee(other_warehouse["warehouse_id"])

    await _log_action(worked_today)
    await _log_action(worked_today)  # дві дії - все одно одна людина
    await _log_action(worked_yesterday, days_ago=1)
    await _log_action(blocked)
    await _log_action(stranger)

    data = await _dashboard(client, token, warehouse_id)

    assert data["employees_total"] == 3
    assert data["on_shift"] == 1
