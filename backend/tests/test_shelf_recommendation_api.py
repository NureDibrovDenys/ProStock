"""Рекомендація полиць через API: габарити, об'єм, вага, статус, найкращий варіант.

Доповнює test_recommended_shelves.py. Перевіряє, що:
- пробний план (POST /inbound-orders/capacity-check) враховує всі обмеження полиці;
- проведення (POST /inbound-orders/{id}/post) кладе товар туди, куди радив план;
- пробний план нічого не змінює в базі.
"""
from __future__ import annotations

from decimal import Decimal

from httpx import AsyncClient

from app.core.enums import ShelfStatus
from tests.utils import (
    ADMIN,
    API,
    MANAGER,
    WORKER,
    auth,
    create_category,
    create_product,
    create_supplier,
    create_warehouse_with_racks,
    login,
    put_away_task,
    unique,
)

INBOUND = f"{API}/inbound-orders"
STOCK = f"{API}/stock"

# Полиця 2 м³ / 500 кг. Коробка 0,05 м³ / 10 кг: 40 шт. за об'ємом, 50 за вагою.
SHELF = {"width": "2", "length": "1", "height": "1", "max_weight": "500"}
BOX = {"width": 0.5, "length": 0.5, "height": 0.2, "weight": 10.0, "unit_of_measure": "box"}


async def _setup(client: AsyncClient, token: str, racks: list[dict], **product_overrides) -> dict:
    warehouse = await create_warehouse_with_racks(racks)
    category_id = await create_category(client, token)
    return {
        **warehouse,
        "category_id": category_id,
        "product_id": await create_product(client, token, category_id, **{**BOX, **product_overrides}),
        "supplier_id": await create_supplier(client, token),
    }


async def _check(client, token, fixture, items, *, expected=200):
    response = await client.post(
        f"{INBOUND}/capacity-check",
        headers=auth(token),
        params={"warehouse_id": fixture["warehouse_id"]},
        json=items,
    )
    assert response.status_code == expected, response.text
    return response.json()


def _item(product_id: int, quantity, package_type: str = "box") -> dict:
    return {"product_id": product_id, "quantity": str(quantity), "package_type": package_type}


async def _post_order(client, token, fixture, items) -> dict:
    created = await client.post(
        INBOUND,
        headers=auth(token),
        json={
            "supplier_id": fixture["supplier_id"],
            "warehouse_id": fixture["warehouse_id"],
            "invoice_number": unique("INV"),
            "expected_delivery_date": "2026-12-01T00:00:00Z",
            "items": items,
        },
    )
    assert created.status_code == 201, created.text
    order_id = created.json()["inbound_order_id"]
    response = await client.post(f"{INBOUND}/{order_id}/post", headers=auth(token))
    if response.status_code == 200:
        # Проведення лише резервує місце; на полиці товар кладе завдання комірника
        task = await client.post(f"{INBOUND}/{order_id}/tasks", headers=auth(token), json={})
        assert task.status_code == 201, task.text
        await put_away_task(client, token, task.json())
    return {"order_id": order_id, "response": response}


def _plan(placements: list[dict]) -> list[tuple]:
    return sorted(
        (p["product_id"], p["package_type"], p["rack_code"], p["shelf_code"], Decimal(p["quantity"]))
        for p in placements
    )


def _by_shelf(placements: list[dict]) -> dict[str, Decimal]:
    totals: dict[str, Decimal] = {}
    for p in placements:
        totals[p["shelf_code"]] = totals.get(p["shelf_code"], Decimal("0")) + Decimal(p["quantity"])
    return totals


async def _stock_available(client, token, fixture) -> Decimal:
    response = await client.get(
        STOCK,
        headers=auth(token),
        params={"warehouse_id": fixture["warehouse_id"], "product_ids": fixture["product_id"]},
    )
    assert response.status_code == 200, response.text
    return Decimal(response.json()[0]["available"])


# ---------------------------------------------------------------------------
# Габарити
# ---------------------------------------------------------------------------

async def test_product_goes_only_to_shelves_it_fits_by_dimensions(client: AsyncClient):
    token = await login(client, ADMIN)
    narrow = dict(width="0.4", length="1", height="1", max_weight="500", code="A-1")   # менша за товар 0,5
    wide = dict(SHELF, code="A-2")
    fixture = await _setup(client, token, [{"code": "A", "shelves": [narrow, wide]}])

    result = await _check(client, token, fixture, [_item(fixture["product_id"], 5)])

    assert result["fits"] is True
    assert _by_shelf(result["placements"]) == {"A-2": Decimal("5")}


