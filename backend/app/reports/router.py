"""HTTP-шар звіту оборотності товарів (ABC-аналіз)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_async_session
from app.core.enums import RoleName
from app.core.rbac import ALL_ROLES
from app.reports import service as report_service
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
    warehouse_id: int | None = Query(
        default=None, gt=0, description="ID складу (обов'язковий для адміністратора)"
    ),
    period_days: int = Query(
        default=DEFAULT_ANALYSIS_PERIOD_DAYS,
        ge=1,
        le=365,
        description="Довжина періоду аналізу в днях",
    ),
    abc_class: Literal["A", "B", "C"] | None = Query(
        default=None, description="Фільтр за класом товару"
    ),
    limit: int | None = Query(
        default=None, ge=1, le=1000, description="Обмежити кількість позицій"
    ),
    current_user: dict = Depends(require_authenticated),
    session: AsyncSession = Depends(get_async_session),
) -> AbcTurnoverReport:
    scope: int = _report_warehouse(current_user, warehouse_id)
    return await report_service.build_turnover_report(
        session,
        scope,
        period_days=period_days,
        abc_class=abc_class,
        limit=limit,
        now=datetime.now(tz=timezone.utc),
    )
