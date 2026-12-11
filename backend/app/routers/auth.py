"""Авторизація: вхід, оновлення токена, профіль, вихід."""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.db import get_async_session
from app.core.enums import AuditEventType, AuditEntityType, UserStatus
from app.core.rbac import permissions_for
from app.schemas import (
    AuthResponseSchema,
    ProfileSchema,
    UserLoginSchema,
)
from app.users.models import RefreshToken, User
from app.utils.rate_limit import LoginRateLimiter, login_rate_limiter
from app.utils.security import (
    REFRESH_TOKEN_TYPE,
    create_access_token,
    create_refresh_token,
    decode_token,
    get_current_user,
    hash_token,
    verify_password,
    matches_password_version,
    hash_password,
)
from app.core.password_policy import validate_password_strength
from app.users.schemas import ChangePasswordPayload

from app.logs import crud as audit_crud

# роутер для аутентифікації
router = APIRouter(prefix="/api/v1/auth", tags=["Authentication"])

REFRESH_COOKIE_PATH = "/api/v1/auth"

ACCOUNT_LOCKOUT_ATTEMPTS: int = 5
account_lockout_limiter: LoginRateLimiter = LoginRateLimiter(
    max_attempts=ACCOUNT_LOCKOUT_ATTEMPTS,
    window_seconds=settings.LOGIN_WINDOW_SECONDS,
)


# ── Допоміжні функції ──────────────────────────────────────────────────────

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _profile(user: User) -> dict:
    role = user.role.name.value if user.role else "guest"
    return {
        "user_id": user.id,
        "user_email": user.email,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "role": role,
        "status": user.status.value if hasattr(user.status, "value") else str(user.status),
        "permissions": permissions_for(role),
        "warehouse_id": user.warehouse_id,
        "created_at": user.created_at,
    }


def _set_refresh_cookie(response: Response, raw_token: str) -> None:
    response.set_cookie(
        key=settings.REFRESH_COOKIE_NAME,
        value=raw_token,
        max_age=settings.REFRESH_TOKEN_EXPIRE_DAYS * 24 * 60 * 60,
        path=REFRESH_COOKIE_PATH,
        httponly=True,          # недоступний для JS → захист від XSS-крадіжки
        secure=settings.COOKIE_SECURE,
        samesite=settings.COOKIE_SAMESITE,
    )


def _clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(
        key=settings.REFRESH_COOKIE_NAME,
        path=REFRESH_COOKIE_PATH,
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite=settings.COOKIE_SAMESITE,
    )


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"


async def _load_user(
    session: AsyncSession,
    user_id: int,
    *,
    for_update: bool = False,
) -> User | None:
    stmt = (
        select(User)
        .options(selectinload(User.role))
        .where(User.id == user_id)
    )

    if for_update:
        stmt = (
            stmt.with_for_update()
            .execution_options(populate_existing=True)
        )

    return await session.scalar(stmt)


async def _issue_session(
    session: AsyncSession,
    user: User,
    response: Response,
    request: Request,
) -> tuple[str, int]:
    """Видає access-токен і новий refresh-токен (cookie + хеш у БД)."""
    access_token, expires_in = create_access_token(
        subject=user.email,
        user_id=user.id,
        role_name=user.role.name.value if user.role else "guest",
        password_hash=user.password_hash,
    )

    raw_refresh, refresh_expires_at = create_refresh_token(
        user.id,
        password_hash=user.password_hash,
    )

    session.add(
        RefreshToken(
            user_id=user.id,
            token_hash=hash_token(raw_refresh),
            expires_at=refresh_expires_at,
            user_agent=request.headers.get("user-agent"),
            ip=(request.client.host if request.client else None),
        )
    )
    await session.commit()
    _set_refresh_cookie(response, raw_refresh)
    return access_token, expires_in


# ── Ендпоінти ──────────────────────────────────────────────────────────────

