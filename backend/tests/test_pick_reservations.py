"""Резерв товару під завдання на відбір і скасування вихідної накладної."""

from __future__ import annotations

from decimal import Decimal

from httpx import AsyncClient

from tests.test_pick_tasks import OUTBOUND, TASKS, _create_task, _fixture, _outbound, _stock_in
from tests.utils import ADMIN, API, auth, login


async def _stock_level(client: AsyncClient, token: str, fixture: dict) -> dict:
    response = await client.get(
        f"{API}/stock", headers=auth(token), params={"warehouse_id": fixture["warehouse_id"]}
    )
    assert response.status_code == 200, response.text
    row = next(r for r in response.json() if r["product_id"] == fixture["product_id"])
    return {key: Decimal(row[key]) for key in ("actual", "reserved", "available")}


async def _pick_step(client: AsyncClient, token: str, task_id: int, step: dict) -> dict:
    base = f"{TASKS}/{task_id}/steps/{step['step_id']}"
    shelf = await client.post(f"{base}/scan", headers=auth(token), json={"qr": step["target_shelf_qr"]})
    assert shelf.status_code == 200, shelf.text
    if step["lpn_qr"]:
        lpn = await client.post(f"{base}/scan", headers=auth(token), json={"qr": step["lpn_qr"]})
        assert lpn.status_code == 200, lpn.text
    completed = await client.post(f"{base}/complete", headers=auth(token), json={})
    assert completed.status_code == 200, completed.text
    return completed.json()


async def _pick_all(client: AsyncClient, token: str, task: dict) -> dict:
    started = await client.post(f"{TASKS}/{task['task_id']}/start", headers=auth(token))
    assert started.status_code == 200, started.text
    current = started.json()
    for step in current["steps"]:
        current = await _pick_step(client, token, task["task_id"], step)
    return current


async def _cancel(client: AsyncClient, token: str, order_id: int):
    return await client.patch(
        f"{OUTBOUND}/{order_id}", headers=auth(token), json={"order_status": "canceled"}
    )


async def test_pick_task_reserves_stock(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    await _stock_in(client, token, fixture, "10")

    await _create_task(client, token, await _outbound(client, token, fixture, "6"))

    level = await _stock_level(client, token, fixture)
    assert level == {"actual": Decimal("10"), "reserved": Decimal("6"), "available": Decimal("4")}


async def test_reserved_stock_is_not_given_to_another_order(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    await _stock_in(client, token, fixture, "10")
    await _create_task(client, token, await _outbound(client, token, fixture, "6"))

    too_much = await client.post(
        f"{OUTBOUND}/{await _outbound(client, token, fixture, '5')}/tasks", headers=auth(token), json={}
    )
    assert too_much.status_code == 422, too_much.text

    second = await _create_task(client, token, await _outbound(client, token, fixture, "4"))
    assert sum(Decimal(s["planned_quantity"]) for s in second["steps"]) == Decimal("4")
    level = await _stock_level(client, token, fixture)
    assert level["reserved"] == Decimal("10")
    assert level["available"] == Decimal("0")


async def test_picking_releases_reservation(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    await _stock_in(client, token, fixture, "10")
    task = await _create_task(client, token, await _outbound(client, token, fixture, "6"))

    finished = await _pick_all(client, token, task)

    assert finished["task_status"] == "completed"
    level = await _stock_level(client, token, fixture)
    assert level == {"actual": Decimal("4"), "reserved": Decimal("0"), "available": Decimal("4")}


async def test_pick_spans_several_lpns_on_one_shelf(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    await _stock_in(client, token, fixture, "5")
    await _stock_in(client, token, fixture, "5")

    task = await _create_task(client, token, await _outbound(client, token, fixture, "8"))

    assert [Decimal(s["planned_quantity"]) for s in task["steps"]] == [Decimal("5"), Decimal("3")]
    assert len({s["lpn_qr"] for s in task["steps"]}) == 2
    finished = await _pick_all(client, token, task)
    assert finished["task_status"] == "completed"
    level = await _stock_level(client, token, fixture)
    assert level == {"actual": Decimal("2"), "reserved": Decimal("0"), "available": Decimal("2")}


async def test_cancel_in_progress_outbound_order(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    await _stock_in(client, token, fixture, "10")
    order_id = await _outbound(client, token, fixture, "6")
    task = await _create_task(client, token, order_id)

    canceled = await _cancel(client, token, order_id)

    assert canceled.status_code == 200, canceled.text
    assert canceled.json()["order_status"] == "canceled"
    task_after = await client.get(f"{TASKS}/{task['task_id']}", headers=auth(token))
    assert task_after.json()["task_status"] == "canceled"
    assert {s["step_status"] for s in task_after.json()["steps"]} == {"canceled"}
    level = await _stock_level(client, token, fixture)
    assert level == {"actual": Decimal("10"), "reserved": Decimal("0"), "available": Decimal("10")}


async def test_cannot_cancel_after_something_was_picked(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    await _stock_in(client, token, fixture, "5")
    await _stock_in(client, token, fixture, "5")
    order_id = await _outbound(client, token, fixture, "8")
    task = await _create_task(client, token, order_id)
    started = await client.post(f"{TASKS}/{task['task_id']}/start", headers=auth(token))
    await _pick_step(client, token, task["task_id"], started.json()["steps"][0])

    canceled = await _cancel(client, token, order_id)

    assert canceled.status_code == 409, canceled.text
    order = await client.get(f"{OUTBOUND}/{order_id}", headers=auth(token))
    assert order.json()["order_status"] == "in_progress"


async def test_in_progress_outbound_order_items_cannot_be_edited(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    await _stock_in(client, token, fixture, "10")
    order_id = await _outbound(client, token, fixture, "6")
    await _create_task(client, token, order_id)

    edited = await client.patch(
        f"{OUTBOUND}/{order_id}",
        headers=auth(token),
        json={"items": [{"product_id": fixture["product_id"], "quantity": "1", "package_type": "box"}]},
    )

    assert edited.status_code == 409, edited.text
