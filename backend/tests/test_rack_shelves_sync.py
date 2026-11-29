"""Полиці стелажа створюються й оновлюються зі збереженням мапи складу."""
from __future__ import annotations

from decimal import Decimal

from httpx import AsyncClient

from tests.utils import (
    ADMIN,
    API,
    auth,
    create_category,
    create_product,
    create_supplier,
    create_warehouse_with_racks,
    login,
    unique,
)

INBOUND = f"{API}/inbound-orders"


def _rack(code: str = "A", **overrides) -> dict:
    return {
        "rack_code": code,
        "coord_x": 2,
        "coord_y": 2,
        "width": 1.2,
        "length": 6,
        "rotation_angle": 0,
        "shelves_count": 3,
        "height": 3,
        "shelf_max_weight": 400,
        **overrides,
    }


async def _save_map(client: AsyncClient, token: str, warehouse_id: int, racks: list[dict]):
    return await client.put(
        f"{API}/warehouses/{warehouse_id}/map", headers=auth(token), json={"racks": racks}
    )


async def _shelves(client: AsyncClient, token: str, warehouse_id: int, rack_code: str) -> dict[str, dict]:
    response = await client.get(
        f"{API}/warehouses/{warehouse_id}/racks/{rack_code}/shelves", headers=auth(token)
    )
    assert response.status_code == 200, response.text
    return {shelf["shelf_code"]: shelf for shelf in response.json()}


def _dims(shelf: dict) -> tuple[Decimal, ...]:
    return tuple(Decimal(str(shelf[f])) for f in ("width", "length", "height", "max_weight"))


async def _empty_warehouse() -> int:
    return (await create_warehouse_with_racks([]))["warehouse_id"]


async def test_new_rack_on_map_gets_shelves_from_its_dimensions(client: AsyncClient):
    token = await login(client, ADMIN)
    warehouse_id = await _empty_warehouse()

    saved = await _save_map(client, token, warehouse_id, [_rack()])
    assert saved.status_code == 200, saved.text
    rack = saved.json()["racks"][0]
    assert rack["height"] == 3 and rack["shelf_max_weight"] == 400

    shelves = await _shelves(client, token, warehouse_id, "A")
    assert sorted(shelves) == ["1", "2", "3"]
    # Висота 3 м ділиться між 3 полицями
    assert {_dims(s) for s in shelves.values()} == {
        (Decimal("1.2"), Decimal("6"), Decimal("1"), Decimal("400"))
    }

    summary = (await client.get(f"{API}/warehouses/{warehouse_id}/racks", headers=auth(token))).json()
    assert summary[0]["shelves_count"] == 3
    assert summary[0]["total_volume_m3"] == 21.6  # 1,2 × 6 × 1 × 3


async def test_resized_rack_updates_shelves_except_manually_edited_fields(client: AsyncClient):
    token = await login(client, ADMIN)
    warehouse_id = await _empty_warehouse()
    rack = (await _save_map(client, token, warehouse_id, [_rack()])).json()["racks"][0]

    shelves = await _shelves(client, token, warehouse_id, "A")
    patched = await client.patch(
        f"{API}/warehouses/{warehouse_id}/racks/A/shelves/{shelves['1']['shelf_id']}",
        headers=auth(token),
        json={"height": "1.5"},
    )
    assert patched.status_code == 200, patched.text

    resized = await _save_map(client, token, warehouse_id, [{**rack, "length": 5, "height": 2.4}])
    assert resized.status_code == 200, resized.text

    shelves = await _shelves(client, token, warehouse_id, "A")
    # Довжина нова у всіх, висота 2,4 / 3 = 0,8 - лише там, де її не міняли вручну
    assert _dims(shelves["1"]) == (Decimal("1.2"), Decimal("5"), Decimal("1.5"), Decimal("400"))
    assert _dims(shelves["2"]) == (Decimal("1.2"), Decimal("5"), Decimal("0.8"), Decimal("400"))
    assert _dims(shelves["3"]) == _dims(shelves["2"])


async def test_unchanged_resave_keeps_shelves(client: AsyncClient):
    token = await login(client, ADMIN)
    warehouse_id = await _empty_warehouse()
    rack = (await _save_map(client, token, warehouse_id, [_rack()])).json()["racks"][0]
    before = await _shelves(client, token, warehouse_id, "A")

    assert (await _save_map(client, token, warehouse_id, [rack])).status_code == 200
    assert await _shelves(client, token, warehouse_id, "A") == before


