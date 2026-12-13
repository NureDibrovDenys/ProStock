"""Корекція наявної позиції: залишок, LPN, рух та аудит в одній транзакції."""
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core.db import async_session_maker
from app.core.enums import AuditEntityType, AuditEventType, LpnStatus, StockMovementType
from app.logs.models import AuditLog
from app.stock.models import LpnContainer, StockItem, StockMovement
from tests.utils import ADMIN, API, MANAGER, WORKER, auth, create_category, create_product, create_warehouse_with_shelves, login, unique


async def seed(client, token, *, with_lpn=True):
    fx = await create_warehouse_with_shelves()
    product_id = await create_product(client, token, await create_category(client, token))
    warehouse_id, shelf_id = fx["warehouse_id"], fx["shelf_ids"][0]
    async with async_session_maker() as session:
        lpn = None
        if with_lpn:
            lpn = LpnContainer(qr=unique("LPN"), warehouse_id=warehouse_id,
                               shelf_id=shelf_id, quantity=Decimal(10), status=LpnStatus.STORED)
            session.add(lpn)
            await session.flush()
        item = StockItem(product_id=product_id, warehouse_id=warehouse_id, shelf_id=shelf_id,
                         lpn_container_id=lpn.id if lpn else None, quantity=Decimal(10), package_type="box")
        session.add(item)
        await session.flush()
        ids = warehouse_id, item.id, item.lpn_container_id
        await session.commit()
        return ids


@pytest.mark.parametrize("with_lpn", [True, False])
async def test_adjustment_updates_stock_and_logs_once(client, with_lpn):
    token = await login(client, ADMIN)
    warehouse_id, item_id, lpn_id = await seed(client, token, with_lpn=with_lpn)
    url = f"{API}/stock/placements/{item_id}/adjust"
    headers = {**auth(token), "User-Agent": "StockAuditTest/1.0"}
    params = {"warehouse_id": warehouse_id}
    async with async_session_maker() as session:
        shelf_id = (await session.get(StockItem, item_id)).shelf_id
    for old, new in [(10, 7), (7, 9), (9, 0)]:
        payload = {"expected_quantity": old, "new_quantity": new, "reason": "Інвентаризація"}
        response = await client.post(url, headers=headers, params=params, json=payload)
        assert response.status_code == 200, response.text
        body = response.json()
        assert Decimal(body["quantity_delta"]) == new - old
        assert body["shelf_id"] == shelf_id
        async with async_session_maker() as session:
            item = await session.get(StockItem, item_id)
            if new:
                assert item is not None and item.quantity == new
            else:
                assert item is None
            if lpn_id is not None:
                assert (await session.get(LpnContainer, lpn_id)).quantity == new
            movement = await session.get(StockMovement, body["movement_id"])
            assert movement.movement_type == StockMovementType.MANUAL
            assert movement.quantity == new - old and movement.order_id is None
            assert movement.source_shelf_id == (shelf_id if new < old else None)
            assert movement.destination_shelf_id == (shelf_id if new > old else None)
            logs = (await session.scalars(select(AuditLog).where(
                AuditLog.action == AuditEventType.STOCK_ADJUSTED,
                AuditLog.entity_type == AuditEntityType.STOCK_ITEM,
                AuditLog.entity_id == item_id,
            ))).all()
            matching = [log for log in logs if log.details["movement_id"] == movement.id]
            assert len(matching) == 1
            log = matching[0]
            assert log.user_id == movement.created_by_user_id and log.user_id is not None
            assert log.user_agent == "StockAuditTest/1.0"
            assert log.details["reason"] == "Інвентаризація"
            assert Decimal(log.details["quantity_before"]) == old
            assert Decimal(log.details["quantity_after"]) == new
        if new:
            # Повтор зі старою очікуваною кількістю не може створити другий рух.
            assert (await client.post(url, headers=headers, params=params, json=payload)).status_code == 409

    response = await client.get(f"{API}/logs/audit", headers=headers, params={
        "action": "stock_adjusted", "entity_type": "stock_item", "entity_id": item_id,
    })
    assert response.status_code == 200 and response.json()["total"] == 3
    response = await client.get(f"{API}/logs/movements", headers=headers, params={
        "warehouse_id": warehouse_id, "movement_type": "manual",
    })
    assert response.status_code == 200 and response.json()["total"] == 3
    by_delta = {Decimal(row["quantity"]): row for row in response.json()["items"]}
    assert set(by_delta) == {Decimal(-3), Decimal(2), Decimal(-9)}
    for delta, row in by_delta.items():
        assert row["source_shelf_id"] == (shelf_id if delta < 0 else None)
        assert row["destination_shelf_id"] == (shelf_id if delta > 0 else None)


