from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from httpx import AsyncClient

from app.core.db import async_session_maker
from app.core.enums import ObstacleType, ZoneType
from app.warehouses.models import WarehouseObstacle, Zone
from tests.test_abc_turnover_report import _fixture, _ship, _stock_in
from tests.test_order_posting_edge_cases import _manager_of
from tests.utils import ADMIN, API, WORKER, auth, login, put_away_task, unique

INBOUND = f"{API}/inbound-orders"


def _dashboard_url(warehouse_id: int) -> str:
    return f"{API}/warehouses/{warehouse_id}/dashboard"


async def _dashboard(client: AsyncClient, token: str, warehouse_id: int) -> dict:
    response = await client.get(_dashboard_url(warehouse_id), headers=auth(token))
    assert response.status_code == 200, response.text
    return response.json()


async def _posted_inbound_with_task(client: AsyncClient, token: str, fixture: dict) -> dict:
    created = await client.post(
        INBOUND,
        headers=auth(token),
        json={
            "supplier_id": fixture["supplier_id"],
            "warehouse_id": fixture["warehouse_id"],
            "invoice_number": unique("INV"),
            "expected_delivery_date": "2026-12-01T00:00:00Z",
            "items": [{"product_id": fixture["product_ids"][0], "quantity": "10", "package_type": "box"}],
        },
    )
    assert created.status_code == 201, created.text
    order_id = created.json()["inbound_order_id"]
    posted = await client.post(f"{INBOUND}/{order_id}/post", headers=auth(token))
    assert posted.status_code == 200, posted.text
    task = await client.post(f"{INBOUND}/{order_id}/tasks", headers=auth(token), json={})
    assert task.status_code == 201, task.text
    return task.json()

#значення показників
async def test_empty_warehouse_dashboard_has_zero_indicators(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)

    data = await _dashboard(client, token, fixture["warehouse_id"])

    assert data["racks_count"] == 1
    assert data["zones_count"] == 0
    assert data["fill_percent"] == 0
    assert data["operations_today"] == 0
    assert data["active_tasks"] == 0
    assert data["recent_operations"] == []
    assert len(data["rack_fill"]) == 1
    rack = data["rack_fill"][0]
    assert rack["rack_id"] == fixture["rack_id"]
    assert rack["rack_code"] == fixture["rack_code"]
    assert rack["fill_percent"] == 0.0
    assert rack["volume_fill_percent"] == 0.0
    assert rack["shelves_used"] == 0


async def test_free_area_excludes_racks_and_obstacles_and_zones_are_counted(
    client: AsyncClient,
) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    async with async_session_maker() as session:
        session.add_all([
            Zone(warehouse_id=fixture["warehouse_id"], name="Приймання", type=ZoneType.INBOUND_DOCK,
                 x=Decimal("10"), y=Decimal("1"), width=Decimal("3"), length=Decimal("3"),
                 rotation_angle=Decimal("0")),
            Zone(warehouse_id=fixture["warehouse_id"], name="Зберігання", type=ZoneType.STORAGE_AREA,
                 x=Decimal("1"), y=Decimal("5"), width=Decimal("4"), length=Decimal("4"),
                 rotation_angle=Decimal("0")),
            WarehouseObstacle(warehouse_id=fixture["warehouse_id"], name="Колона", type=ObstacleType.COLUMN,
                              x=Decimal("6"), y=Decimal("6"), width=Decimal("1.5"), length=Decimal("2"),
                              rotation_angle=Decimal("0")),
        ])
        await session.commit()

    data = await _dashboard(client, token, fixture["warehouse_id"])

    assert data["total_area_m2"] == 100.0
    assert data["free_area_m2"] == 95.0
    assert data["zones_count"] == 2