async def test_shelves_added_on_rack_page_survive_map_save(client: AsyncClient):
    token = await login(client, ADMIN)
    warehouse_id = await _empty_warehouse()
    await _save_map(client, token, warehouse_id, [_rack(shelves_count=1)])

    created = await client.post(
        f"{API}/warehouses/{warehouse_id}/racks/A/shelves",
        headers=auth(token),
        json={"code": "TOP", "width": "1", "length": "1", "height": "0.5", "max_weight": "50"},
    )
    assert created.status_code == 201, created.text

    # Мапа, відкрита після цього, отримує актуальну кількість - і пересохранення її не змінює
    loaded = (await client.get(f"{API}/warehouses/{warehouse_id}/map", headers=auth(token))).json()
    assert loaded["racks"][0]["shelves_count"] == 2
    assert (await _save_map(client, token, warehouse_id, loaded["racks"])).status_code == 200
    assert sorted(await _shelves(client, token, warehouse_id, "A")) == ["1", "TOP"]


async def test_fewer_shelves_removes_empty_ones_but_never_stock(client: AsyncClient):
    token = await login(client, ADMIN)
    warehouse_id = await _empty_warehouse()
    rack = (await _save_map(client, token, warehouse_id, [_rack()])).json()["racks"][0]

    # Саме те, на що скаржився тімейт: стелаж із мапи тепер приймає товар
    category_id = await create_category(client, token)
    product_id = await create_product(
        client, token, category_id, name="Коробка",
        width=0.5, length=0.5, height=0.2, weight=10.0, unit_of_measure="box",
    )
    order = await client.post(
        INBOUND,
        headers=auth(token),
        json={
            "supplier_id": await create_supplier(client, token),
            "warehouse_id": warehouse_id,
            "invoice_number": unique("INV"),
            "expected_delivery_date": "2026-12-01T00:00:00Z",
            "items": [{"product_id": product_id, "quantity": "10", "package_type": "box"}],
        },
    )
    assert order.status_code == 201, order.text
    posted = await client.post(f"{INBOUND}/{order.json()['inbound_order_id']}/post", headers=auth(token))
    assert posted.status_code == 200, posted.text

    loaded = {code for code, s in (await _shelves(client, token, warehouse_id, "A")).items() if s["is_occupied"]}
    stock = await client.get(
        f"{API}/warehouses/{warehouse_id}/racks/A", headers=auth(token)
    )
    loaded |= {s["shelf_code"] for s in stock.json()["shelves"] if s["items_count"]}
    assert len(loaded) == 1

    assert (await _save_map(client, token, warehouse_id, [{**rack, "shelves_count": 0}])).status_code == 409
    assert len(await _shelves(client, token, warehouse_id, "A")) == 3

    shrunk = await _save_map(client, token, warehouse_id, [{**rack, "shelves_count": 1}])
    assert shrunk.status_code == 200, shrunk.text
    assert set(await _shelves(client, token, warehouse_id, "A")) == loaded


async def test_shelves_are_listed_in_natural_order(client: AsyncClient):
    """5 полиць, потім 10: порядок 1..10, а не 1, 10, 2, ... як при сортуванні рядків."""
    token = await login(client, ADMIN)
    warehouse_id = await _empty_warehouse()
    rack = (await _save_map(client, token, warehouse_id, [_rack(shelves_count=5)])).json()["racks"][0]
    assert (await _save_map(client, token, warehouse_id, [{**rack, "shelves_count": 10}])).status_code == 200

    expected = [str(n) for n in range(1, 11)]
    shelves = await client.get(f"{API}/warehouses/{warehouse_id}/racks/A/shelves", headers=auth(token))
    assert [s["shelf_code"] for s in shelves.json()] == expected
    details = await client.get(f"{API}/warehouses/{warehouse_id}/racks/A", headers=auth(token))
    assert [s["shelf_code"] for s in details.json()["shelves"]] == expected


async def test_too_many_shelves_for_rack_height_is_rejected(client: AsyncClient):
    token = await login(client, ADMIN)
    warehouse_id = await _empty_warehouse()

    response = await _save_map(client, token, warehouse_id, [_rack(height=0.2, shelves_count=10)])
    assert response.status_code == 422, response.text