@router.post("/login", response_model=AuthResponseSchema)
async def login(
    user_credentials: UserLoginSchema,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_async_session),
):
    """Вхід за email і паролем.

    Повертає короткоживучий access-токен у тілі відповіді та refresh-токен
    у httpOnly cookie (фронтенд не має до нього доступу з JS).
    """
    _no_store(response)

    client_ip = request.client.host if request.client else "unknown"
    limiter_key = f"{user_credentials.email}|{client_ip}"
    retry_after = await login_rate_limiter.check(limiter_key)
    if retry_after:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Забагато спроб входу. Спробуйте через {retry_after} с.",
            headers={"Retry-After": str(retry_after)},
        )

    user = await session.scalar(
        select(User)
        .options(selectinload(User.role))
        .where(User.email == user_credentials.email)
        .with_for_update()
    )

    # Однакова відповідь для неіснуючого email і неправильного пароля
    if user is None or not verify_password(
        user_credentials.password, user.password_hash if user else None
    ):
        await login_rate_limiter.register_failure(limiter_key)
        
        blocked_now: bool = False
        if user is not None and user.status == UserStatus.ACTIVE:
            account_key: str = f"lockout:user:{user.id}"
            await account_lockout_limiter.register_failure(account_key)
            if await account_lockout_limiter.check(account_key) > 0:
                user.status = UserStatus.BLOCKED
                blocked_now = True
        
        await audit_crud.create_audit_log(
            session,
            action=AuditEventType.LOGIN_FAILED,
            user_id=user.id if user else None,
            entity_type=AuditEntityType.USER if user else None,
            entity_id=user.id if user else None,
            details={
                "email": user_credentials.email,
                "reason": "user_not_found" if user is None else "invalid_credentials",
            },
            request=request,
            commit=not blocked_now,
        )
        
        if blocked_now and user is not None:
            await audit_crud.create_audit_log(
                session,
                action=AuditEventType.ACCOUNT_BLOCKED,
                user_id=user.id,
                entity_type=AuditEntityType.USER,
                entity_id=user.id,
                details={
                    "email": user.email,
                    "reason": "max_failed_login_attempts_exceeded",
                    "max_attempts": ACCOUNT_LOCKOUT_ATTEMPTS,
                },
                request=request,
                commit=True,
                
            )
        
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Невірний email або пароль",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if user.status != UserStatus.ACTIVE:
        await audit_crud.create_audit_log(
            session,
            action=AuditEventType.LOGIN_FAILED,
            user_id=user.id,
            entity_type=AuditEntityType.USER,
            entity_id=user.id,
            details={
                "email": user.email,
                "reason": f"status_{user.status.value}",
            },
            request=request,
            commit=True,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Обліковий запис заблоковано або деактивовано",
        )

    await login_rate_limiter.reset(limiter_key)
    await account_lockout_limiter.reset(f"lockout:user:{user.id}")
    
    await audit_crud.create_audit_log(
        session,
        action=AuditEventType.LOGIN_SUCCESS,
        user_id=user.id,
        entity_type=AuditEntityType.USER,
        entity_id=user.id,
        details={
            "email": user.email,
            "role": user.role.name.value if user.role else None,
        },
        request=request,
        commit=False,
    )
    access_token, expires_in = await _issue_session(session, user, response, request)

    return {
        "access_token": access_token,
        "token_type": "bearer",
        "expires_in": expires_in,
        "user": _profile(user),
    }


