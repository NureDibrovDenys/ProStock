from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from httpx import AsyncClient

from tests.test_pick_tasks import TASKS, _create_task, _fixture, _outbound
from tests.utils import ADMIN, API, auth, create_category, create_product, login, post_and_put_away, unique

INBOUND = f"{API}/inbound-orders"
MOVEMENTS = f"{API}/logs/movements"
AUDIT = f"{API}/logs/audit"


async def _receive(client: AsyncClient, token: str, fixture: dict, quantity: str = "10",
                   product_id: int | None = None) -> dict:

    invoice = unique("INV")
    response = await client.post(
        INBOUND,
        headers=auth(token),
        json={
            "supplier_id": fixture["supplier_id"],
            "warehouse_id": fixture["warehouse_id"],
            "invoice_number": invoice,
            "expected_delivery_date": "2026-12-01T00:00:00Z",
            "items": [{"product_id": product_id or fixture["product_id"],
                       "quantity": quantity, "package_type": "box"}],
        },
    )
    assert response.status_code == 201, response.text
    order_id = response.json()["inbound_order_id"]
    await post_and_put_away(client, token, order_id)
    return {"inbound_order_id": order_id, "invoice_number": invoice}

async def _pick(client: AsyncClient, token: str, fixture: dict, quantity: str) -> int:
    order_id = await _outbound(client, token, fixture, quantity)
    task = await _create_task(client, token, order_id)
    started = await client.post(f"{TASKS}/{task['task_id']}/start", headers=auth(token))
    assert started.status_code == 200, started.text
    for step in started.json()["steps"]:
        base = f"{TASKS}/{task['task_id']}/steps/{step['step_id']}"
        for qr in (step["target_shelf_qr"], step["lpn_qr"]):
            scanned = await client.post(f"{base}/scan", headers=auth(token), json={"qr": qr})
            assert scanned.status_code == 200, scanned.text
        done = await client.post(f"{base}/complete", headers=auth(token), json={})
        assert done.status_code == 200, done.text
    return order_id


async def _movements(client: AsyncClient, token: str, **params) -> dict:
    response = await client.get(MOVEMENTS, headers=auth(token), params=params)
    assert response.status_code == 200, response.text
    return response.json()