async def test_rejected_adjustments_do_not_change_stock_or_log(client):
    token = await login(client, ADMIN)
    warehouse_id, item_id, lpn_id = await seed(client, token)
    url = f"{API}/stock/placements/{item_id}/adjust"
    params = {"warehouse_id": warehouse_id}
    payload = {"expected_quantity": 10, "new_quantity": 9, "reason": "Перевірка"}
    for data, expected in [
        ({**payload, "new_quantity": 10}, 409),
        ({**payload, "new_quantity": 9.5}, 409),  # одиниця вимірювання pcs
        ({**payload, "new_quantity": 99999}, 409),  # місткість полиці
        ({**payload, "new_quantity": -1}, 422),
        ({**payload, "reason": "  "}, 422),
        ({**payload, "expected_quantity": 8}, 409),
    ]:
        response = await client.post(url, headers=auth(token), params=params, json=data)
        assert response.status_code == expected, response.text
    for role in (WORKER, MANAGER):
        response = await client.post(url, headers=auth(await login(client, role)), params=params, json=payload)
        assert response.status_code == 403, response.text
    other_warehouse = await create_warehouse_with_shelves()
    response = await client.post(url, headers=auth(token), params={"warehouse_id": other_warehouse["warehouse_id"]}, json=payload)
    assert response.status_code == 404
    async with async_session_maker() as session:
        assert (await session.get(StockItem, item_id)).quantity == 10
        assert (await session.get(LpnContainer, lpn_id)).quantity == 10
        assert not (await session.scalars(select(AuditLog).where(
            AuditLog.action == AuditEventType.STOCK_ADJUSTED,
            AuditLog.entity_id == item_id,
        ))).all()
        assert not (await session.scalars(select(StockMovement).where(
            StockMovement.warehouse_id == warehouse_id,
            StockMovement.movement_type == StockMovementType.MANUAL,
        ))).all()


async def test_failed_audit_rolls_back_adjustment(client, monkeypatch):
    from app.stock import adjustments

    token = await login(client, ADMIN)
    warehouse_id, item_id, lpn_id = await seed(client, token)

    original_log = adjustments.audit_crud.create_audit_log

    async def fail_adjustment_log(*args, **kwargs):
        if kwargs.get("action") == AuditEventType.STOCK_ADJUSTED:
            raise RuntimeError("Simulated audit failure")
        return await original_log(*args, **kwargs)

    monkeypatch.setattr(adjustments.audit_crud, "create_audit_log", fail_adjustment_log)
    with pytest.raises(RuntimeError, match="Simulated audit failure"):
        await client.post(f"{API}/stock/placements/{item_id}/adjust", headers=auth(token),
                          params={"warehouse_id": warehouse_id},
                          json={"expected_quantity": 10, "new_quantity": 7, "reason": "Інвентаризація"})

    async with async_session_maker() as session:
        assert (await session.get(StockItem, item_id)).quantity == 10
        assert (await session.get(LpnContainer, lpn_id)).quantity == 10
        assert not (await session.scalars(select(StockMovement).where(
            StockMovement.warehouse_id == warehouse_id,
            StockMovement.movement_type == StockMovementType.MANUAL,
        ))).all()
        assert not (await session.scalars(select(AuditLog).where(
            AuditLog.action == AuditEventType.STOCK_ADJUSTED,
            AuditLog.entity_id == item_id,
        ))).all()
