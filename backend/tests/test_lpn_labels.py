"""LPN-контейнери та етикетки: створення під час проведення і список для друку."""

from __future__ import annotations

import re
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

SHELF = {"width": "2", "length": "1", "height": "1", "max_weight": "500"}
PRODUCT = {"width": 0.5, "length": 0.5, "height": 0.2, "weight": 1.0, "unit_of_measure": "box"}
LPN_QR = re.compile(r"^LPN-\d{7}$")


async def _fixture(client: AsyncClient, token: str) -> dict:
    warehouse = await create_warehouse_with_racks(
        [{"code": "A", "shelves": [dict(SHELF, code="A-1"), dict(SHELF, code="A-2")]}]
    )
    category_id = await create_category(client, token)
    return {
        **warehouse,
        "product_id": await create_product(client, token, category_id, name="Коробка", **PRODUCT),
        "supplier_id": await create_supplier(client, token),
    }


async def _create_and_post(client: AsyncClient, token: str, fixture: dict, quantity: str) -> int:
    created = await client.post(
        INBOUND,
        headers=auth(token),
        json={
            "supplier_id": fixture["supplier_id"],
            "warehouse_id": fixture["warehouse_id"],
            "invoice_number": unique("INV"),
            "expected_delivery_date": "2026-12-01T00:00:00Z",
            "items": [
                {
                    "product_id": fixture["product_id"],
                    "quantity": quantity,
                    "package_type": "box",
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    order_id = created.json()["inbound_order_id"]
    posted = await client.post(f"{INBOUND}/{order_id}/post", headers=auth(token))
    assert posted.status_code == 200, posted.text
    return order_id


async def test_posting_creates_lpn_with_unique_qr(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    order_id = await _create_and_post(client, token, fixture, "40")

    response = await client.get(f"{INBOUND}/{order_id}/lpn-containers", headers=auth(token))
    assert response.status_code == 200, response.text
    containers = response.json()

    assert containers, "проведення накладної має створити LPN-контейнери"
    assert len({item["qr"] for item in containers}) == len(containers)
    assert all(LPN_QR.match(item["qr"]) for item in containers), containers

    total = sum(Decimal(str(item["quantity"])) for item in containers)
    assert total == Decimal("40.00")

    assert all(item["shelf_id"] is not None for item in containers)
    assert all(item["shelf_code"] for item in containers)
    assert all(item["rack_code"] == "A" for item in containers)

    # Етикетка показує, що в коробці: назву товару та SKU.
    assert all(item["product_name"] == "Коробка" for item in containers)
    assert all(item["sku_code"] for item in containers)


async def test_lpn_list_is_empty_before_posting(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)

    created = await client.post(
        INBOUND,
        headers=auth(token),
        json={
            "supplier_id": fixture["supplier_id"],
            "warehouse_id": fixture["warehouse_id"],
            "invoice_number": unique("INV"),
            "expected_delivery_date": "2026-12-01T00:00:00Z",
            "items": [{"product_id": fixture["product_id"], "quantity": "1", "package_type": "box"}],
        },
    )
    assert created.status_code == 201, created.text

    response = await client.get(
        f"{INBOUND}/{created.json()['inbound_order_id']}/lpn-containers",
        headers=auth(token),
    )
    assert response.status_code == 200, response.text
    assert response.json() == []


async def test_lpn_labels_are_scoped_to_warehouse(client: AsyncClient):
    admin_token = await login(client, ADMIN)
    first = await _fixture(client, admin_token)
    second = await _fixture(client, admin_token)
    order_id = await _create_and_post(client, admin_token, first, "5")

    email = f"{unique('sk')}@prostock.com"
    created = await client.post(
        f"{API}/users",
        headers=auth(admin_token),
        json={
            "first_name": "Іван",
            "last_name": "Комірник",
            "user_email": email,
            "password": "Worker12345",
            "role": "storekeeper",
            "warehouse_id": second["warehouse_id"],
        },
    )
    assert created.status_code == 201, created.text
    worker_token = await login(client, (email, "Worker12345"))

    response = await client.get(f"{INBOUND}/{order_id}/lpn-containers", headers=auth(worker_token))
    assert response.status_code == 403, response.text


async def test_lpn_list_requires_existing_order(client: AsyncClient):
    token = await login(client, ADMIN)

    response = await client.get(f"{INBOUND}/999999/lpn-containers", headers=auth(token))
    assert response.status_code == 404, response.text
