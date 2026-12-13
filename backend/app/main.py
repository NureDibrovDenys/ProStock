import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.bootstrap import bootstrap
from app.core.config import settings
from app.core.db import async_session_maker
from app.products.router import categories_router, router as products_router
from app.routers import auth as auth_router
from app.routers import map as map_router
from app.users.router import router as users_router
from app.warehouses.router import router as warehouses_router
from app.managers.router import router as managers_router
from app.counterparties.router import suppliers_router, recipients_router
from app.orders.router import (
    router as inbound_orders_router,
    outbound_router as outbound_orders_router,
    orders_router as orders_router,
    stock_router as stock_router,
)
from app.tasks.router import tasks_router
from app.stock.router import stock_items_router
from app.logs.router import router as logs_router
from app.reports.router import router as reports_router
from app.logs.router import router as logs_router

logging.basicConfig(
    level=logging.DEBUG if settings.DEBUG else logging.INFO,
    format="%(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("prostock")

@asynccontextmanager
async def lifespan(app: FastAPI):
    
    try:
        async with async_session_maker() as session:
            await bootstrap(session)
    except Exception:  # noqa: BLE001 - не валимо API, якщо БД тимчасово недоступна
        logger.exception("Не вдалося виконати bootstrap бази даних")
    yield

app = FastAPI(
    title="ProStock API",
    description="Backend API для системи управління ProStock",
    version="1.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition", "X-Total-Count"],
)

app.include_router(map_router.router)

app.include_router(auth_router.router)
app.include_router(users_router)
app.include_router(warehouses_router)
app.include_router(products_router)
app.include_router(categories_router)

app.include_router(managers_router)
app.include_router(suppliers_router)
app.include_router(recipients_router)
app.include_router(inbound_orders_router)
app.include_router(outbound_orders_router)
app.include_router(orders_router)
app.include_router(stock_router)
app.include_router(stock_items_router)
app.include_router(tasks_router)
app.include_router(logs_router)
app.include_router(reports_router)

app.include_router(logs_router)

@app.get("/")
def root():
    return {
        "message": "API ProStock працює!",
        "docs": "/docs",
        "version": app.version,
    }

@app.get("/api/v1/health", tags=["Service"])
async def health():
    
    from sqlalchemy import text
    from app.core.db import async_session_maker as session_maker

    database_ok = True
    try:
        async with session_maker() as session:
            await session.execute(text("SELECT 1"))
    except Exception:  # noqa: BLE001
        database_ok = False

    return {"status": "ok" if database_ok else "degraded", "database": database_ok}
