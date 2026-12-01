"""
Idempotent population of the roles directory and initial users.
"""
import logging
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.enums import RoleName, UserStatus

from app.users.models import Role, User
from app.warehouses.models import Warehouse


logger: logging.Logger = logging.getLogger("prostock.bootstrap")

DEFAULT_USERS: tuple[tuple[str, str, str, str, RoleName], ...] = (
    ("Адмін", "Системи", "ADMIN_EMAIL", "ADMIN_PASSWORD", RoleName.ADMIN),
    ("Олена", "Ковальчук", "MANAGER_EMAIL", "MANAGER_PASSWORD", RoleName.WAREHOUSE_MANAGER),
    ("Іван", "Петренко", "WORKER_EMAIL", "WORKER_PASSWORD", RoleName.WORKER),
)

DEFAULT_WAREHOUSE_NAME: str = "Основний склад"
DEFAULT_WAREHOUSE_AREA: Decimal = Decimal("1.00")


async def ensure_roles(session: AsyncSession) -> dict[RoleName, Role]:
    """
    Creates missing roles and returns a map of name ==> Role.
    """
    stmt = select(Role)
    roles = (await session.scalars(stmt)).all()

    existing: dict[RoleName, Role] = {role.name: role for role in roles}
    
    for role_name in RoleName:
        is_role_missing = role_name not in existing
        if is_role_missing:
            role: Role = Role(name=role_name)
            session.add(role)
            existing[role_name] = role
            logger.info("Role %s created.", role_name.value)
    
    await session.flush()
    return existing


async def ensure_default_warehouse(session: AsyncSession) -> int:
    """
    Creates a default warehouse if no warehouses exist yet.
    Returns its ID.
    """
    stmt = (
        select(Warehouse.id)
        .order_by(Warehouse.id.asc())
        .limit(1)
    )
    existing_warehouse_id: int | None = await session.scalar(stmt)
    
    is_warehouse_missing = existing_warehouse_id is None
    if is_warehouse_missing:
        # Placeholder area: calculated from the wall contour upon the first save of the map
        warehouse: Warehouse = Warehouse(
            name=DEFAULT_WAREHOUSE_NAME,
            total_area=DEFAULT_WAREHOUSE_AREA,
        )
        session.add(warehouse)
        await session.flush()  # receive the generated ID of the new warehouse
        
        logger.info("Default warehouse created with ID: %s.", warehouse.id)
        return warehouse.id
        
    return existing_warehouse_id


async def ensure_default_users(
    session: AsyncSession, roles: dict[RoleName, Role]
) -> None:
    """
    Creates initial accounts if they do not yet exist (only when SEED_DEFAULT_USERS is set).
    """
    from app.utils.security import hash_password  # to avoid a circular dependency

    users_to_seed: list[tuple[str, str, str, str, RoleName]] = []
    for first_name, last_name, email_setting, password_setting, role_name in DEFAULT_USERS:
        raw_email: str | None = getattr(settings, email_setting, None)
        email = raw_email.strip().lower() if raw_email else ""
        
        secret_password = getattr(settings, password_setting, None)
        raw_password = secret_password.get_secret_value() if secret_password else ""
        
        is_credentials_incomplete: bool = not email or not raw_password.strip()
        if is_credentials_incomplete:
            logger.warning(
                "User creation skipped (%s): email or password not specified.",
                role_name.value,
            )
            continue

        users_to_seed.append((
            first_name, last_name, email, raw_password, role_name
        ))
        
    if not users_to_seed:
        return
    
    target_emails: list[str] = [u[2] for u in users_to_seed]
    stmt = (
        select(User.email)
        .where(User.email.in_(target_emails))
    )
    existing_emails: set[str] = set((await session.scalars(stmt)).all())
    
    for first_name, last_name, email, raw_password, role_name in users_to_seed:
        is_user_exists: bool = email in existing_emails
        if is_user_exists:
            continue
        
        role: Role | None = roles.get(role_name)
        is_role_missing: bool = role is None
        if is_role_missing:
            logger.error(
                "Role %s not found, user %s not created.",
                role_name.value, email,
            )
            continue
        
        user: User = User(
            email=email,
            password_hash=hash_password(raw_password),
            first_name=first_name,
            last_name=last_name,
            role_id=role.id,
            status=UserStatus.ACTIVE,
        )
        session.add(user)
        existing_emails.add(email)

        logger.info(
            "Created initial user %s (%s).",
            email, role_name.value
        )


async def bootstrap(session: AsyncSession) -> None:
    """
    Orchestrates idempotent initialization of roles, default warehouse and initial users.
    """
    try:
        roles: dict[RoleName, Role] = await ensure_roles(session)  # create roles
        
        # Create a default warehouse if it does not yet exist
        await ensure_default_warehouse(session)
        
        # Create initial users if enabled in the settings
        should_seed_users: bool = bool(
            getattr(settings, "SEED_DEFAULT_USERS", False)
        )
        if should_seed_users:
            await ensure_default_users(session, roles)
        
        await session.commit()
        logger.info("Bootstrap successfully completed!")
        
    except Exception:
        await session.rollback()
        logger.exception("Error during bootstrap execution; changes rolled back.")
        raise
