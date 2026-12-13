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
                                      shelf_id=shelf_id, lpn_container_id=lpn.id,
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
            assert result["items"][0]["rack_code"] == code
            assert result["items"][0]["lpn_container_id"] == lpn_ids[i]
        assert (await fetch(rack_code=code, shelf_code="1", lpn_container_id=lpn_ids[1-i]))["total"] == 0
    assert (await fetch(rack_code="not-existing"))["total"] == 0
    assert (await fetch(lpn_container_id=999999999))["total"] == 0
    for invalid in ({"rack_code": ""}, {"rack_code": "x" * 31}, {"lpn_container_id": 0}):
        response = await client.get(f"{API}/logs/movements", headers=auth(token), params=invalid)
        assert response.status_code == 422