async def test_fill_matches_rack_map_after_putaway(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    await _stock_in(client, token, fixture, quantity="100")

    data = await _dashboard(client, token, fixture["warehouse_id"])
    racks = await client.get(f"{API}/warehouses/{fixture['warehouse_id']}/racks", headers=auth(token))
    assert racks.status_code == 200, racks.text
    rack = racks.json()[0]

    assert data["fill_percent"] > 0
    assert data["rack_fill"][0]["fill_percent"] == rack["volume_fill_percent"]
    assert data["fill_percent"] == rack["volume_fill_percent"]
    expected = round(rack["used_volume_m3"] / rack["total_volume_m3"] * 100, 1)
    assert abs(data["fill_percent"] - expected) <= 0.1

async def test_active_tasks_count_only_unfinished_tasks_of_this_warehouse(
    client: AsyncClient,
) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    other = await _fixture(client, token)
    task = await _posted_inbound_with_task(client, token, fixture)
    await _posted_inbound_with_task(client, token, other)

    assert (await _dashboard(client, token, fixture["warehouse_id"]))["active_tasks"] == 1

    await put_away_task(client, token, task)
    assert (await _dashboard(client, token, fixture["warehouse_id"]))["active_tasks"] == 0
    assert (await _dashboard(client, token, other["warehouse_id"]))["active_tasks"] == 1


async def test_outbound_posting_is_counted_in_operations_and_recent_list(
    client: AsyncClient,
) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    await _stock_in(client, token, fixture, quantity="100")
    order = await _ship(client, token, fixture, [(fixture["product_ids"][0], "5")])

    data = await _dashboard(client, token, fixture["warehouse_id"])

    actions = [operation["action"] for operation in data["recent_operations"]]
    assert f"Проведено видаткову накладну №{order['invoice_number']}" in actions
    assert data["operations_today"] >= 1


async def test_putaway_steps_are_counted_in_operations_today(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    await _stock_in(client, token, fixture, quantity="10")

    data = await _dashboard(client, token, fixture["warehouse_id"])

    assert data["operations_today"] == 3
    placed = [op for op in data["recent_operations"] if op["action"].startswith("Розміщено товар")]
    assert len(placed) == 3

async def test_recent_operations_are_newest_first_and_limited_to_ten(
    client: AsyncClient,
) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    await _stock_in(client, token, fixture, quantity="100")
    for _ in range(11):
        await _ship(client, token, fixture, [(fixture["product_ids"][0], "1")])

    operations = (await _dashboard(client, token, fixture["warehouse_id"]))["recent_operations"]

    assert len(operations) == 10
    timestamps = [operation["timestamp"] for operation in operations]
    assert timestamps == sorted(timestamps, reverse=True)
    assert len({operation["log_id"] for operation in operations}) == 10


async def test_operations_of_other_warehouse_are_not_shown(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    other = await _fixture(client, token)
    await _stock_in(client, token, other, quantity="100")
    await _ship(client, token, other, [(other["product_ids"][0], "5")])

    data = await _dashboard(client, token, fixture["warehouse_id"])

    assert data["operations_today"] == 0
    assert data["recent_operations"] == []
    assert data["fill_percent"] == 0


async def test_response_matches_frontend_contract(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)

    data = await _dashboard(client, token, fixture["warehouse_id"])
    expected = {
        "racks_count", "zones_count", "fill_percent", "fill_change_week", "on_shift",
        "employees_total", "free_area_m2", "total_area_m2", "updated_at", "rack_fill",
        "recent_operations", "operations_today", "active_tasks",
        "used_volume_m3", "total_volume_m3",
        "operations_received", "operations_picked", "operations_orders",
        "tasks_queued", "tasks_in_progress",
    }
    assert expected <= data.keys()
    assert set(data["rack_fill"][0]) == {
        "rack_id", "rack_code", "fill_percent", "volume_fill_percent",
        "weight_fill_percent", "used_volume_m3", "total_volume_m3",
        "used_weight_kg", "total_max_weight_kg", "shelves_count",
        "shelves_used", "overloaded",
    }
    datetime.fromisoformat(data["updated_at"])

#доступ
async def test_dashboard_access_rules(client: AsyncClient) -> None:
    admin = await login(client, ADMIN)
    own = await _fixture(client, admin)
    foreign = await _fixture(client, admin)
    manager = await _manager_of(client, admin, own["warehouse_id"])
    worker = await login(client, WORKER)

    assert (await client.get(_dashboard_url(own["warehouse_id"]))).status_code == 401
    assert (await client.get(_dashboard_url(own["warehouse_id"]), headers=auth(worker))).status_code == 403
    assert (await client.get(_dashboard_url(own["warehouse_id"]), headers=auth(manager))).status_code == 200
    assert (await client.get(_dashboard_url(foreign["warehouse_id"]), headers=auth(manager))).status_code == 403
    assert (await client.get(_dashboard_url(999_999_999), headers=auth(admin))).status_code == 404