#вміст запитів руху
async def test_putaway_movement_has_lpn_destination_batch_and_user(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    batch = await _receive(client, token, fixture, "10")

    body = await _movements(client, token, warehouse_id=fixture["warehouse_id"])

    assert body["total"] == 1
    row = body["items"][0]
    assert row["movement_type"] == "inbound_order"
    assert Decimal(row["quantity"]) == Decimal("10")
    assert row["source_shelf_id"] is None
    assert row["destination_shelf_id"] == fixture["shelf_ids"][0]
    assert row["destination_shelf_code"] and row["destination_rack_code"]
    assert row["lpn_qr"].startswith("LPN-")
    assert row["invoice_number"] == batch["invoice_number"]
    assert row["inbound_order_id"] == batch["inbound_order_id"]
    assert row["order_id"] == batch["inbound_order_id"]
    assert row["user_email"] == ADMIN[0]
    assert row["product_id"] == fixture["product_id"]


async def test_picking_movement_has_source_shelf_same_lpn_and_negative_quantity(
    client: AsyncClient,
) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    batch = await _receive(client, token, fixture, "10")
    order_id = await _pick(client, token, fixture, "6")

    putaway = (await _movements(client, token, warehouse_id=fixture["warehouse_id"],
                                movement_type="inbound_order"))["items"][0]
    picked = await _movements(client, token, warehouse_id=fixture["warehouse_id"],
                              movement_type="outbound_order")

    assert picked["total"] == 1
    row = picked["items"][0]
    assert Decimal(row["quantity"]) == Decimal("-6")
    assert row["source_shelf_id"] == putaway["destination_shelf_id"]
    assert row["destination_shelf_id"] is None
    assert row["lpn_qr"] == putaway["lpn_qr"]
    assert row["invoice_number"] == batch["invoice_number"]
    assert row["order_id"] == order_id

#історія партії, лпн, полиці
async def test_batch_history_contains_putaway_and_picking_newest_first(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    batch = await _receive(client, token, fixture, "10")
    other_batch = await _receive(client, token, fixture, "5")
    await _pick(client, token, fixture, "3")

    history = await _movements(client, token, invoice_number=batch["invoice_number"])
    by_id = await _movements(client, token, inbound_order_id=batch["inbound_order_id"])

    assert history["total"] == by_id["total"]
    assert [row["movement_id"] for row in history["items"]] == [row["movement_id"] for row in by_id["items"]]
    assert all(row["invoice_number"] == batch["invoice_number"] for row in history["items"])
    assert other_batch["invoice_number"] not in {row["invoice_number"] for row in history["items"]}
    timestamps = [row["created_at"] for row in history["items"]]
    assert timestamps == sorted(timestamps, reverse=True)


async def test_lpn_and_shelf_history(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    await _receive(client, token, fixture, "10")
    await _pick(client, token, fixture, "4")

    lpn_qr = (await _movements(client, token, warehouse_id=fixture["warehouse_id"],
                               movement_type="inbound_order"))["items"][0]["lpn_qr"]
    by_lpn = await _movements(client, token, lpn_qr=lpn_qr)
    by_shelf = await _movements(client, token, shelf_id=fixture["shelf_ids"][0])

    assert {row["movement_type"] for row in by_lpn["items"]} == {"inbound_order", "outbound_order"}
    assert by_lpn["total"] == by_shelf["total"] == 2
    assert sum(Decimal(row["quantity"]) for row in by_lpn["items"]) == Decimal("6")

#фільтри
async def test_filters_by_product_sku_type_and_user(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    other_product = await create_product(client, token, await create_category(client, token))
    await _receive(client, token, fixture, "10")
    await _receive(client, token, fixture, "5", product_id=other_product)
    await _pick(client, token, fixture, "2")

    warehouse = {"warehouse_id": fixture["warehouse_id"]}
    by_product = await _movements(client, token, **warehouse, product_id=fixture["product_id"])
    sku = by_product["items"][0]["sku_code"]
    by_sku = await _movements(client, token, **warehouse, sku_code=sku)
    by_type = await _movements(client, token, **warehouse, movement_type="outbound_order")
    combined = await _movements(client, token, **warehouse, sku_code=sku, movement_type="inbound_order")
    admin_id = by_product["items"][0]["created_by_user_id"]

    assert by_product["total"] == by_sku["total"] == 2
    assert all(row["product_id"] == fixture["product_id"] for row in by_sku["items"])
    assert by_type["total"] == 1 and by_type["items"][0]["movement_type"] == "outbound_order"
    assert combined["total"] == 1
    assert (await _movements(client, token, **warehouse, user_id=admin_id))["total"] >= 2
    assert (await _movements(client, token, **warehouse, user_id=999_999_999))["total"] == 0
    assert (await _movements(client, token, **warehouse, sku_code="NO-SUCH-SKU"))["total"] == 0


async def test_date_filter_and_warehouse_scope(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    other = await _fixture(client, token)
    await _receive(client, token, fixture, "10")
    await _receive(client, token, other, "7")

    now = datetime.now(timezone.utc)
    warehouse = {"warehouse_id": fixture["warehouse_id"]}
    today = await _movements(client, token, **warehouse,
                             date_from=(now - timedelta(hours=1)).isoformat(),
                             date_to=(now + timedelta(hours=1)).isoformat())
    past = await _movements(client, token, **warehouse, date_to=(now - timedelta(days=1)).isoformat())
    future = await _movements(client, token, **warehouse, date_from=(now + timedelta(days=1)).isoformat())

    assert today["total"] == 1
    assert past["total"] == future["total"] == 0
    assert all(row["warehouse_id"] == fixture["warehouse_id"] for row in today["items"])


async def test_pagination_and_invalid_parameters(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    for _ in range(3):
        await _receive(client, token, fixture, "2")

    first = await _movements(client, token, warehouse_id=fixture["warehouse_id"], page_size=2)
    second = await _movements(client, token, warehouse_id=fixture["warehouse_id"], page_size=2, page=2)

    assert (first["total"], first["pages"], len(first["items"]), len(second["items"])) == (3, 2, 2, 1)
    assert not {r["movement_id"] for r in first["items"]} & {r["movement_id"] for r in second["items"]}
    for invalid in ({"page_size": 101}, {"page": 0}, {"movement_type": "teleport"},
                    {"date_from": "not-a-date"}, {"warehouse_id": 0}, {"lpn_qr": ""}):
        response = await client.get(MOVEMENTS, headers=auth(token), params=invalid)
        assert response.status_code == 422, (invalid, response.status_code)


async def test_movement_log_is_read_only(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    for method in ("post", "put", "patch", "delete"):
        response = await getattr(client, method)(MOVEMENTS, headers=auth(token))
        assert response.status_code in (404, 405), (method, response.status_code)

#узгодження журналів
async def test_each_putaway_movement_has_matching_audit_record(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    await _receive(client, token, fixture, "10")

    movement = (await _movements(client, token, warehouse_id=fixture["warehouse_id"]))["items"][0]
    audit = await client.get(AUDIT, headers=auth(token),
                             params={"action": "task_step_completed", "search": movement["lpn_qr"]})
    assert audit.status_code == 200, audit.text
    records = audit.json()["items"]

    assert len(records) == 1
    details = records[0]["details"]
    assert details["lpn_qr"] == movement["lpn_qr"]
    assert details["warehouse_id"] == fixture["warehouse_id"]
    assert details["target_shelf_id"] == movement["destination_shelf_id"]
    assert Decimal(details["quantity"]) == Decimal(movement["quantity"])
    assert records[0]["user"]["user_email"] == movement["user_email"]