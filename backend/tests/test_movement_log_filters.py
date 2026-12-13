"""Регресія: однакові коди полиць у різних стелажах і фільтрація за ID LPN."""
from decimal import Decimal

from app.core.db import async_session_maker
from app.core.enums import LpnStatus, StockMovementType
from app.stock.models import LpnContainer, StockMovement
from tests.utils import ADMIN, API, auth, create_category, create_product, create_warehouse_with_racks, login, unique


async def test_movement_filters_disambiguate_shelves_and_lpn(client):
    token = await login(client, ADMIN)
    fx = await create_warehouse_with_racks([
        {"code": unique("R"), "shelves": [{"code": "1"}]},
        {"code": unique("R"), "shelves": [{"code": "1"}]},
    ])
    product_id = await create_product(client, token, await create_category(client, token))
    warehouse_id = fx["warehouse_id"]
    lpn_ids = []
    async with async_session_maker() as session:
        for rack in fx["racks"]:
            shelf_id = rack["shelf_ids"][0]
            lpn = LpnContainer(qr=unique("LPN"), warehouse_id=warehouse_id,
                               shelf_id=shelf_id, quantity=Decimal(5), status=LpnStatus.STORED)
            session.add(lpn)
            await session.flush()
            lpn_ids.append(lpn.id)
            session.add(StockMovement(product_id=product_id, warehouse_id=warehouse_id,
                                      destination_shelf_id=shelf_id, lpn_container_id=lpn.id,
                                      quantity=Decimal(5), movement_type=StockMovementType.INBOUND_ORDER))
        await session.commit()

    async def fetch(**filters):
        response = await client.get(f"{API}/logs/movements", headers=auth(token),
                                    params={"warehouse_id": warehouse_id, "product_id": product_id, **filters})
        assert response.status_code == 200, response.text
        return response.json()

    both = await fetch(shelf_code="1", page_size=1)
    assert both["total"] == 2 and both["pages"] == 2
    assert len(both["items"]) == 1
    for i, rack in enumerate(fx["racks"]):
        code = rack["rack_code"]
        for result in (await fetch(rack_code=code),
                       await fetch(rack_code=code, shelf_code="1"),
                       await fetch(lpn_container_id=lpn_ids[i])):
            assert result["total"] == 1
            assert result["items"][0]["destination_rack_code"] == code
            assert result["items"][0]["destination_shelf_id"] == rack["shelf_ids"][0]
            assert result["items"][0]["source_shelf_id"] is None
            assert result["items"][0]["lpn_container_id"] == lpn_ids[i]
        assert (await fetch(rack_code=code, shelf_code="1", lpn_container_id=lpn_ids[1-i]))["total"] == 0
    assert (await fetch(rack_code="not-existing"))["total"] == 0
    assert (await fetch(lpn_container_id=999999999))["total"] == 0
    for invalid in ({"rack_code": ""}, {"rack_code": "x" * 31}, {"lpn_container_id": 0}):
        response = await client.get(f"{API}/logs/movements", headers=auth(token), params=invalid)
        assert response.status_code == 422


async def test_movement_filters_match_rack_and_shelf_on_same_side(client):
    """Загальні фільтри мають збігатися в одному напрямку руху."""
    token = await login(client, ADMIN)
    fx = await create_warehouse_with_racks([
        {"code": unique("R"), "shelves": [{"code": "1"}]},
        {"code": unique("R"), "shelves": [{"code": "2"}]},
    ])
    product_id = await create_product(client, token, await create_category(client, token))
    warehouse_id = fx["warehouse_id"]
    source, destination = fx["racks"]
    source_id = source["shelf_ids"][0]
    destination_id = destination["shelf_ids"][0]
    source_code = source["rack_code"]
    destination_code = destination["rack_code"]

    async with async_session_maker() as session:
        # Синтетичні записи для перевірки SQL-фільтрів, а не бізнес-логіки
        # переміщення. MANUAL вже підтримується нашою корекцією.
        movement = StockMovement(
            product_id=product_id, warehouse_id=warehouse_id,
            source_shelf_id=source_id, destination_shelf_id=destination_id,
            quantity=Decimal(1), movement_type=StockMovementType.MANUAL,
        )
        session.add(movement)
        await session.flush()
        movement_id = movement.id
        await session.commit()

    async def fetch(**filters):
        response = await client.get(
            f"{API}/logs/movements", headers=auth(token),
            params={"warehouse_id": warehouse_id, "product_id": product_id, **filters},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["total"] == len(body["items"])
        return {row["movement_id"] for row in body["items"]}

    # Кожен напрямок можна знайти окремо, а рух не дублюється.
    assert await fetch() == {movement_id}
    assert await fetch(rack_code=source_code, shelf_code="1") == {movement_id}
    assert await fetch(rack_code=destination_code, shelf_code="2") == {movement_id}
    assert await fetch(shelf_id=source_id, shelf_code="1") == {movement_id}
    assert await fetch(shelf_id=destination_id, rack_code=destination_code) == {movement_id}

    # Стелаж та полиця з різних напрямків не утворюють спільного збігу.
    assert await fetch(rack_code=source_code, shelf_code="2") == set()
    assert await fetch(rack_code=destination_code, shelf_code="1") == set()
    assert await fetch(shelf_id=source_id, shelf_code="2") == set()
    assert await fetch(shelf_id=source_id, rack_code=destination_code) == set()

    # Окремі фільтри тімейта мають залишитися працездатними.
    assert await fetch(
        source_shelf_id=source_id, source_shelf_code="1",
        destination_shelf_id=destination_id, destination_shelf_code="2",
    ) == {movement_id}
    assert await fetch(source_shelf_id=destination_id) == set()
    assert await fetch(destination_shelf_code="1") == set()
