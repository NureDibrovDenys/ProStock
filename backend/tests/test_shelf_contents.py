
"""Тестування API отримання вмісту полиці."""

from decimal import Decimal

import pytest
from httpx import AsyncClient

from app.core.db import async_session_maker
from app.core.enums import LpnStatus
from app.stock.models import LpnContainer, StockItem
from tests.utils import (
    ADMIN,
    MANAGER,
    WORKER,
    API,
    auth,
    create_category,
    create_product,
    create_supplier,
    create_warehouse_with_shelves,
    create_warehouse_with_racks,
    login,
    post_and_put_away,
    unique,
)


def contents_url(fixture: dict, shelf_id: int) -> str:
    return (
        f"{API}/warehouses/{fixture['warehouse_id']}"
        f"/racks/{fixture['rack_code']}"
        f"/shelves/{shelf_id}/contents"
    )


async def create_fixture(client: AsyncClient, token: str) -> dict:
    fixture = await create_warehouse_with_shelves([
        {"code": "A-1"},
        {"code": "A-2"},
    ])

    category_id = await create_category(client, token)
    sku = unique("SKU")

    product_id = await create_product(
        client,
        token,
        category_id,
        name="Тестова коробка",
        sku_code=sku,
        unit_of_measure="box",
    )

    return {
        **fixture,
        "product_id": product_id,
        "sku_code": sku,
    }


async def add_stock(
    fixture: dict,
    shelf_id: int,
    quantity: str,
) -> int:
    async with async_session_maker() as session:
        item = StockItem(
            warehouse_id=fixture["warehouse_id"],
            shelf_id=shelf_id,
            product_id=fixture["product_id"],
            quantity=Decimal(quantity),
            package_type="box",
        )

        session.add(item)
        await session.commit()

        return item.id


async def add_lpn(
    fixture: dict,
    shelf_id: int,
    status: LpnStatus,
) -> int:
    async with async_session_maker() as session:
        container = LpnContainer(
            warehouse_id=fixture["warehouse_id"],
            shelf_id=shelf_id,
            quantity=Decimal("5"),
            qr=unique("LPN"),
            status=status,
        )

        session.add(container)
        await session.commit()

        return container.id


