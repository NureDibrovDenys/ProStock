"""Рекомендовані полиці у формі прихідної накладної (фронтенд).

Браузера в бекенд-тестах немає, тож перевіряємо контракт між бекендом і формою:
- тип ShelfPlacement у фронтенді збігається зі схемою ShelfPlacementItem;
- форма викликає capacity-check і показує рекомендації під кожною позицією
  та зведення по полицях;
- після зміни накладної застарілі рекомендації скидаються.
Повний сценарій у браузері - у frontend/e2e (Playwright).
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.orders.schemas import CapacityCheckResponse, PostOrderResult, ShelfPlacementItem

FRONTEND = Path(__file__).resolve().parents[2] / "frontend" / "src"

pytestmark = pytest.mark.skipif(not FRONTEND.exists(), reason="каталог frontend відсутній")


def read(relative: str) -> str:
    return (FRONTEND / relative).read_text(encoding="utf-8")


def ts_interface_fields(source: str, name: str) -> set[str]:
    match = re.search(rf"export interface {name}\s*\{{(.*?)\n\}}", source, re.S)
    assert match, f"інтерфейс {name} не знайдено"
    return set(re.findall(r"^\s*(\w+)\??:", match.group(1), re.M))


def test_frontend_type_matches_backend_schema():
    fields = ts_interface_fields(read("api/types.ts"), "ShelfPlacement")
    assert fields == set(ShelfPlacementItem.model_fields)


def test_plan_and_posting_responses_carry_placements_on_both_sides():
    types = read("api/types.ts")
    assert "placements" in ts_interface_fields(types, "CapacityCheck")
    assert "placements" in ts_interface_fields(types, "PostOrderResult")
    assert "placements" in CapacityCheckResponse.model_fields
    assert "placements" in PostOrderResult.model_fields


def test_form_requests_capacity_check_with_list_body():
    api = read("api/orders.ts")
    assert "/capacity-check" in api
    assert "warehouse_id: warehouseId" in api
    assert "body: items" in api


def test_form_shows_recommendation_under_each_line_after_check():
    page = read("pages/InboundOrderFormPage.tsx")
    assert re.search(
        r"capacity\.state === 'done' && line\.product && \(\s*<LineRecommendation", page
    ), "під позицією має показуватись рекомендація після перевірки"
    assert "linePlacements(capacity.result.placements, line)" in page


def test_line_recommendation_filters_by_product_and_package_type():
    page = read("pages/InboundOrderFormPage.tsx")
    body = page[page.index("function linePlacements"):page.index("const shelfLabel")]
    assert "p.product_id === line.product?.product_id" in body
    assert "p.package_type === line.packageType" in body


def test_recommendation_text_shows_rack_shelf_and_quantity():
    page = read("pages/InboundOrderFormPage.tsx")
    assert "`${p.rack_code} · ${p.shelf_code}`" in page
    assert "Рекомендовано:" in page
    assert "{shelfLabel(p)} - {quantityFormat.format(Number(p.quantity))}" in page


def test_form_explains_missing_and_partial_recommendations():
    page = read("pages/InboundOrderFormPage.tsx")
    assert "Немає полиці, на яку вміститься ця позиція" in page
    assert "не вміститься:" in page


def test_form_shows_plan_summary_by_shelf_when_everything_fits():
    page = read("pages/InboundOrderFormPage.tsx")
    assert "<PlanByShelf placements={capacity.result.placements} />" in page
    assert "Рекомендоване розміщення:" in page
    summary = page[page.index("function PlanByShelf"):page.index("const TASK_STATUS_LABELS")]
    assert "byShelf" in summary and "entry.quantity += Number(p.quantity)" in summary


def test_stale_recommendations_are_reset_when_order_changes():
    page = read("pages/InboundOrderFormPage.tsx")
    assert "setCapacity((prev) => (prev.state === 'idle' ? prev : { state: 'idle' }))" in page


def test_form_reports_reserved_shelves_after_posting():
    # Проведення лише резервує місце: товар лягає на полиці після сканування комірником
    page = read("pages/InboundOrderFormPage.tsx")
    assert "result.placements" in page
    assert "місце зарезервовано на" in page


def test_recommendation_styles_exist():
    css = read("pages/OrderForm.module.css")
    for cls in ("recommendation", "shelfChip", "recommendationMissing", "planList", "planShelf"):
        assert re.search(rf"^\.{cls}\b", css, re.M), f"немає стилю .{cls}"
