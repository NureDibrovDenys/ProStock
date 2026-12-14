"""Звіт оборотності товарів за ABC-аналізом."""

from __future__ import annotations

from decimal import Decimal

import pytest
from httpx import AsyncClient

from tests.utils import (
    ADMIN,
    API,
    MANAGER,
    WORKER,
    auth,
    create_category,
    create_product,
    create_recipient,
    create_supplier,
    create_warehouse_with_shelves,
    login,
    post_and_put_away,
    unique,
)

INBOUND = f"{API}/inbound-orders"
OUTBOUND = f"{API}/outbound-orders"
REPORT = f"{API}/reports/turnover-abc"


async def _fixture(client: AsyncClient, token: str) -> dict:
    warehouse = await create_warehouse_with_shelves()
    category_id = await create_category(client, token)
    products: list[int] = [
        await create_product(client, token, category_id, name=f"Товар {index}")
        for index in range(3)
    ]
    return {
        **warehouse,
        "category_id": category_id,
        "product_ids": products,
        "supplier_id": await create_supplier(client, token),
        "recipient_id": await create_recipient(client, token),
    }


async def _stock_in(client: AsyncClient, token: str, fixture: dict, quantity: str) -> None:
    response = await client.post(
        INBOUND,
        headers=auth(token),
        json={
            "supplier_id": fixture["supplier_id"],
            "warehouse_id": fixture["warehouse_id"],
            "invoice_number": unique("INV"),
            "expected_delivery_date": "2026-12-01T00:00:00Z",
            "items": [
                {
                    "product_id": product_id,
                    "quantity": quantity,
                    "package_type": "box",
                }
                for product_id in fixture["product_ids"]
            ],
        },
    )
    assert response.status_code == 201, response.text
    await post_and_put_away(client, token, response.json()["inbound_order_id"])


async def _ship(
    client: AsyncClient,
    token: str,
    fixture: dict,
    lines: list[tuple[int, str]],
) -> dict:
    response = await client.post(
        OUTBOUND,
        headers=auth(token),
        json={
            "recipient_id": fixture["recipient_id"],
            "warehouse_id": fixture["warehouse_id"],
            "planned_shipment_date": "2026-12-02T00:00:00Z",
            "invoice_number": unique("OUT"),
            "items": [
                {
                    "product_id": product_id,
                    "quantity": quantity,
                    "package_type": "box",
                }
                for product_id, quantity in lines
            ],
        },
    )
    assert response.status_code == 201, response.text
    posted = await client.post(
        f"{OUTBOUND}/{response.json()['outbound_order_id']}/post",
        headers=auth(token),
    )
    assert posted.status_code == 200, posted.text
    return response.json()


async def test_report_ranks_products_and_splits_abc_classes(
    client: AsyncClient,
) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    await _stock_in(client, token, fixture, quantity="100")

    first, second, _unshipped = fixture["product_ids"]
    await _ship(client, token, fixture, [(first, "80"), (second, "20")])

    response = await client.get(
        REPORT,
        headers=auth(token),
        params={"warehouse_id": fixture["warehouse_id"], "period_days": 30},
    )
    assert response.status_code == 200, response.text
    report = response.json()

    assert report["warehouse_id"] == fixture["warehouse_id"]
    assert report["period_days"] == 30
    assert Decimal(report["total_shipped_quantity"]) == Decimal("100")
    assert report["products_count"] == 2

    assert [item["product_id"] for item in report["items"]] == [first, second]
    assert report["items"][0]["abc_class"] == "A"
    assert Decimal(report["items"][0]["share"]) == Decimal("0.8")
    assert Decimal(report["items"][0]["cumulative_share"]) == Decimal("0.8")
    assert report["items"][1]["abc_class"] == "B"
    assert Decimal(report["items"][1]["share"]) == Decimal("0.2")
    assert Decimal(report["items"][1]["cumulative_share"]) == Decimal("1")

    classes = {item["abc_class"]: item for item in report["classes"]}
    assert classes["A"]["products_count"] == 1
    assert Decimal(classes["A"]["shipped_quantity"]) == Decimal("80")
    assert classes["B"]["products_count"] == 1
    assert Decimal(classes["B"]["shipped_quantity"]) == Decimal("20")
    assert classes["C"]["products_count"] == 0
    assert Decimal(classes["A"]["share"]) + Decimal(classes["B"]["share"]) == Decimal(
        "1.0"
    )


