from typing import AsyncGenerator

from sqlalchemy.ext.asyncio import (
    create_async_engine,
    async_sessionmaker,
    AsyncSession,
    AsyncEngine,
)
from sqlalchemy.orm import DeclarativeBase

from app.core.config import settings


db_url = (
    settings.DATABASE_URL.get_secret_value()
    if hasattr(settings.DATABASE_URL, "get_secret_value")
    else str(settings.DATABASE_URL)
)

engine: AsyncEngine = create_async_engine(
    db_url,
    echo=False,
    
    # Pool parameters for production
    
    # Checks for an active session before use (prevents DB connection drops)
    pool_pre_ping=True,
    # Number of persistent connections in the pool
    pool_size=5,
    # Additional connections that may be created beyond 'pool_size' during peak loads
    max_overflow=10,
    # Max wait time for an available connection from the pool (sec)
    pool_timeout=30,
    # Reconnect every 30 minutes to avoid stale connections
    pool_recycle=1800,
    
    connect_args={
        "command_timeout": 60,
        "server_settings": {
            "statement_timeout": "30000",  # 30 seconds in ms
        },
    },
)

async_session_maker: async_sessionmaker[AsyncSession] = async_sessionmaker(
    bind=engine,
    expire_on_commit=False,
    autoflush=False,
    
)


class Base(DeclarativeBase):
    pass


async def get_async_session() -> AsyncGenerator[AsyncSession, None]:
    """
    Provides an async DB session.
    
    The context manager automatically performs a rollback in case of error
    and closes the session.
    
    Transactions (commits) should be managed at the service/repository level.
    """
    async with async_session_maker() as session:
        yield session