async def test_low_shelf_is_skipped_for_tall_product(client: AsyncClient):
    token = await login(client, ADMIN)
    low = dict(width="5", length="5", height="0.1", max_weight="500", code="A-1")   # об'єм 2,5 м³, але низька
    fixture = await _setup(client, token, [{"code": "A", "shelves": [low, dict(SHELF, code="A-2")]}])

    result = await _check(client, token, fixture, [_item(fixture["product_id"], 3)])

    assert set(_by_shelf(result["placements"])) == {"A-2"}


async def test_product_larger_than_every_shelf_has_reason_and_no_plan(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _setup(
        client, token, [{"code": "A", "shelves": [dict(SHELF, code="A-1")]}],
        width=3.0, length=0.5, height=0.5,
    )

    result = await _check(client, token, fixture, [_item(fixture["product_id"], 2)])

    assert result["fits"] is False
    assert result["placements"] == []
    assert "габарити" in result["shortages"][0]["reason"]
    assert Decimal(result["shortages"][0]["unplaced"]) == Decimal("2")


# ---------------------------------------------------------------------------
# Вільний об'єм і вантажопідйомність
# ---------------------------------------------------------------------------

async def test_free_volume_after_previous_posting_is_taken_into_account(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _setup(client, token, [{"code": "A", "shelves": [dict(SHELF, code="A-1"), dict(SHELF, code="A-2")]}])
    pid = fixture["product_id"]

    first = await _post_order(client, token, fixture, [_item(pid, 30)])
    assert first["response"].status_code == 200, first["response"].text

    # На A-1 лишилось місце на 10 коробок, решта - на A-2
    result = await _check(client, token, fixture, [_item(pid, 25)])

    assert result["fits"] is True
    assert _by_shelf(result["placements"]) == {"A-1": Decimal("10"), "A-2": Decimal("15")}


async def test_weight_is_the_limiting_factor(client: AsyncClient):
    token = await login(client, ADMIN)
    light_shelf = dict(SHELF, code="A-1", max_weight="100")   # 10 коробок по вазі, хоча за об'ємом 40
    fixture = await _setup(client, token, [{"code": "A", "shelves": [light_shelf]}])

    result = await _check(client, token, fixture, [_item(fixture["product_id"], 25)])

    assert result["fits"] is False
    assert _by_shelf(result["placements"]) == {"A-1": Decimal("10")}
    shortage = result["shortages"][0]
    assert Decimal(shortage["placed"]) == Decimal("10")
    assert Decimal(shortage["unplaced"]) == Decimal("15")
    assert "вантажопідйомності" in shortage["reason"]


async def test_weight_used_by_other_goods_reduces_capacity(client: AsyncClient):
    token = await login(client, ADMIN)
    shelf = dict(SHELF, code="A-1", max_weight="200")
    fixture = await _setup(client, token, [{"code": "A", "shelves": [shelf]}])
    heavy = await create_product(
        client, token, fixture["category_id"], name="Важкий",
        width=0.2, length=0.2, height=0.2, weight=150.0,
    )

    posted = await _post_order(client, token, fixture, [_item(heavy, 1)])
    assert posted["response"].status_code == 200, posted["response"].text

    # Залишилось 50 кг => 5 коробок по 10 кг
    result = await _check(client, token, fixture, [_item(fixture["product_id"], 8)])

    assert _by_shelf(result["placements"]) == {"A-1": Decimal("5")}
    assert result["fits"] is False


async def test_volume_shortage_reason(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _setup(client, token, [{"code": "A", "shelves": [dict(SHELF, code="A-1")]}])

    result = await _check(client, token, fixture, [_item(fixture["product_id"], 41)])

    assert result["fits"] is False
    assert "об'єм" in result["shortages"][0]["reason"]
    assert Decimal(result["shortages"][0]["unplaced"]) == Decimal("1")


# ---------------------------------------------------------------------------
# Статус полиці
# ---------------------------------------------------------------------------

async def test_inactive_shelf_is_not_recommended_even_if_best_fit(client: AsyncClient):
    token = await login(client, ADMIN)
    small_inactive = dict(width="1", length="1", height="1", max_weight="500", code="A-1", status=ShelfStatus.INACTIVE)
    fixture = await _setup(client, token, [{"code": "A", "shelves": [small_inactive, dict(SHELF, code="A-2")]}])

    result = await _check(client, token, fixture, [_item(fixture["product_id"], 4)])

    assert set(_by_shelf(result["placements"])) == {"A-2"}


async def test_all_shelves_inactive_reports_no_active_shelf(client: AsyncClient):
    token = await login(client, ADMIN)
    inactive = dict(SHELF, code="A-1", status=ShelfStatus.INACTIVE)
    fixture = await _setup(client, token, [{"code": "A", "shelves": [inactive]}])

    result = await _check(client, token, fixture, [_item(fixture["product_id"], 1)])

    assert result["fits"] is False
    assert result["placements"] == []
    assert "активної полиці" in result["shortages"][0]["reason"]


async def test_posting_never_places_goods_on_inactive_shelf(client: AsyncClient):
    token = await login(client, ADMIN)
    inactive = dict(SHELF, code="A-1", status=ShelfStatus.INACTIVE)
    fixture = await _setup(client, token, [{"code": "A", "shelves": [inactive, dict(SHELF, code="A-2")]}])

    posted = await _post_order(client, token, fixture, [_item(fixture["product_id"], 5)])

    assert posted["response"].status_code == 200, posted["response"].text
    assert set(_by_shelf(posted["response"].json()["placements"])) == {"A-2"}
    shelves = (await client.get(f"{API}/warehouses/{fixture['warehouse_id']}/racks/A/shelves", headers=auth(token))).json()
    items = {s["shelf_code"]: s["items_count"] for s in shelves}
    assert items["A-1"] == 0 and items["A-2"] > 0


# ---------------------------------------------------------------------------
# Найкращий варіант
# ---------------------------------------------------------------------------

async def test_tightest_suitable_shelf_is_recommended(client: AsyncClient):
    token = await login(client, ADMIN)
    shelves = [
        dict(width="4", length="1", height="1", max_weight="500", code="A-1"),   # 4 м³
        dict(width="1", length="1", height="1", max_weight="500", code="A-2"),   # 1 м³ - найтісніша
        dict(width="2", length="1", height="1", max_weight="500", code="A-3"),   # 2 м³
    ]
    fixture = await _setup(client, token, [{"code": "A", "shelves": shelves}])

    result = await _check(client, token, fixture, [_item(fixture["product_id"], 5)])

    assert _by_shelf(result["placements"]) == {"A-2": Decimal("5")}


async def test_recommendation_spans_racks_with_rack_codes(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _setup(
        client, token,
        [{"code": "A", "shelves": [dict(SHELF, code="A-1")]}, {"code": "B", "shelves": [dict(SHELF, code="B-1")]}],
    )

    result = await _check(client, token, fixture, [_item(fixture["product_id"], 60)])

    assert result["fits"] is True
    assert _plan(result["placements"]) == [
        (fixture["product_id"], "box", "A", "A-1", Decimal("40")),
        (fixture["product_id"], "box", "B", "B-1", Decimal("20")),
    ]


async def test_each_item_gets_its_own_recommendation(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _setup(client, token, [{"code": "A", "shelves": [dict(SHELF, code="A-1"), dict(SHELF, code="A-2")]}])
    other = await create_product(client, token, fixture["category_id"], name="Ящик", width=0.4, length=0.3, height=0.3, weight=12.0)

    result = await _check(client, token, fixture, [_item(fixture["product_id"], 10), _item(other, 7, "pallet")])

    by_product = {}
    for p in result["placements"]:
        by_product.setdefault((p["product_id"], p["package_type"]), Decimal("0"))
        by_product[(p["product_id"], p["package_type"])] += Decimal(p["quantity"])
    assert by_product == {(fixture["product_id"], "box"): Decimal("10"), (other, "pallet"): Decimal("7")}


# ---------------------------------------------------------------------------
# Пробний план = фактичне розміщення
# ---------------------------------------------------------------------------

async def test_plan_equals_posting_across_two_consecutive_orders(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _setup(
        client, token,
        [{"code": "A", "shelves": [dict(SHELF, code="A-1")]}, {"code": "B", "shelves": [dict(SHELF, code="B-1")]}],
    )
    pid = fixture["product_id"]

    for quantity in (25, 30):
        items = [_item(pid, quantity)]
        plan = await _check(client, token, fixture, items)
        assert plan["fits"] is True
        posted = await _post_order(client, token, fixture, items)
        assert posted["response"].status_code == 200, posted["response"].text
        assert _plan(posted["response"].json()["placements"]) == _plan(plan["placements"])

    assert await _stock_available(client, token, fixture) == Decimal("55")


async def test_plan_does_not_change_stock_or_create_lpn(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _setup(client, token, [{"code": "A", "shelves": [dict(SHELF, code="A-1")]}])

    first = await _check(client, token, fixture, [_item(fixture["product_id"], 10)])
    second = await _check(client, token, fixture, [_item(fixture["product_id"], 10)])

    assert _plan(first["placements"]) == _plan(second["placements"])   # повторний запит дає те саме
    assert await _stock_available(client, token, fixture) == Decimal("0")
    shelves = (await client.get(f"{API}/warehouses/{fixture['warehouse_id']}/racks/A/shelves", headers=auth(token))).json()
    assert all(s["items_count"] == 0 for s in shelves)


async def test_lpn_containers_match_actual_placements(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _setup(client, token, [{"code": "A", "shelves": [dict(SHELF, code="A-1"), dict(SHELF, code="A-2")]}])

    posted = await _post_order(client, token, fixture, [_item(fixture["product_id"], 50)])
    assert posted["response"].status_code == 200, posted["response"].text
    placements = posted["response"].json()["placements"]

    lpn = await client.get(f"{INBOUND}/{posted['order_id']}/lpn-containers", headers=auth(token))
    assert lpn.status_code == 200, lpn.text
    assert sorted((c["shelf_code"], Decimal(c["quantity"])) for c in lpn.json()) == sorted(
        (p["shelf_code"], Decimal(p["quantity"])) for p in placements
    )


async def test_posting_without_capacity_is_409_and_leaves_no_stock(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _setup(client, token, [{"code": "A", "shelves": [dict(SHELF, code="A-1")]}])
    items = [_item(fixture["product_id"], 55)]

    plan = await _check(client, token, fixture, items)
    posted = await _post_order(client, token, fixture, items)

    assert plan["fits"] is False
    assert posted["response"].status_code == 409
    assert await _stock_available(client, token, fixture) == Decimal("0")
    order = await client.get(f"{INBOUND}/{posted['order_id']}", headers=auth(token))
    assert order.json()["order_status"] == "draft"


# ---------------------------------------------------------------------------
# Контракт відповіді, доступ і валідація
# ---------------------------------------------------------------------------

async def test_placement_item_has_expected_fields(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _setup(client, token, [{"code": "A", "shelves": [dict(SHELF, code="A-1")]}])

    result = await _check(client, token, fixture, [_item(fixture["product_id"], 3, "pallet")])

    placement = result["placements"][0]
    assert set(placement) == {"product_id", "package_type", "shelf_id", "shelf_code", "rack_code", "quantity"}
    assert placement["package_type"] == "pallet"
    assert isinstance(placement["shelf_id"], int)
    assert isinstance(placement["quantity"], str)


async def test_storekeeper_cannot_plan_for_foreign_warehouse(client: AsyncClient):
    admin = await login(client, ADMIN)
    fixture = await _setup(client, admin, [{"code": "A", "shelves": [dict(SHELF, code="A-1")]}])
    worker = await login(client, WORKER)

    # Комірник прив'язаний до складу за замовчуванням, а не до нового - 403
    response = await client.post(
        f"{INBOUND}/capacity-check",
        headers=auth(worker),
        params={"warehouse_id": fixture["warehouse_id"]},
        json=[_item(fixture["product_id"], 1)],
    )
    assert response.status_code == 403


async def test_manager_cannot_plan_for_foreign_warehouse(client: AsyncClient):
    admin = await login(client, ADMIN)
    fixture = await _setup(client, admin, [{"code": "A", "shelves": [dict(SHELF, code="A-1")]}])
    manager = await login(client, MANAGER)

    response = await client.post(
        f"{INBOUND}/capacity-check",
        headers=auth(manager),
        params={"warehouse_id": fixture["warehouse_id"]},
        json=[_item(fixture["product_id"], 1)],
    )

    assert response.status_code == 403


async def test_invalid_quantity_is_rejected(client: AsyncClient):
    token = await login(client, ADMIN)
    fixture = await _setup(client, token, [{"code": "A", "shelves": [dict(SHELF, code="A-1")]}])

    for quantity in ("0", "-5"):
        await _check(client, token, fixture, [_item(fixture["product_id"], quantity)], expected=422)


async def test_unknown_product_does_not_get_a_recommendation(client: AsyncClient):
    """Неіснуючий товар не можна «вмістити»: відповідь не повинна обіцяти успіх."""
    token = await login(client, ADMIN)
    fixture = await _setup(client, token, [{"code": "A", "shelves": [dict(SHELF, code="A-1")]}])

    response = await client.post(
        f"{INBOUND}/capacity-check",
        headers=auth(token),
        params={"warehouse_id": fixture["warehouse_id"]},
        json=[_item(999_999_999, 1)],
    )

    assert response.status_code in (404, 422) or (
        response.status_code == 200 and response.json()["fits"] is False
    ), response.text


async def test_openapi_exposes_placements_in_plan_and_posting(client: AsyncClient):
    spec = (await client.get("/openapi.json")).json()
    schemas = spec["components"]["schemas"]

    assert "placements" in schemas["CapacityCheckResponse"]["properties"]
    assert "placements" in schemas["PostOrderResult"]["properties"]
    assert set(schemas["ShelfPlacementItem"]["properties"]) == {
        "product_id", "package_type", "shelf_id", "shelf_code", "rack_code", "quantity",
    }