async def test_empty_shelf_contents(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await create_warehouse_with_shelves()
    shelf_id = fixture["shelf_ids"][0]

    response = await client.get(
        contents_url(fixture, shelf_id),
        headers=auth(token),
    )

    assert response.status_code == 200, response.text

    data = response.json()

    assert data["shelf_id"] == shelf_id
    assert data["shelf_code"] == "S-1"
    assert data["items"] == []
    assert data["lpn_containers"] == []


async def test_shelf_returns_stock_items(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await create_fixture(client, token)
    shelf_id = fixture["shelf_ids"][0]

    stock_id = await add_stock(fixture, shelf_id, "10")

    response = await client.get(
        contents_url(fixture, shelf_id),
        headers=auth(token),
    )

    assert response.status_code == 200, response.text

    items = response.json()["items"]

    assert len(items) == 1
    assert items[0]["stock_item_id"] == stock_id
    assert items[0]["product_id"] == fixture["product_id"]
    assert items[0]["product_name"] == "Тестова коробка"
    assert items[0]["sku_code"] == fixture["sku_code"]
    assert Decimal(items[0]["quantity"]) == Decimal("10")
    assert items[0]["package_type"] == "box"


async def test_stock_from_other_shelf_is_excluded(
    client: AsyncClient,
):
    token = await login(client, ADMIN)
    fixture = await create_fixture(client, token)

    first, second = fixture["shelf_ids"]

    await add_stock(fixture, first, "10")
    await add_stock(fixture, second, "20")

    response = await client.get(
        contents_url(fixture, first),
        headers=auth(token),
    )

    assert response.status_code == 200, response.text

    items = response.json()["items"]

    assert len(items) == 1
    assert Decimal(items[0]["quantity"]) == Decimal("10")


async def test_shelf_returns_lpn_statuses(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await create_fixture(client, token)

    first, second = fixture["shelf_ids"]

    planned = await add_lpn(
        fixture, first, LpnStatus.PLANNED
    )

    received = await add_lpn(
        fixture, first, LpnStatus.RECEIVED
    )

    stored = await add_lpn(
        fixture, first, LpnStatus.STORED
    )

    canceled = await add_lpn(
        fixture, first, LpnStatus.CANCELED
    )

    foreign_lpn = await add_lpn(
        fixture, second, LpnStatus.STORED
    )

    response = await client.get(
        contents_url(fixture, first),
        headers=auth(token),
    )

    assert response.status_code == 200, response.text

    containers = {
        item["lpn_container_id"]: item
        for item in response.json()["lpn_containers"]
    }

    assert set(containers) == {planned, received, stored}

    assert containers[planned]["status"] == "planned"
    assert containers[received]["status"] == "received"
    assert containers[stored]["status"] == "stored"

    assert canceled not in containers
    assert foreign_lpn not in containers

    for container in containers.values():
        assert container["qr"]
        assert Decimal(container["quantity"]) == Decimal("5")


async def test_reserved_lpn_is_not_actual_stock(
    client: AsyncClient,
):
    token = await login(client, ADMIN)
    fixture = await create_fixture(client, token)
    shelf_id = fixture["shelf_ids"][0]

    await add_lpn(fixture, shelf_id, LpnStatus.PLANNED)
    await add_lpn(fixture, shelf_id, LpnStatus.RECEIVED)

    response = await client.get(
        contents_url(fixture, shelf_id),
        headers=auth(token),
    )

    assert response.status_code == 200, response.text

    data = response.json()

    assert data["items"] == []
    assert len(data["lpn_containers"]) == 2


async def test_nonexistent_shelf(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await create_warehouse_with_shelves()

    response = await client.get(
        contents_url(fixture, 999999999),
        headers=auth(token),
    )

    assert response.status_code == 404, response.text


async def test_nonexistent_rack(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await create_warehouse_with_shelves()

    url = (
        f"{API}/warehouses/{fixture['warehouse_id']}"
        f"/racks/NONEXISTENT"
        f"/shelves/{fixture['shelf_ids'][0]}/contents"
    )

    response = await client.get(url, headers=auth(token))

    assert response.status_code == 404, response.text


async def test_shelf_from_wrong_rack(client: AsyncClient):
    token = await login(client, ADMIN)

    fixture = await create_warehouse_with_racks([
        {"code": "A", "shelves": [{"code": "A-1"}]},
        {"code": "B", "shelves": [{"code": "B-1"}]},
    ])

    shelf_id = fixture["racks"][1]["shelf_ids"][0]

    url = (
        f"{API}/warehouses/{fixture['warehouse_id']}"
        f"/racks/A/shelves/{shelf_id}/contents"
    )

    response = await client.get(url, headers=auth(token))

    assert response.status_code == 404, response.text


async def test_contents_requires_authentication(
    client: AsyncClient,
):
    fixture = await create_warehouse_with_shelves()

    response = await client.get(
        contents_url(fixture, fixture["shelf_ids"][0]),
    )

    assert response.status_code == 401, response.text


@pytest.mark.parametrize("credentials", [MANAGER, WORKER])
async def test_foreign_warehouse_access_denied(
    client: AsyncClient,
    credentials,
):
    token = await login(client, credentials)
    fixture = await create_warehouse_with_shelves()

    response = await client.get(
        contents_url(fixture, fixture["shelf_ids"][0]),
        headers=auth(token),
    )

    assert response.status_code == 403, response.text


async def test_contents_request_does_not_change_stock(
    client: AsyncClient,
):
    token = await login(client, ADMIN)
    fixture = await create_fixture(client, token)
    shelf_id = fixture["shelf_ids"][0]

    stock_id = await add_stock(fixture, shelf_id, "15")
    url = contents_url(fixture, shelf_id)

    first = await client.get(url, headers=auth(token))
    second = await client.get(url, headers=auth(token))

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert first.json() == second.json()

    async with async_session_maker() as session:
        item = await session.get(StockItem, stock_id)

        assert item is not None
        assert item.quantity == Decimal("15")


async def test_contents_after_real_putaway(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await create_fixture(client, token)
    supplier_id = await create_supplier(client, token)
    invoice_number = unique("INV")

    created = await client.post(
        f"{API}/inbound-orders",
        headers=auth(token),
        json={
            "supplier_id": supplier_id,
            "warehouse_id": fixture["warehouse_id"],
            "invoice_number": invoice_number,
            "expected_delivery_date": "2026-12-15T00:00:00Z",
            "items": [
                {
                    "product_id": fixture["product_id"],
                    "quantity": "10",
                    "package_type": "box",
                }
            ],
        },
    )

    assert created.status_code == 201, created.text

    await post_and_put_away(
        client,
        token,
        created.json()["inbound_order_id"],
    )

    total = Decimal("0")
    stored_containers = []

    for shelf_id in fixture["shelf_ids"]:
        response = await client.get(
            contents_url(fixture, shelf_id),
            headers=auth(token),
        )

        assert response.status_code == 200, response.text

        data = response.json()

        containers_by_id = {
            container["lpn_container_id"]: container
            for container in data["lpn_containers"]
        }

        for item in data["items"]:
            assert item["product_id"] == fixture["product_id"]

            lpn_id = item["lpn_container_id"]

            assert lpn_id is not None
            assert lpn_id in containers_by_id
            # Партія - номер прихідної накладної, LPN - окремим полем
            assert item["batch"] == invoice_number
            assert item["inbound_order_id"] == created.json()["inbound_order_id"]
            assert item["lpn_qr"] == containers_by_id[lpn_id]["qr"]
            assert containers_by_id[lpn_id]["status"] == "stored"

            total += Decimal(item["quantity"])

        stored_containers.extend(data["lpn_containers"])

    assert total == Decimal("10")
    assert stored_containers
    assert all(
        container["status"] == "stored"
        for container in stored_containers
    )

async def test_legacy_stock_without_batch(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await create_fixture(client, token)
    shelf_id = fixture["shelf_ids"][0]

    await add_stock(fixture, shelf_id, "5")

    response = await client.get(
        contents_url(fixture, shelf_id),
        headers=auth(token),
    )

    assert response.status_code == 200, response.text

    items = response.json()["items"]

    assert len(items) == 1
    assert items[0]["lpn_container_id"] is None
    assert items[0]["lpn_qr"] is None
    assert items[0]["batch"] is None
    assert Decimal(items[0]["quantity"]) == Decimal("5")


async def test_same_product_different_batches(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await create_fixture(client, token)
    shelf_id = fixture["shelf_ids"][0]

    # Старий залишок без партії.
    await add_stock(fixture, shelf_id, "5")

    first_qr = unique("LPN")
    second_qr = unique("LPN")

    async with async_session_maker() as session:
        first_lpn = LpnContainer(
            warehouse_id=fixture["warehouse_id"],
            shelf_id=shelf_id,
            quantity=Decimal("10"),
            qr=first_qr,
            status=LpnStatus.STORED,
        )

        second_lpn = LpnContainer(
            warehouse_id=fixture["warehouse_id"],
            shelf_id=shelf_id,
            quantity=Decimal("20"),
            qr=second_qr,
            status=LpnStatus.STORED,
        )

        session.add_all([first_lpn, second_lpn])
        await session.flush()

        first_id = first_lpn.id
        second_id = second_lpn.id

        session.add_all([
            StockItem(
                warehouse_id=fixture["warehouse_id"],
                shelf_id=shelf_id,
                product_id=fixture["product_id"],
                quantity=Decimal("10"),
                package_type="box",
                lpn_container_id=first_id,
            ),
            StockItem(
                warehouse_id=fixture["warehouse_id"],
                shelf_id=shelf_id,
                product_id=fixture["product_id"],
                quantity=Decimal("20"),
                package_type="box",
                lpn_container_id=second_id,
            ),
        ])

        await session.commit()

    response = await client.get(
        contents_url(fixture, shelf_id),
        headers=auth(token),
    )

    assert response.status_code == 200, response.text

    data = response.json()

    assert len(data["items"]) == 3
    assert len(data["lpn_containers"]) == 2

    items = {
        item["lpn_container_id"]: item
        for item in data["items"]
    }

    assert set(items) == {None, first_id, second_id}

    assert items[None]["batch"] is None
    assert Decimal(items[None]["quantity"]) == Decimal("5")

    # LPN без рядка прихідної накладної - партії немає, але QR видно
    assert items[first_id]["lpn_qr"] == first_qr
    assert items[first_id]["batch"] is None
    assert Decimal(items[first_id]["quantity"]) == Decimal("10")

    assert items[second_id]["lpn_qr"] == second_qr
    assert items[second_id]["batch"] is None
    assert Decimal(items[second_id]["quantity"]) == Decimal("20")

    assert all(
        item["product_id"] == fixture["product_id"]
        for item in items.values()
    )

    assert sum(
        Decimal(item["quantity"])
        for item in items.values()
    ) == Decimal("35")

# ── Вміст полиці за QR-кодом (мобільний сканер) ─────────────────────────


async def shelf_qr(shelf_id: int) -> str:
    from app.warehouses.models import Shelf

    async with async_session_maker() as session:
        shelf = await session.get(Shelf, shelf_id)
        assert shelf is not None
        return shelf.qr


def by_qr_url(warehouse_id: int) -> str:
    return f"{API}/warehouses/{warehouse_id}/shelves/contents"


async def test_contents_by_qr_returns_shelf_with_rack_and_fill(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await create_fixture(client, token)
    shelf_id = fixture["shelf_ids"][1]
    await add_stock(fixture, shelf_id, "4")
    qr = await shelf_qr(shelf_id)

    response = await client.get(
        by_qr_url(fixture["warehouse_id"]),
        params={"qr": f"  {qr} "},
        headers=auth(token),
    )

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["shelf_id"] == shelf_id
    assert data["shelf_code"] == "A-2"
    assert data["rack_code"] == fixture["rack_code"]
    assert data["qr"] == qr
    assert data["status"] == "active"
    assert data["max_weight_kg"] == 500
    assert data["volume_fill_percent"] >= 0
    assert [Decimal(item["quantity"]) for item in data["items"]] == [Decimal("4")]
    assert data["items"][0]["sku_code"] == fixture["sku_code"]


async def test_contents_by_qr_matches_contents_by_id(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await create_fixture(client, token)
    shelf_id = fixture["shelf_ids"][0]
    await add_stock(fixture, shelf_id, "7")

    by_id = await client.get(contents_url(fixture, shelf_id), headers=auth(token))
    by_qr = await client.get(
        by_qr_url(fixture["warehouse_id"]),
        params={"qr": await shelf_qr(shelf_id)},
        headers=auth(token),
    )

    assert by_id.status_code == by_qr.status_code == 200
    assert by_id.json() == by_qr.json()


async def test_contents_by_unknown_qr(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await create_warehouse_with_shelves()

    response = await client.get(
        by_qr_url(fixture["warehouse_id"]),
        params={"qr": unique("NOPE")},
        headers=auth(token),
    )

    assert response.status_code == 404, response.text


async def test_contents_by_qr_of_other_warehouse_shelf(client: AsyncClient):
    token = await login(client, ADMIN)
    first = await create_warehouse_with_shelves()
    second = await create_warehouse_with_shelves()

    # QR полиці другого складу в межах першого не шукається
    response = await client.get(
        by_qr_url(first["warehouse_id"]),
        params={"qr": await shelf_qr(second["shelf_ids"][0])},
        headers=auth(token),
    )

    assert response.status_code == 404, response.text


@pytest.mark.parametrize("credentials", [MANAGER, WORKER])
async def test_contents_by_qr_foreign_warehouse_denied(client: AsyncClient, credentials):
    token = await login(client, credentials)
    fixture = await create_warehouse_with_shelves()

    response = await client.get(
        by_qr_url(fixture["warehouse_id"]),
        params={"qr": await shelf_qr(fixture["shelf_ids"][0])},
        headers=auth(token),
    )

    assert response.status_code == 403, response.text