@router.post("/refresh", response_model=AuthResponseSchema)
async def refresh_access_token(
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_async_session),
):
    """Оновлює access-токен за refresh-токеном із httpOnly cookie."""
    _no_store(response)

    raw_refresh = request.cookies.get(settings.REFRESH_COOKIE_NAME)

    if not raw_refresh:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Сесія не знайдена. Увійдіть знову.",
        )

    try:
        payload = decode_token(raw_refresh, REFRESH_TOKEN_TYPE)
        user_id = int(payload.get("sub", ""))
    except (ValueError, TypeError) as exc:
        _clear_refresh_cookie(response)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Сесія прострочена. Увійдіть знову.",
        ) from exc

    # Спочатку блокуємо запис користувача.
    user = await _load_user(session, user_id, for_update=True)

    # Перевіряємо дійсність refresh-токена.
    stored = await session.scalar(
        select(RefreshToken).where(
            RefreshToken.token_hash == hash_token(raw_refresh),
            RefreshToken.user_id == user_id,
            RefreshToken.revoked_at.is_(None),
            RefreshToken.expires_at > _now(),
        )
    )

    if stored is None:
        _clear_refresh_cookie(response)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Сесія недійсна. Увійдіть знову.",
        )

    if (
        user is None
        or user.status != UserStatus.ACTIVE
        or not matches_password_version(payload, user.password_hash)
    ):
        stored.revoked_at = _now()
        await session.commit()
        _clear_refresh_cookie(response)

        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Сесія недійсна. Увійдіть знову.",
        )

    # Ротація: старий токен більше не діє.
    stored.revoked_at = _now()
    await session.flush()

    access_token, expires_in = await _issue_session(
        session, user, response, request
    )

    return {
        "access_token": access_token,
        "token_type": "bearer",
        "expires_in": expires_in,
        "user": _profile(user),
    }


@router.post("/logout", status_code=status.HTTP_200_OK)
async def logout(
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_async_session),
):
    """Відкликає refresh-токен і чистить cookie."""
    raw_refresh = request.cookies.get(settings.REFRESH_COOKIE_NAME)
    if raw_refresh:
        stored = await session.scalar(
            select(RefreshToken).where(
                RefreshToken.token_hash == hash_token(raw_refresh),
                RefreshToken.revoked_at.is_(None),
            )
        )
        if stored is not None:
            stored.revoked_at = _now()
            await session.commit()

    _clear_refresh_cookie(response)
    return {"detail": "Ви вийшли з системи"}


@router.get("/me", response_model=ProfileSchema)
async def current_user(
    response: Response,
    current_user: dict = Depends(get_current_user),
    session: AsyncSession = Depends(get_async_session),
):
    """Профіль поточного користувача з актуальною роллю та правами."""
    _no_store(response)
    user = await _load_user(session, current_user["id"])
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Користувача не знайдено",
        )
    profile = _profile(user)
    return profile


@router.post("/change-password", response_model=AuthResponseSchema)
async def change_password(
    payload: ChangePasswordPayload,
    request: Request,
    response: Response,
    current_user: dict = Depends(get_current_user),
    session: AsyncSession = Depends(get_async_session),
):
    """Змінює власний пароль та завершує попередні сесії."""
    _no_store(response)

    user = await session.scalar(
        select(User)
        .options(selectinload(User.role))
        .where(User.id == current_user["id"])
        .with_for_update()
        .execution_options(populate_existing=True)
    )

    if user is None or user.status != UserStatus.ACTIVE:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Користувач недоступний",
        )

    current_password = payload.current_password.get_secret_value()
    new_password = payload.new_password.get_secret_value()

    limiter_key = f"change-password:{user.id}"

    retry_after = await login_rate_limiter.check(limiter_key)
    if retry_after:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Забагато спроб. Спробуйте через {retry_after} с.",
            headers={"Retry-After": str(retry_after)},
        )

    if not verify_password(current_password, user.password_hash):
        await login_rate_limiter.register_failure(limiter_key)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Неправильний поточний пароль",
        )

    await login_rate_limiter.reset(limiter_key)

    try:
        validate_password_strength(new_password)
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc

    if current_password == new_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Новий пароль повинен відрізнятися від поточного",
        )

    user.password_hash = hash_password(new_password)

    await session.execute(
        update(RefreshToken)
        .where(
            RefreshToken.user_id == user.id,
            RefreshToken.revoked_at.is_(None),
        )
        .values(revoked_at=_now())
    )

    await audit_crud.create_audit_log(
        session,
        action=AuditEventType.PASSWORD_CHANGED,
        user_id=user.id,
        entity_type=AuditEntityType.USER,
        entity_id=user.id,
        details={
            "email": user.email,
            "method": "self_service",
        },
        request=request,
        commit=False,
    )
    access_token, expires_in = await _issue_session(
        session, user, response, request
    )

    return {
        "access_token": access_token,
        "token_type": "bearer",
        "expires_in": expires_in,
        "user": _profile(user),
    }