async def test_report_can_filter_by_class_and_limit(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    await _stock_in(client, token, fixture, quantity="100")
    first, second, third = fixture["product_ids"]
    await _ship(
        client,
        token,
        fixture,
        [(first, "80"), (second, "15"), (third, "5")],
    )

    only_a = await client.get(
        REPORT,
        headers=auth(token),
        params={
            "warehouse_id": fixture["warehouse_id"],
            "abc_class": "A",
        },
    )
    assert only_a.status_code == 200, only_a.text
    payload = only_a.json()
    assert [item["product_id"] for item in payload["items"]] == [first]
    # Підсумки по класах не залежать від фільтра позицій.
    assert payload["products_count"] == 3

    limited = await client.get(
        REPORT,
        headers=auth(token),
        params={"warehouse_id": fixture["warehouse_id"], "limit": 1},
    )
    assert limited.status_code == 200, limited.text
    assert [item["product_id"] for item in limited.json()["items"]] == [first]


async def test_empty_history_gives_zero_report(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)

    response = await client.get(
        REPORT,
        headers=auth(token),
        params={"warehouse_id": fixture["warehouse_id"]},
    )
    assert response.status_code == 200, response.text
    report = response.json()
    assert Decimal(report["total_shipped_quantity"]) == Decimal("0")
    assert report["products_count"] == 0
    assert report["items"] == []
    assert {item["abc_class"] for item in report["classes"]} == {"A", "B", "C"}


async def test_report_requires_warehouse_and_valid_period(
    client: AsyncClient,
) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)

    without_warehouse = await client.get(REPORT, headers=auth(token))
    assert without_warehouse.status_code == 422

    bad_period = await client.get(
        REPORT,
        headers=auth(token),
        params={"warehouse_id": fixture["warehouse_id"], "period_days": 0},
    )
    assert bad_period.status_code == 422


@pytest.mark.parametrize("credentials", [MANAGER, WORKER])
async def test_report_is_scoped_to_own_warehouse(
    client: AsyncClient, credentials: tuple[str, str]
) -> None:
    admin_token = await login(client, ADMIN)
    fixture = await _fixture(client, admin_token)
    token = await login(client, credentials)

    foreign = await client.get(
        REPORT,
        headers=auth(token),
        params={"warehouse_id": fixture["warehouse_id"]},
    )
    assert foreign.status_code == 403, foreign.text


async def test_report_supports_pagination_and_total_count(
    client: AsyncClient,
) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    await _stock_in(client, token, fixture, quantity="100")

    first, second, third = fixture["product_ids"]
    await _ship(client, token, fixture, [(first, "60"), (second, "30"), (third, "10")])

    page = await client.get(
        REPORT,
        headers=auth(token),
        params={"warehouse_id": fixture["warehouse_id"], "offset": 1, "limit": 1},
    )
    assert page.status_code == 200, page.text
    assert page.headers["X-Total-Count"] == "3"
    data = page.json()
    assert data["total_items"] == 3
    assert data["products_count"] == 3
    assert [item["product_id"] for item in data["items"]] == [second]


async def test_report_supports_date_range_and_validation(
    client: AsyncClient,
) -> None:
    from datetime import date, timedelta

    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    await _stock_in(client, token, fixture, quantity="100")
    first, _second, _third = fixture["product_ids"]
    await _ship(client, token, fixture, [(first, "50")])

    today = date.today()
    past_start = today - timedelta(days=30)
    past_end = today - timedelta(days=10)

    in_range = await client.get(
        REPORT,
        headers=auth(token),
        params={
            "warehouse_id": fixture["warehouse_id"],
            "date_from": today.isoformat(),
            "date_to": today.isoformat(),
        },
    )
    assert in_range.status_code == 200, in_range.text
    assert in_range.json()["period_days"] == 1
    assert in_range.json()["products_count"] == 1

    out_of_range = await client.get(
        REPORT,
        headers=auth(token),
        params={
            "warehouse_id": fixture["warehouse_id"],
            "date_from": past_start.isoformat(),
            "date_to": past_end.isoformat(),
        },
    )
    assert out_of_range.status_code == 200, out_of_range.text
    assert out_of_range.json()["products_count"] == 0

    partial = await client.get(
        REPORT,
        headers=auth(token),
        params={
            "warehouse_id": fixture["warehouse_id"],
            "date_from": today.isoformat(),
        },
    )
    assert partial.status_code == 422

    inverted = await client.get(
        REPORT,
        headers=auth(token),
        params={
            "warehouse_id": fixture["warehouse_id"],
            "date_from": today.isoformat(),
            "date_to": past_end.isoformat(),
        },
    )
    assert inverted.status_code == 422


async def test_export_turnover_abc_csv(client: AsyncClient) -> None:
    token = await login(client, ADMIN)
    fixture = await _fixture(client, token)
    await _stock_in(client, token, fixture, quantity="100")

    first, second, _third = fixture["product_ids"]
    await _ship(client, token, fixture, [(first, "80"), (second, "20")])

    response = await client.get(
        f"{REPORT}/export",
        headers=auth(token),
        params={"warehouse_id": fixture["warehouse_id"], "period_days": 30},
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment;" in response.headers["content-disposition"]
    assert response.headers["X-Total-Count"] == "2"

    content = response.content.decode("utf-8-sig")
    lines = [line for line in content.splitlines() if line]
    assert lines[0] == (
        "SKU;Товар;Од.;Клас;Відвантажено;Частка, %;Накопичувальна частка, %;"
        "Залишок;Днів запасу"
    )
    assert len(lines) == 3
    # Залишок і дні запасу експортуються разом із позицією
    assert lines[1].split(";")[-2:] == ["20", "8"]
    assert lines[2].split(";")[-2:] == ["80", "120"]

    only_a = await client.get(
        f"{REPORT}/export",
        headers=auth(token),
        params={"warehouse_id": fixture["warehouse_id"], "abc_class": "A"},
    )
    assert only_a.status_code == 200, only_a.text
    assert only_a.headers["X-Total-Count"] == "1"
