"""HTTP-шар звіту оборотності товарів (ABC-аналіз)."""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_async_session
from app.core.enums import RoleName
from app.core.rbac import ALL_ROLES
from app.reports import service as report_service
from app.reports.export import build_csv
from app.reports.schemas import AbcTurnoverReport
from app.tasks.priority import DEFAULT_ANALYSIS_PERIOD_DAYS
from app.utils.role_checker import RoleChecker

router: APIRouter = APIRouter(
    prefix="/api/v1/reports",
    tags=["Reports"],
)

require_authenticated: RoleChecker = RoleChecker(*[role.value for role in ALL_ROLES])


_GLOBAL_REPORT_ROLES: frozenset[str] = frozenset(
    {RoleName.ROOT.value, RoleName.ADMIN.value}
)


def _report_warehouse(current_user: dict, warehouse_id: int | None) -> int:
    """Склад звіту: адміністратор обирає будь-який, решта - лише свій."""

    if current_user.get("role") in _GLOBAL_REPORT_ROLES:
        if warehouse_id is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Вкажіть warehouse_id, щоб отримати звіт оборотності",
            )
        return warehouse_id

    own_warehouse = current_user.get("warehouse_id")
    if own_warehouse is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Ваш обліковий запис не прив'язаний до жодного складу. "
                "Зверніться до адміністратора."
            ),
        )
    if warehouse_id is not None and warehouse_id != own_warehouse:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Доступ до цього складу заборонено.",
        )
    return int(own_warehouse)


def _validate_date_range(date_from: date | None, date_to: date | None) -> None:
    if (date_from is None) != (date_to is None):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Вкажіть обидві дати: date_from та date_to",
        )
    if date_from is not None and date_to is not None and date_from > date_to:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Дата початку періоду не може бути пізнішою за дату завершення",
        )


@router.get(
    "/turnover-abc",
    response_model=AbcTurnoverReport,
    status_code=status.HTTP_200_OK,
    summary="Звіт оборотності товарів за ABC-аналізом",
    description=(
        "Повертає оборотність складу за період: класи A/B/C за обсягом "
        "відвантажень, підсумки по класах і товарні позиції з частками. "
        "Джерело - проведені вихідні накладні за період."
    ),
)
async def get_turnover_abc_report(
    response: Response,
    warehouse_id: int | None = Query(
        default=None, gt=0, description="ID складу (обов'язковий для адміністратора)"
    ),
    period_days: int = Query(
        default=DEFAULT_ANALYSIS_PERIOD_DAYS,
        ge=1,
        le=365,
        description="Довжина періоду аналізу в днях (ігнорується, якщо вказано date_from/date_to)",
    ),
    date_from: date | None = Query(
        default=None, description="Початкова дата періоду (YYYY-MM-DD, включно)"
    ),
    date_to: date | None = Query(
        default=None, description="Кінцева дата періоду (YYYY-MM-DD, включно)"
    ),
    abc_class: Literal["A", "B", "C"] | None = Query(
        default=None, description="Фільтр за класом товару"
    ),
    offset: int = Query(
        default=0, ge=0, description="Зсув для пагінації позицій"
    ),
    limit: int | None = Query(
        default=None, ge=1, le=1000, description="Обмежити кількість позицій"
    ),
    include_unshipped: bool = Query(
        default=False,
        description="Додати до класу C товари із залишком, але без відвантажень за період",
    ),
    current_user: dict = Depends(require_authenticated),
    session: AsyncSession = Depends(get_async_session),
) -> AbcTurnoverReport:
    _validate_date_range(date_from, date_to)
    scope: int = _report_warehouse(current_user, warehouse_id)
    report = await report_service.build_turnover_report(
        session,
        scope,
        period_days=period_days,
        date_from=date_from,
        date_to=date_to,
        abc_class=abc_class,
        offset=offset,
        limit=limit,
        include_unshipped=include_unshipped,
        now=datetime.now(tz=timezone.utc),
    )
    response.headers["X-Total-Count"] = str(report.total_items)
    return report


@router.get(
    "/turnover-abc/export",
    status_code=status.HTTP_200_OK,
    summary="Експорт звіту оборотності (ABC) у CSV",
    description="Завантажує позиції ABC-звіту у форматі CSV (UTF-8 BOM, роздільник «;»).",
)
async def export_turnover_abc_csv(
    warehouse_id: int | None = Query(
        default=None, gt=0, description="ID складу (обов'язковий для адміністратора)"
    ),
    period_days: int = Query(
        default=DEFAULT_ANALYSIS_PERIOD_DAYS,
        ge=1,
        le=365,
        description="Довжина періоду аналізу в днях (ігнорується, якщо вказано date_from/date_to)",
    ),
    date_from: date | None = Query(
        default=None, description="Початкова дата періоду (YYYY-MM-DD, включно)"
    ),
    date_to: date | None = Query(
        default=None, description="Кінцева дата періоду (YYYY-MM-DD, включно)"
    ),
    abc_class: Literal["A", "B", "C"] | None = Query(
        default=None, description="Фільтр за класом товару"
    ),
    include_unshipped: bool = Query(
        default=False,
        description="Додати до класу C товари із залишком, але без відвантажень за період",
    ),
    current_user: dict = Depends(require_authenticated),
    session: AsyncSession = Depends(get_async_session),
) -> Response:
    _validate_date_range(date_from, date_to)
    scope: int = _report_warehouse(current_user, warehouse_id)
    report = await report_service.build_turnover_report(
        session,
        scope,
        period_days=period_days,
        date_from=date_from,
        date_to=date_to,
        abc_class=abc_class,
        include_unshipped=include_unshipped,
        now=datetime.now(tz=timezone.utc),
    )
    if date_from is not None and date_to is not None:
        period_label = f"{date_from.isoformat()}_{date_to.isoformat()}"
    else:
        period_label = f"{report.period_days}d"
    class_suffix = f"-class-{abc_class}" if abc_class else ""
    filename = f"turnover-abc-w{scope}-{period_label}{class_suffix}.csv"
    payload = build_csv(report.items)
    return Response(
        content=payload,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Total-Count": str(report.total_items),
        },
    )
