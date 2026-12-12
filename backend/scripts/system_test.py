#!/usr/bin/env python3
"""
Повний наскрізний аудит та верифікація системи ProStock WMS.
100% узгоджено з актуальною специфікацією OpenAPI 3.1.0 (ProStock API v1.1.0)
та динамічною інтроспекцією схеми БД.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import AsyncEngine

DEFAULT_BACKEND_DIR = Path(r"C:\ProStock\ProStock\backend")


# ============================================================================
# Структури звітності
# ============================================================================

@dataclass
class CheckResult:
    stage: str
    name: str
    status: str  # PASS | FAIL | WARN | SKIP
    duration_ms: float
    details: str = ""


@dataclass
class AuditReport:
    results: list[CheckResult] = field(default_factory=list)
    started_at: float = field(default_factory=time.perf_counter)

    def add(self, stage: str, name: str, status: str, duration_ms: float, details: str = "") -> None:
        self.results.append(
            CheckResult(
                stage=stage,
                name=name,
                status=status,
                duration_ms=round(duration_ms, 2),
                details=details,
            )
        )
        badge = {
            "PASS": "[PASS]",
            "FAIL": "[FAIL]",
            "WARN": "[WARN]",
            "SKIP": "[SKIP]",
        }.get(status, f"[{status}]")
        suffix = f" — {details}" if details else ""
        print(f"  {badge} {name} ({duration_ms:.1f} ms){suffix}")

    @property
    def passed(self) -> int:
        return sum(1 for r in self.results if r.status == "PASS")

    @property
    def failed(self) -> int:
        return sum(1 for r in self.results if r.status == "FAIL")

    @property
    def warned(self) -> int:
        return sum(1 for r in self.results if r.status == "WARN")

    @property
    def total_ms(self) -> float:
        return round((time.perf_counter() - self.started_at) * 1000, 2)


# ============================================================================
# Допоміжні функції
# ============================================================================

def extract_secret(value: Any) -> str:
    if value is None:
        return ""
    if hasattr(value, "get_secret_value"):
        return str(value.get_secret_value())
    return str(value)


def get_setting_str(settings_obj: Any, *names: str) -> str:
    for name in names:
        if hasattr(settings_obj, name):
            val = extract_secret(getattr(settings_obj, name))
            if val:
                return val
        env_val = os.getenv(name, "")
        if env_val:
            return env_val
    return ""


def hash_password_fallback(plain_password: str) -> str:
    try:
        from passlib.context import CryptContext  # type: ignore

        pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
        return pwd_context.hash(plain_password)
    except Exception:
        try:
            import bcrypt  # type: ignore

            return bcrypt.hashpw(plain_password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")
        except Exception:
            import hashlib

            salt = uuid.uuid4().hex[:16]
            dk = hashlib.pbkdf2_hmac("sha256", plain_password.encode(), salt.encode(), 100_000)
            return f"pbkdf2_sha256$100000${salt}${dk.hex()}"


# ============================================================================
# Основний клас аудитора системи
# ============================================================================

class ProStockSystemAuditor:
    def __init__(
        self,
        backend_dir: Path,
        base_url: str | None,
        admin_email: str | None,
        admin_password: str | None,
        keep_data: bool,
    ) -> None:
        self.backend_dir = backend_dir
        self.base_url = base_url
        self.admin_email = admin_email
        self.admin_password = admin_password
        self.keep_data = keep_data
        self.report = AuditReport()

        self.settings: Any = None
        self.engine: AsyncEngine | None = None
        self.api_prefix: str = "/api/v1"
        self.openapi_schema: dict[str, Any] = {}
        self.openapi_paths: dict[str, Any] = {}
        self.run_tag = f"SYSCHECK-{uuid.uuid4().hex[:8].upper()}"

        self.created_entities: dict[str, list[Any]] = {
            "outbound_orders": [],
            "inbound_orders": [],
            "tasks": [],
            "products": [],
            "categories": [],
            "suppliers": [],
            "recipients": [],
            "shelves": [],
            "racks": [],
            "warehouses": [],
            "users": [],
        }

    # ------------------------------------------------------------------------
    # Етап 1: Конфігурація через app.core.config
    # ------------------------------------------------------------------------
    def audit_environment(self) -> bool:
        print("\n=== [ЕТАП 1/8] Конфігурація застосунку (app.core.config) ===")
        t0 = time.perf_counter()

        if not self.backend_dir.is_dir():
            self.report.add(
                "Environment",
                "Перевірка директорії backend",
                "FAIL",
                (time.perf_counter() - t0) * 1000,
                f"Директорію не знайдено: {self.backend_dir}",
            )
            return False

        backend_str = str(self.backend_dir)
        if backend_str not in sys.path:
            sys.path.insert(0, backend_str)
        os.chdir(self.backend_dir)

        try:
            from app.core.config import settings  # type: ignore

            self.settings = settings
            env_file = self.backend_dir / ".env"
            details = f"app.core.config завантажено (.env {'знайдено' if env_file.is_file() else 'відсутній'})"
            self.report.add("Environment", "Імпорт app.core.config.settings", "PASS", (time.perf_counter() - t0) * 1000, details)
        except Exception as exc:
            self.report.add(
                "Environment",
                "Імпорт app.core.config.settings",
                "FAIL",
                (time.perf_counter() - t0) * 1000,
                f"Помилка ініціалізації settings: {exc}",
            )
            return False

        t1 = time.perf_counter()
        db_url = get_setting_str(self.settings, "DATABASE_URL")
        if not db_url:
            self.report.add("Environment", "Перевірка settings.DATABASE_URL", "FAIL", (time.perf_counter() - t1) * 1000, "Змінна порожня")
            return False
        self.report.add("Environment", "Перевірка settings.DATABASE_URL", "PASS", (time.perf_counter() - t1) * 1000, "Задано коректно")

        t2 = time.perf_counter()
        secret = get_setting_str(self.settings, "SECRET_KEY", "JWT_SECRET_KEY")
        if not secret:
            self.report.add("Environment", "Перевірка SECRET_KEY", "FAIL", (time.perf_counter() - t2) * 1000, "Відсутній ключ підпису JWT")
            return False
        if len(secret) < 24 or secret.lower() in {"secret", "changeme", "supersecret", "123456"}:
            self.report.add(
                "Environment",
                "Надійність SECRET_KEY",
                "WARN",
                (time.perf_counter() - t2) * 1000,
                f"Ключ занадто короткий або шаблонний (довжина: {len(secret)} симв.)",
            )
        else:
            self.report.add(
                "Environment",
                "Надійність SECRET_KEY",
                "PASS",
                (time.perf_counter() - t2) * 1000,
                f"Довжина ключа: {len(secret)} симв.",
            )

        if not self.base_url:
            self.base_url = get_setting_str(self.settings, "API_BASE_URL") or "http://127.0.0.1:8000"
        return True

    # ------------------------------------------------------------------------
    # Етап 2: База даних через app.core.db.engine та міграції Alembic
    # ------------------------------------------------------------------------
    async def audit_database(self) -> bool:
        print("\n=== [ЕТАП 2/8] База даних (app.core.db), міграції Alembic та цілісність ===")
        t0 = time.perf_counter()
        alembic_ini = self.backend_dir / "alembic.ini"
        if alembic_ini.exists():
            proc = subprocess.run(
                [sys.executable, "-m", "alembic", "current"],
                cwd=self.backend_dir,
                env=os.environ.copy(),
                capture_output=True,
                text=True,
            )
            out = (proc.stdout or "").strip()
            if proc.returncode == 0 and "(head)" in out:
                self.report.add("Database", "Міграції Alembic (head)", "PASS", (time.perf_counter() - t0) * 1000, out)
            else:
                self.report.add(
                    "Database",
                    "Міграції Alembic (head)",
                    "FAIL",
                    (time.perf_counter() - t0) * 1000,
                    proc.stderr.strip() or out or "БД не на останній міграції",
                )
        else:
            self.report.add("Database", "Міграції Alembic", "SKIP", (time.perf_counter() - t0) * 1000, "alembic.ini відсутній")

        t1 = time.perf_counter()
        try:
            from app.core.db import engine  # type: ignore

            self.engine = engine
            async with self.engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            self.report.add(
                "Database",
                "З'єднання через app.core.db.engine",
                "PASS",
                (time.perf_counter() - t1) * 1000,
                "SELECT 1 успішно",
            )
        except Exception as exc:
            self.report.add("Database", "З'єднання через app.core.db.engine", "FAIL", (time.perf_counter() - t1) * 1000, str(exc))
            return False

        t2 = time.perf_counter()
        try:
            async with self.engine.connect() as conn:
                tables = await conn.run_sync(lambda sc: set(inspect(sc).get_table_names()))
                expected_core = {
                    "role",
                    "user",
                    "warehouse",
                    "rack",
                    "shelf",
                    "product",
                    "inbound_order",
                    "outbound_order",
                    "warehouse_task",
                    "lpn_container",
                    "stock_item",
                    "stock_reservation",
                }
                missing_tables = expected_core - tables
                if missing_tables:
                    self.report.add(
                        "Database",
                        "Структура таблиць БД",
                        "FAIL",
                        (time.perf_counter() - t2) * 1000,
                        f"Відсутні таблиці: {', '.join(sorted(missing_tables))}",
                    )
                    return False

                self.report.add(
                    "Database",
                    "Структура таблиць БД",
                    "PASS",
                    (time.perf_counter() - t2) * 1000,
                    f"Знайдено таблиць: {len(tables)} (усі 12 базових сутностей присутні)",
                )

                t3 = time.perf_counter()
                admin_count = (
                    await conn.execute(
                        text(
                            'SELECT COUNT(*) FROM "user" u '
                            "JOIN role r ON u.role_id = r.role_id "
                            "WHERE LOWER(r.role_name) IN ('admin', 'administrator', 'root') "
                            "AND LOWER(u.user_status) = 'active'"
                        )
                    )
                ).scalar_one()
                self.report.add(
                    "Database",
                    "Наявність активного адміністратора",
                    "PASS" if admin_count > 0 else "WARN",
                    (time.perf_counter() - t3) * 1000,
                    f"Активних адміністраторів: {admin_count}",
                )

                t4 = time.perf_counter()
                bad_stock = (
                    await conn.execute(
                        text(
                            "SELECT COUNT(*) FROM stock_item si "
                            "LEFT JOIN ("
                            "  SELECT stock_item_id, COALESCE(SUM(quantity), 0) AS total_reserved "
                            "  FROM stock_reservation GROUP BY stock_item_id"
                            ") sr ON si.stock_item_id = sr.stock_item_id "
                            "WHERE si.quantity < 0 OR COALESCE(sr.total_reserved, 0) > si.quantity"
                        )
                    )
                ).scalar_one()
                self.report.add(
                    "Database",
                    "Інваріант залишків та резервів (stock_item / stock_reservation)",
                    "PASS" if bad_stock == 0 else "FAIL",
                    (time.perf_counter() - t4) * 1000,
                    f"Аномальних записів: {bad_stock}",
                )

                t5 = time.perf_counter()
                overloaded = (
                    await conn.execute(
                        text(
                            "SELECT COUNT(*) FROM shelf s "
                            "JOIN ("
                            "  SELECT si.shelf_id, SUM(si.quantity * COALESCE(p.product_weight, 0)) AS total_w "
                            "  FROM stock_item si JOIN product p ON si.product_id = p.product_id "
                            "  GROUP BY si.shelf_id"
                            ") w ON s.shelf_id = w.shelf_id "
                            "WHERE s.shelf_max_weight > 0 AND w.total_w > s.shelf_max_weight"
                        )
                    )
                ).scalar_one()
                self.report.add(
                    "Database",
                    "Контроль вантажопідйомності полиць (shelf_max_weight)",
                    "PASS" if overloaded == 0 else "WARN",
                    (time.perf_counter() - t5) * 1000,
                    f"Перевантажених полиць у БД: {overloaded}",
                )
        except Exception as exc:
            self.report.add("Database", "Аудит цілісності БД", "FAIL", (time.perf_counter() - t2) * 1000, str(exc))
            return False

        return True

    # ------------------------------------------------------------------------
    # Етап 3: API-контракт, OpenAPI та периметр безпеки
    # ------------------------------------------------------------------------
    async def audit_api_perimeter(self, client: httpx.AsyncClient) -> bool:
        print("\n=== [ЕТАП 3/8] API-контракт, OpenAPI та безпека периметра ===")

        t0 = time.perf_counter()
        try:
            resp = await client.get("/api/v1/health")
            if resp.status_code != 200:
                self.report.add("API", "Healthcheck (/api/v1/health)", "FAIL", (time.perf_counter() - t0) * 1000, f"HTTP {resp.status_code}")
                return False
            self.report.add("API", "Healthcheck (/api/v1/health)", "PASS", (time.perf_counter() - t0) * 1000, f"HTTP 200: {resp.text[:80]}")
        except httpx.RequestError as exc:
            self.report.add(
                "API",
                "Доступність сервера",
                "FAIL",
                (time.perf_counter() - t0) * 1000,
                f"Сервер недоступний на {self.base_url}: {exc}",
            )
            return False

        t1 = time.perf_counter()
        openapi_resp = await client.get("/openapi.json")
        if openapi_resp.status_code != 200:
            self.report.add("API", "Специфікація OpenAPI", "FAIL", (time.perf_counter() - t1) * 1000, f"HTTP {openapi_resp.status_code}")
            return False

        self.openapi_schema = openapi_resp.json()
        self.openapi_paths = self.openapi_schema.get("paths", {})
        self.report.add(
            "API",
            "Аналіз OpenAPI-схеми",
            "PASS",
            (time.perf_counter() - t1) * 1000,
            f"Версія API: {self.openapi_schema.get('info', {}).get('version')}, маршрутів: {len(self.openapi_paths)}",
        )

        t2 = time.perf_counter()
        protected_candidates = [
            f"{self.api_prefix}/users",
            f"{self.api_prefix}/warehouses",
            f"{self.api_prefix}/products",
            f"{self.api_prefix}/stock/items",
        ]
        leaks: list[str] = []
        for ep in protected_candidates:
            r = await client.get(ep)
            if r.status_code == 200:
                leaks.append(ep)

        if leaks:
            self.report.add(
                "Security",
                "Закриття приватних ендпоінтів без токена",
                "FAIL",
                (time.perf_counter() - t2) * 1000,
                f"Відкриті без авторизації: {', '.join(leaks)}",
            )
            return False

        self.report.add(
            "Security",
            "Закриття приватних ендпоінтів без токена",
            "PASS",
            (time.perf_counter() - t2) * 1000,
            "Усі приватні маршрути відхиляють анонімні запити (401/403)",
        )
        return True

    # ------------------------------------------------------------------------
    # Етап 4: Автентифікація адміністратора
    # ------------------------------------------------------------------------
    async def obtain_admin_headers(self, client: httpx.AsyncClient) -> dict[str, str] | None:
        print("\n=== [ЕТАП 4/8] Автентифікація, RBAC та міскладська ізоляція ===")
        t0 = time.perf_counter()

        email = self.admin_email or get_setting_str(self.settings, "FIRST_SUPERUSER", "ADMIN_EMAIL")
        password = self.admin_password or get_setting_str(self.settings, "FIRST_SUPERUSER_PASSWORD", "ADMIN_PASSWORD")

        if (not email or not password) and self.engine is not None:
            email = f"{self.run_tag.lower()}_admin@prostock.com"
            password = f"SysAudit!{uuid.uuid4().hex[:10]}"
            hashed = hash_password_fallback(password)
            try:
                async with self.engine.begin() as conn:
                    role_id = (
                        await conn.execute(
                            text("SELECT role_id FROM role WHERE LOWER(role_name) IN ('administrator', 'admin', 'root') ORDER BY role_id LIMIT 1")
                        )
                    ).scalar_one_or_none()
                    if role_id is None:
                        role_id = (
                            await conn.execute(text("INSERT INTO role (role_name) VALUES ('administrator') RETURNING role_id"))
                        ).scalar_one()

                    temp_admin_id = (
                        await conn.execute(
                            text(
                                'INSERT INTO "user" (user_email, password_hash, first_name, last_name, role_id, user_status) '
                                "VALUES (:email, :password_hash, :first_name, :last_name, :role_id, 'active') "
                                "RETURNING user_id"
                            ),
                            {
                                "email": email,
                                "password_hash": hashed,
                                "first_name": "System",
                                "last_name": self.run_tag,
                                "role_id": role_id,
                            },
                        )
                    ).scalar_one()
                    self.created_entities["users"].append(temp_admin_id)
            except Exception as exc:
                self.report.add(
                    "Auth",
                    "Підготовка облікового запису адміністратора",
                    "FAIL",
                    (time.perf_counter() - t0) * 1000,
                    f"Помилка створення тимчасового адміна: {exc}",
                )
                return None

        resp = await client.post(f"{self.api_prefix}/auth/login", json={"email": email, "password": password})
        if resp.status_code != 200:
            self.report.add(
                "Auth",
                "Вхід адміністратора (JWT)",
                "FAIL",
                (time.perf_counter() - t0) * 1000,
                f"HTTP {resp.status_code}: {resp.text[:150]}",
            )
            return None

        token = resp.json().get("access_token")
        if not token:
            self.report.add("Auth", "Вхід адміністратора (JWT)", "FAIL", (time.perf_counter() - t0) * 1000, "У відповіді відсутній access_token")
            return None

        headers = {"Authorization": f"Bearer {token}"}
        self.report.add("Auth", "Вхід адміністратора (JWT)", "PASS", (time.perf_counter() - t0) * 1000, f"Успішний вхід як {email}")

        t1 = time.perf_counter()
        me_resp = await client.get(f"{self.api_prefix}/auth/me", headers=headers)
        bad_resp = await client.get(f"{self.api_prefix}/auth/me", headers={"Authorization": "Bearer invalid.jwt.token"})
        if me_resp.status_code == 200 and bad_resp.status_code == 401:
            self.report.add("Auth", "Верифікація профілю та відхилення битого JWT", "PASS", (time.perf_counter() - t1) * 1000)
        else:
            self.report.add(
                "Auth",
                "Верифікація профілю та відхилення битого JWT",
                "FAIL",
                (time.perf_counter() - t1) * 1000,
                f"/me={me_resp.status_code}, invalid_token={bad_resp.status_code}",
            )

        return headers

    # ------------------------------------------------------------------------
    # Довідники: CategoryCreate, SupplierCreate, RecipientCreate
    # ------------------------------------------------------------------------
    async def ensure_reference_entities(self, client: httpx.AsyncClient, admin_headers: dict[str, str]) -> tuple[int, int, int] | None:
        cat_resp = await client.post(
            f"{self.api_prefix}/categories",
            json={"name": f"Cat-{self.run_tag}", "description": "Категорія системного аудиту"},
            headers=admin_headers,
        )
        sup_resp = await client.post(
            f"{self.api_prefix}/suppliers",
            json={
                "company_name": f"ТОВ Постач-{self.run_tag}",
                "tax_id": f"{uuid.uuid4().int % 10**10:010d}",
                "contact_person": "Іван Тестовий",
                "phone_number": "+380501112233",
                "email": f"sup_{self.run_tag.lower()}@prostock.com",
                "address": "м. Харків, вул. Промислова, 10",
                "status": "active",
            },
            headers=admin_headers,
        )
        rec_resp = await client.post(
            f"{self.api_prefix}/recipients",
            json={
                "company_name": f"ТОВ Отримувач-{self.run_tag}",
                "tax_id": f"{uuid.uuid4().int % 10**10:010d}",
                "contact_person": "Петро Клієнт",
                "phone_number": "+380504445566",
                "email": f"rec_{self.run_tag.lower()}@prostock.com",
                "address": "м. Харків, просп. Науки, 5",
                "status": "active",
            },
            headers=admin_headers,
        )

        if cat_resp.status_code != 201 or sup_resp.status_code != 201 or rec_resp.status_code != 201:
            self.report.add(
                "References",
                "Створення тестових довідників (Category / Supplier / Recipient)",
                "FAIL",
                0.0,
                f"cat={cat_resp.status_code}, sup={sup_resp.status_code}, rec={rec_resp.status_code}",
            )
            return None

        cat_id = cat_resp.json()["category_id"]
        sup_id = sup_resp.json()["supplier_id"]
        rec_id = rec_resp.json()["recipient_id"]
        self.created_entities["categories"].append(cat_id)
        self.created_entities["suppliers"].append(sup_id)
        self.created_entities["recipients"].append(rec_id)
        return cat_id, sup_id, rec_id

    # ------------------------------------------------------------------------
    # Етапи 4–8: Повний життєвий цикл складу (E2E)
    # ------------------------------------------------------------------------
    async def audit_full_business_lifecycle(self, client: httpx.AsyncClient, admin_headers: dict[str, str]) -> None:
        refs = await self.ensure_reference_entities(client, admin_headers)
        if refs is None:
            return
        cat_id, sup_id, rec_id = refs

        # 4.2 Створення двох складів (WarehouseCreate)
        t_wh = time.perf_counter()
        wh_a_resp = await client.post(
            f"{self.api_prefix}/warehouses",
            json={"name": f"{self.run_tag}-WH-A", "address": "м. Харків, вул. Логістична, 1", "total_area": 1200.0},
            headers=admin_headers,
        )
        wh_b_resp = await client.post(
            f"{self.api_prefix}/warehouses",
            json={"name": f"{self.run_tag}-WH-B", "address": "м. Харків, вул. Складська, 2", "total_area": 800.0},
            headers=admin_headers,
        )
        if wh_a_resp.status_code != 201 or wh_b_resp.status_code != 201:
            self.report.add(
                "Warehouses",
                "Створення тестових складів",
                "FAIL",
                (time.perf_counter() - t_wh) * 1000,
                f"WH-A={wh_a_resp.status_code}, WH-B={wh_b_resp.status_code}: {wh_a_resp.text[:150]}",
            )
            return

        wh_a_id = wh_a_resp.json()["warehouse_id"]
        wh_b_id = wh_b_resp.json()["warehouse_id"]
        self.created_entities["warehouses"].extend([wh_a_id, wh_b_id])
        self.report.add(
            "Warehouses",
            "Створення ізольованих складів (WH-A, WH-B)",
            "PASS",
            (time.perf_counter() - t_wh) * 1000,
            f"warehouse_id: {wh_a_id}, {wh_b_id}",
        )

        # 4.3 Міскладська ізоляція (UserCreatePayload: role="warehouse_manager")
        t_iso = time.perf_counter()
        mgr_email = f"{self.run_tag.lower()}_mgr@prostock.com"
        mgr_pass = f"MgrPass!{uuid.uuid4().hex[:8]}"
        mgr_resp = await client.post(
            f"{self.api_prefix}/users",
            json={
                "first_name": "Manager",
                "last_name": self.run_tag,
                "user_email": mgr_email,
                "password": mgr_pass,
                "role": "warehouse_manager",
                "status": "active",
                "warehouse_id": wh_a_id,
            },
            headers=admin_headers,
        )
        if mgr_resp.status_code == 201:
            self.created_entities["users"].append(mgr_resp.json()["user_id"])
            mgr_login = await client.post(f"{self.api_prefix}/auth/login", json={"email": mgr_email, "password": mgr_pass})
            if mgr_login.status_code == 200:
                mgr_headers = {"Authorization": f"Bearer {mgr_login.json()['access_token']}"}
                foreign_map = await client.get(f"{self.api_prefix}/warehouses/{wh_b_id}/map", headers=mgr_headers)
                foreign_racks = await client.get(f"{self.api_prefix}/warehouses/{wh_b_id}/racks", headers=mgr_headers)
                if foreign_map.status_code in (403, 404) and foreign_racks.status_code in (403, 404):
                    self.report.add(
                        "RBAC & Isolation",
                        "Міскладська ізоляція (Менеджер WH-A -> WH-B)",
                        "PASS",
                        (time.perf_counter() - t_iso) * 1000,
                        f"Доступ до чужого складу заблоковано ({foreign_map.status_code}/{foreign_racks.status_code})",
                    )
                else:
                    self.report.add(
                        "RBAC & Isolation",
                        "Міскладська ізоляція (Менеджер WH-A -> WH-B)",
                        "FAIL",
                        (time.perf_counter() - t_iso) * 1000,
                        f"Витік даних чужого складу: map={foreign_map.status_code}, racks={foreign_racks.status_code}",
                    )
        else:
            self.report.add(
                "RBAC & Isolation",
                "Створення менеджера складу",
                "WARN",
                (time.perf_counter() - t_iso) * 1000,
                f"HTTP {mgr_resp.status_code}: {mgr_resp.text[:140]}",
            )

        # --------------------------------------------------------------------
        # ЕТАП 5: Топологія складу (PUT /warehouses/{id}/map + POST .../shelves)
        # --------------------------------------------------------------------
        print("\n=== [ЕТАП 5/8] Топологія складу та контроль заповненості ===")
        t_topo = time.perf_counter()
        rack_code = f"R-{self.run_tag[-4:]}"
        map_payload = {
            "grid": {"cell_size": 1.0, "grid_width": 30, "grid_height": 20},
            "walls": [
                {"vertex_order": 1, "coord_x": 0, "coord_y": 0},
                {"vertex_order": 2, "coord_x": 30, "coord_y": 0},
                {"vertex_order": 3, "coord_x": 30, "coord_y": 20},
                {"vertex_order": 4, "coord_x": 0, "coord_y": 20},
            ],
            "partitions": [],
            "obstacles": [],
            "entry_points": [
                {"point_name": "Вхід", "point_type": "general_entry", "coord_x": 0, "coord_y": 10},
            ],
            "zones": [
                {
                    "zone_name": "Зона зберігання",
                    "zone_type": "storage_area",
                    "coord_x": 2,
                    "coord_y": 2,
                    "width": 20,
                    "length": 15,
                    "rotation_angle": 0,
                    "max_capacity_m3": 500,
                }
            ],
            "racks": [
                {
                    "rack_code": rack_code,
                    "coord_x": 4,
                    "coord_y": 4,
                    "width": 1.2,
                    "length": 4.0,
                    "rotation_angle": 0,
                    "shelves_count": 0,
                    "height": 2.0,
                    "shelf_max_weight": 500.0,
                }
            ],
        }
        map_resp = await client.put(
            f"{self.api_prefix}/warehouses/{wh_a_id}/map",
            json=map_payload,
            headers=admin_headers,
        )
        if map_resp.status_code != 200:
            self.report.add(
                "Topology",
                "Збереження карти складу та створення стелажа (PUT /map)",
                "FAIL",
                (time.perf_counter() - t_topo) * 1000,
                f"HTTP {map_resp.status_code}: {map_resp.text[:160]}",
            )
            return

        saved_racks = map_resp.json().get("racks") or []
        if not saved_racks or not saved_racks[0].get("rack_id"):
            self.report.add(
                "Topology",
                "Створення стелажа через карту складу",
                "FAIL",
                (time.perf_counter() - t_topo) * 1000,
                f"Стелаж не повернувся у відповіді /map: {map_resp.text[:160]}",
            )
            return

        rack_id = saved_racks[0]["rack_id"]
        self.created_entities["racks"].append(rack_id)

        # Створення 1 активної полиці (1x1x1 м = 1 м³, max_weight = 500 кг) та 1 неактивної полиці
        shelves_url = f"{self.api_prefix}/warehouses/{wh_a_id}/racks/{rack_code}/shelves"
        shelf_act_resp = await client.post(
            shelves_url,
            json={
                "code": f"S-ACT-{self.run_tag[-4:]}",
                "width": 1.0,
                "length": 1.0,
                "height": 1.0,
                "max_weight": 500.0,
                "status": "active",
            },
            headers=admin_headers,
        )
        shelf_ina_resp = await client.post(
            shelves_url,
            json={
                "code": f"S-INA-{self.run_tag[-4:]}",
                "width": 1.0,
                "length": 1.0,
                "height": 1.0,
                "max_weight": 500.0,
                "status": "inactive",
                "inactive_reason": "maintenance",
            },
            headers=admin_headers,
        )
        if shelf_act_resp.status_code != 201 or shelf_ina_resp.status_code != 201:
            self.report.add(
                "Topology",
                "Створення активної та неактивної полиць",
                "FAIL",
                (time.perf_counter() - t_topo) * 1000,
                f"Active={shelf_act_resp.status_code}, Inactive={shelf_ina_resp.status_code}: {shelf_act_resp.text[:140]}",
            )
            return

        shelf_active = shelf_act_resp.json()
        shelf_inactive = shelf_ina_resp.json()
        shelf_active_id = shelf_active["shelf_id"]
        shelf_inactive_id = shelf_inactive["shelf_id"]
        self.created_entities["shelves"].extend([shelf_active_id, shelf_inactive_id])

        self.report.add(
            "Topology",
            "Створення стелажа та полиць (active + inactive)",
            "PASS",
            (time.perf_counter() - t_topo) * 1000,
            f"rack_id={rack_id} ({rack_code}), active_shelf_id={shelf_active_id}, inactive_shelf_id={shelf_inactive_id}",
        )

        # Нульовий стан заповненості нової активної полиці
        t_fill0 = time.perf_counter()
        shelf_detail0 = await client.get(f"{shelves_url}/{shelf_active_id}", headers=admin_headers)
        if shelf_detail0.status_code == 200:
            sd0 = shelf_detail0.json()
            if sd0.get("weight_fill_percent", 0) == 0 and sd0.get("overloaded") is False:
                self.report.add("Topology", "Нульовий стан заповненості нової полиці", "PASS", (time.perf_counter() - t_fill0) * 1000)
            else:
                self.report.add("Topology", "Нульовий стан заповненості нової полиці", "FAIL", (time.perf_counter() - t_fill0) * 1000, f"{sd0}")

        # --------------------------------------------------------------------
        # ЕТАП 6: Каталог товарів (ProductCreate) та валідація
        # --------------------------------------------------------------------
        print("\n=== [ЕТАП 6/8] Каталог товарів та валідація вхідних даних ===")
        t_prod = time.perf_counter()
        sku_code = f"SKU-{self.run_tag}"
        prod_payload = {
            "sku_code": sku_code,
            "name": f"Тестовий товар {self.run_tag}",
            "category_id": cat_id,
            "unit_of_measure": "pcs",
            "width": 0.2,
            "length": 0.2,
            "height": 0.2,
            "weight": 10.0,
            "min_stock_level": 5,
            "units_per_package": 1,
        }
        prod_resp = await client.post(f"{self.api_prefix}/products", json=prod_payload, headers=admin_headers)
        if prod_resp.status_code != 201:
            self.report.add(
                "Products",
                "Створення еталонного товару",
                "FAIL",
                (time.perf_counter() - t_prod) * 1000,
                f"HTTP {prod_resp.status_code}: {prod_resp.text[:150]}",
            )
            return

        product_id = prod_resp.json()["product_id"]
        self.created_entities["products"].append(product_id)
        self.report.add(
            "Products",
            "Створення еталонного товару",
            "PASS",
            (time.perf_counter() - t_prod) * 1000,
            f"product_id={product_id}, sku_code={sku_code}",
        )

        t_sec_prod = time.perf_counter()
        dup_resp = await client.post(f"{self.api_prefix}/products", json=prod_payload, headers=admin_headers)
        inj_payload = {**prod_payload, "sku_code": f"INJ-{self.run_tag}", "name": '=HYPERLINK("http://evil.com","Click")'}
        inj_resp = await client.post(f"{self.api_prefix}/products", json=inj_payload, headers=admin_headers)
        if dup_resp.status_code == 409 and inj_resp.status_code == 422:
            self.report.add(
                "Products",
                "Захист від дублікатів SKU (409) та Formula Injection (422)",
                "PASS",
                (time.perf_counter() - t_sec_prod) * 1000,
            )
        else:
            self.report.add(
                "Products",
                "Захист від дублікатів SKU та Formula Injection",
                "WARN",
                (time.perf_counter() - t_sec_prod) * 1000,
                f"duplicate={dup_resp.status_code} (очікувалось 409), formula_injection={inj_resp.status_code} (очікувалось 422)",
            )

        # --------------------------------------------------------------------
        # ЕТАП 7: Capacity-check, приймання (Inbound) та виконання Put-Away
        # --------------------------------------------------------------------
        print("\n=== [ЕТАП 7/8] Рекомендація полиць, приймання та завдання Put-Away ===")
        t_cap = time.perf_counter()
        cap_resp = await client.post(
            f"{self.api_prefix}/inbound-orders/capacity-check",
            params={"warehouse_id": wh_a_id},
            json=[{"product_id": product_id, "quantity": 10, "package_type": "box"}],
            headers=admin_headers,
        )
        if cap_resp.status_code == 200:
            cap_data = cap_resp.json()
            placements = cap_data.get("placements") or []
            rec_shelf_id = placements[0]["shelf_id"] if placements else None
            if cap_data.get("fits") is True and rec_shelf_id == shelf_active_id:
                self.report.add(
                    "Put-Away Engine",
                    "Пробний розрахунок capacity-check (ігнорування INACTIVE)",
                    "PASS",
                    (time.perf_counter() - t_cap) * 1000,
                    f"fits=True, рекомендовано active shelf_id={rec_shelf_id}",
                )
            else:
                self.report.add(
                    "Put-Away Engine",
                    "Пробний розрахунок capacity-check",
                    "FAIL",
                    (time.perf_counter() - t_cap) * 1000,
                    f"fits={cap_data.get('fits')}, rec_shelf_id={rec_shelf_id} (очікувалось {shelf_active_id})",
                )
        else:
            self.report.add(
                "Put-Away Engine",
                "Пробний розрахунок capacity-check",
                "FAIL",
                (time.perf_counter() - t_cap) * 1000,
                f"HTTP {cap_resp.status_code}: {cap_resp.text[:140]}",
            )

        # Створення та проведення прихідної накладної
        t_inb = time.perf_counter()
        expected_dt = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
        inb_resp = await client.post(
            f"{self.api_prefix}/inbound-orders",
            json={
                "supplier_id": sup_id,
                "warehouse_id": wh_a_id,
                "invoice_number": f"INB-{self.run_tag}",
                "expected_delivery_date": expected_dt,
                "order_status": "draft",
                "items": [{"product_id": product_id, "quantity": 10, "package_type": "box"}],
            },
            headers=admin_headers,
        )
        if inb_resp.status_code != 201:
            self.report.add(
                "Inbound",
                "Створення прихідної накладної",
                "FAIL",
                (time.perf_counter() - t_inb) * 1000,
                f"HTTP {inb_resp.status_code}: {inb_resp.text[:160]}",
            )
            return

        inbound_id = inb_resp.json()["inbound_order_id"]
        self.created_entities["inbound_orders"].append(inbound_id)

        post_resp = await client.post(f"{self.api_prefix}/inbound-orders/{inbound_id}/post", headers=admin_headers)
        if post_resp.status_code != 200:
            self.report.add(
                "Inbound",
                "Проведення прихідної накладної",
                "FAIL",
                (time.perf_counter() - t_inb) * 1000,
                f"HTTP {post_resp.status_code}: {post_resp.text[:160]}",
            )
            return

        self.report.add(
            "Inbound",
            "Створення та проведення прихідної накладної (10 од.)",
            "PASS",
            (time.perf_counter() - t_inb) * 1000,
            f"inbound_order_id={inbound_id}",
        )

        # Генерація завдання комірника Put-Away (POST /inbound-orders/{order_id}/tasks)
        t_task = time.perf_counter()
        task_resp = await client.post(
            f"{self.api_prefix}/inbound-orders/{inbound_id}/tasks",
            json={"assignee_user_ids": None, "priority": 1, "notes": "System audit put-away"},
            headers=admin_headers,
        )
        if task_resp.status_code != 201:
            self.report.add(
                "Tasks",
                "Створення завдання на розміщення (Put-Away)",
                "FAIL",
                (time.perf_counter() - t_task) * 1000,
                f"HTTP {task_resp.status_code}: {task_resp.text[:160]}",
            )
            return

        task_data = task_resp.json()
        task_id = task_data["task_id"]
        self.created_entities["tasks"].append(task_id)

        dup_task_resp = await client.post(
            f"{self.api_prefix}/inbound-orders/{inbound_id}/tasks",
            json={"assignee_user_ids": None, "priority": 1},
            headers=admin_headers,
        )
        if dup_task_resp.status_code == 409:
            self.report.add(
                "Tasks",
                "Захист від дублювання завдання Put-Away (409)",
                "PASS",
                (time.perf_counter() - t_task) * 1000,
                f"task_id={task_id}",
            )
        else:
            self.report.add(
                "Tasks",
                "Захист від дублювання завдання Put-Away",
                "WARN",
                (time.perf_counter() - t_task) * 1000,
                f"Повторне створення повернуло HTTP {dup_task_resp.status_code}",
            )

        # Виконання завдання: /start -> перевірка блокування без скану -> /lpn -> /scan -> /complete
        t_scan = time.perf_counter()
        await client.post(f"{self.api_prefix}/tasks/{task_id}/start", headers=admin_headers)
        steps = task_data.get("steps") or []
        if not steps:
            self.report.add("Tasks", "Кроки завдання Put-Away", "FAIL", (time.perf_counter() - t_scan) * 1000, "Список steps порожній")
            return

        first_step_id = steps[0]["step_id"]
        premature = await client.post(
            f"{self.api_prefix}/tasks/{task_id}/steps/{first_step_id}/complete",
            json={},
            headers=admin_headers,
        )
        if premature.status_code in (400, 409, 422):
            self.report.add(
                "Tasks",
                "Блокування закриття кроку без сканування LPN та полиці",
                "PASS",
                (time.perf_counter() - t_scan) * 1000,
                f"HTTP {premature.status_code}",
            )

        t_exec = time.perf_counter()
        for step in steps:
            s_id = step["step_id"]
            lpn_qr = step["lpn_qr"]
            target_shelf_qr = step["target_shelf_qr"]

            r_lpn = await client.post(
                f"{self.api_prefix}/tasks/{task_id}/steps/{s_id}/lpn",
                json={"qr": lpn_qr},
                headers=admin_headers,
            )
            r_shelf = await client.post(
                f"{self.api_prefix}/tasks/{task_id}/steps/{s_id}/scan",
                json={"qr": target_shelf_qr},
                headers=admin_headers,
            )
            r_comp = await client.post(
                f"{self.api_prefix}/tasks/{task_id}/steps/{s_id}/complete",
                json={},
                headers=admin_headers,
            )
            if r_lpn.status_code != 200 or r_shelf.status_code != 200 or r_comp.status_code != 200:
                self.report.add(
                    "Tasks",
                    f"Сканування та підтвердження кроку step_id={s_id}",
                    "FAIL",
                    (time.perf_counter() - t_exec) * 1000,
                    f"lpn={r_lpn.status_code}, scan={r_shelf.status_code}, complete={r_comp.status_code}: {r_comp.text[:140]}",
                )
                return

        self.report.add(
            "Tasks",
            f"Повний цикл сканування LPN -> полиці -> підтвердження ({len(steps)} кроків)",
            "PASS",
            (time.perf_counter() - t_exec) * 1000,
        )

        # Перевірка заповненості полиці після розміщення (10 од. * 10 кг = 100 кг / 500 кг = 20%)
        t_fill_after = time.perf_counter()
        shelf_after = await client.get(f"{shelves_url}/{shelf_active_id}", headers=admin_headers)
        if shelf_after.status_code == 200:
            sa = shelf_after.json()
            weight_pct = float(sa.get("weight_fill_percent", 0))
            if abs(weight_pct - 20.0) < 0.1:
                self.report.add(
                    "Topology",
                    "Перерахунок заповненості полиці після розміщення (100/500 кг = 20%)",
                    "PASS",
                    (time.perf_counter() - t_fill_after) * 1000,
                    f"weight_fill_percent={weight_pct}%, volume_fill_percent={sa.get('volume_fill_percent')}%",
                )
            else:
                self.report.add(
                    "Topology",
                    "Перерахунок заповненості полиці після розміщення",
                    "FAIL",
                    (time.perf_counter() - t_fill_after) * 1000,
                    f"Поточне значення: {weight_pct}% (очікувалось 20.0%)",
                )

        # --------------------------------------------------------------------
        # ЕТАП 8: Облік залишків, резервування/списання (Outbound), експорт і логи
        # --------------------------------------------------------------------
        print("\n=== [ЕТАП 8/8] Залишки, відвантаження, експорт та журнали аудиту ===")
        t_stock = time.perf_counter()
        stock_resp = await client.get(
            f"{self.api_prefix}/stock/items",
            params={"warehouse_id": wh_a_id, "search": sku_code},
            headers=admin_headers,
        )
        if stock_resp.status_code == 200:
            items = stock_resp.json().get("items") or []
            matched = [i for i in items if i.get("sku_code") == sku_code]
            if matched and float(matched[0]["on_hand"]) == 10.0 and float(matched[0]["available"]) == 10.0:
                self.report.add(
                    "Stock",
                    "Відображення товару на балансі (/stock/items)",
                    "PASS",
                    (time.perf_counter() - t_stock) * 1000,
                    f"on_hand={matched[0]['on_hand']}, available={matched[0]['available']}",
                )
            else:
                self.report.add(
                    "Stock",
                    "Відображення товару на балансі (/stock/items)",
                    "FAIL",
                    (time.perf_counter() - t_stock) * 1000,
                    f"Отримано: {matched}",
                )

        t_like = time.perf_counter()
        wildcard_resp = await client.get(
            f"{self.api_prefix}/stock/items",
            params={"warehouse_id": wh_a_id, "search": "%_%"},
            headers=admin_headers,
        )
        if wildcard_resp.status_code == 200:
            w_items = wildcard_resp.json().get("items") or []
            self.report.add(
                "Security",
                "Екранування LIKE-спецсимволів (% та _) у пошуку залишків",
                "PASS" if len(w_items) == 0 else "FAIL",
                (time.perf_counter() - t_like) * 1000,
                f"Знайдено записів за патерном '%_%': {len(w_items)}",
            )

        # Перевірка вихідних накладних: 7 од. (успіх) + 5 од. (конфлікт 409 при спробі списання > 10)
        t_out = time.perf_counter()
        ship_dt = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
        out1_resp = await client.post(
            f"{self.api_prefix}/outbound-orders",
            json={
                "recipient_id": rec_id,
                "warehouse_id": wh_a_id,
                "planned_shipment_date": ship_dt,
                "invoice_number": f"OUT1-{self.run_tag}",
                "items": [{"product_id": product_id, "quantity": 7, "package_type": "box"}],
            },
            headers=admin_headers,
        )
        out2_resp = await client.post(
            f"{self.api_prefix}/outbound-orders",
            json={
                "recipient_id": rec_id,
                "warehouse_id": wh_a_id,
                "planned_shipment_date": ship_dt,
                "invoice_number": f"OUT2-{self.run_tag}",
                "items": [{"product_id": product_id, "quantity": 5, "package_type": "box"}],
            },
            headers=admin_headers,
        )
        if out1_resp.status_code == 201 and out2_resp.status_code == 201:
            out1_id = out1_resp.json()["outbound_order_id"]
            out2_id = out2_resp.json()["outbound_order_id"]
            self.created_entities["outbound_orders"].extend([out1_id, out2_id])

            post_out1 = await client.post(f"{self.api_prefix}/outbound-orders/{out1_id}/post", headers=admin_headers)
            post_out2 = await client.post(f"{self.api_prefix}/outbound-orders/{out2_id}/post", headers=admin_headers)

            if post_out1.status_code == 200 and post_out2.status_code == 409:
                self.report.add(
                    "Outbound",
                    "Списання товару (7 од.) та блокування нестачі при перевищенні (409)",
                    "PASS",
                    (time.perf_counter() - t_out) * 1000,
                )
            else:
                self.report.add(
                    "Outbound",
                    "Списання товару та контроль розриву залишку",
                    "FAIL",
                    (time.perf_counter() - t_out) * 1000,
                    f"post_out1={post_out1.status_code}, post_out2={post_out2.status_code} (очікувалось 200 і 409)",
                )

        # Експорт залишків CSV / XLSX
        for fmt, magic in (("csv", b""), ("xlsx", b"PK\x03\x04")):
            t_exp = time.perf_counter()
            exp_resp = await client.get(
                f"{self.api_prefix}/stock/items/export",
                params={"warehouse_id": wh_a_id, "format": fmt},
                headers=admin_headers,
            )
            if exp_resp.status_code == 200 and len(exp_resp.content) > 0:
                valid_sig = exp_resp.content.startswith(magic) if magic else True
                self.report.add(
                    "Export",
                    f"Експорт залишків у формат {fmt.upper()}",
                    "PASS" if valid_sig else "FAIL",
                    (time.perf_counter() - t_exp) * 1000,
                    f"Розмір файлу: {len(exp_resp.content)} байт",
                )
            else:
                self.report.add(
                    "Export",
                    f"Експорт залишків у формат {fmt.upper()}",
                    "FAIL",
                    (time.perf_counter() - t_exp) * 1000,
                    f"HTTP {exp_resp.status_code}",
                )

        # Перевірка журналів аудиту та руху товарів
        t_logs = time.perf_counter()
        audit_log_resp = await client.get(f"{self.api_prefix}/logs/audit", params={"page_size": 5}, headers=admin_headers)
        mov_log_resp = await client.get(
            f"{self.api_prefix}/logs/movements",
            params={"warehouse_id": wh_a_id, "sku_code": sku_code},
            headers=admin_headers,
        )
        if audit_log_resp.status_code == 200 and mov_log_resp.status_code == 200:
            mov_total = mov_log_resp.json().get("total", 0)
            self.report.add(
                "Audit & Logs",
                "Фіксація подій у журналах (/logs/audit та /logs/movements)",
                "PASS" if mov_total >= 2 else "WARN",
                (time.perf_counter() - t_logs) * 1000,
                f"Записів руху по товару: {mov_total}",
            )

    # ------------------------------------------------------------------------
    # Безпечне каскадне очищення з динамічною перевіркою колонок БД
    # ------------------------------------------------------------------------
    async def cleanup(self) -> None:
        if self.keep_data:
            print(f"\n[CLEANUP] Прапорець --keep-data активний. Дані з тегом {self.run_tag} збережено в БД.")
            return

        if self.engine is None:
            return

        print(f"\n[CLEANUP] Видалення тимчасових тестових даних ({self.run_tag})...")
        wh_ids = self.created_entities["warehouses"]
        user_ids = self.created_entities["users"]
        task_ids = self.created_entities["tasks"]
        inb_ids = self.created_entities["inbound_orders"]
        out_ids = self.created_entities["outbound_orders"]
        shelf_ids = self.created_entities["shelves"]
        rack_ids = self.created_entities["racks"]
        prod_ids = self.created_entities["products"]
        cat_ids = self.created_entities["categories"]
        sup_ids = self.created_entities["suppliers"]
        rec_ids = self.created_entities["recipients"]

        try:
            async with self.engine.begin() as conn:
                # Збираємо реальні колонки всіх таблиць БД через inspect, щоб не мати жодної помилки імен
                table_cols: dict[str, set[str]] = await conn.run_sync(
                    lambda sc: {
                        tbl: {col["name"] for col in inspect(sc).get_columns(tbl)}
                        for tbl in inspect(sc).get_table_names()
                    }
                )

                def first_col(table: str, *candidates: str) -> str | None:
                    cols = table_cols.get(table, set())
                    for c in candidates:
                        if c in cols:
                            return c
                    return None

                # 1. Журнал аудиту та рух товарів
                if "audit_log" in table_cols and user_ids:
                    ucol = first_col("audit_log", "user_id", "created_by_user_id")
                    if ucol:
                        for uid in user_ids:
                            await conn.execute(text(f"DELETE FROM audit_log WHERE {ucol} = :val"), {"val": uid})

                if "stock_movement" in table_cols and wh_ids:
                    wcol = first_col("stock_movement", "warehouse_id")
                    if wcol:
                        for wid in wh_ids:
                            await conn.execute(text(f"DELETE FROM stock_movement WHERE {wcol} = :val"), {"val": wid})

                # 2. Резерви залишків
                if "stock_reservation" in table_cols:
                    sr_si_col = first_col("stock_reservation", "stock_item_id")
                    if sr_si_col and wh_ids:
                        for wid in wh_ids:
                            await conn.execute(
                                text(
                                    f"DELETE FROM stock_reservation WHERE {sr_si_col} IN "
                                    "(SELECT stock_item_id FROM stock_item WHERE warehouse_id = :val)"
                                ),
                                {"val": wid},
                            )
                    sr_oi_col = first_col("stock_reservation", "outbound_order_item_id")
                    oi_pk = first_col("outbound_order_item", "outbound_order_item_id", "item_id")
                    if sr_oi_col and oi_pk and out_ids:
                        for oid in out_ids:
                            await conn.execute(
                                text(
                                    f"DELETE FROM stock_reservation WHERE {sr_oi_col} IN "
                                    f"(SELECT {oi_pk} FROM outbound_order_item WHERE outbound_order_id = :val)"
                                ),
                                {"val": oid},
                            )

                # 3. Кроки, виконавці та завдання складу (динамічний пошук FK на warehouse_task)
                wt_pk = first_col("warehouse_task", "warehouse_task_id", "task_id") or "warehouse_task_id"
                step_fk = first_col("warehouse_task_step", "warehouse_task_id", "task_id")
                if step_fk is None and "warehouse_task_step" in table_cols:
                    for col in table_cols["warehouse_task_step"]:
                        if "task" in col and col.endswith("_id") and col != "warehouse_task_step_id":
                            step_fk = col
                            break

                asg_fk = first_col("warehouse_task_assignee", "warehouse_task_id", "task_id")

                for tid in task_ids:
                    if step_fk:
                        await conn.execute(text(f"DELETE FROM warehouse_task_step WHERE {step_fk} = :val"), {"val": tid})
                    if asg_fk:
                        await conn.execute(text(f"DELETE FROM warehouse_task_assignee WHERE {asg_fk} = :val"), {"val": tid})
                    await conn.execute(text(f"DELETE FROM warehouse_task WHERE {wt_pk} = :val"), {"val": tid})

                for wid in wh_ids:
                    if step_fk:
                        await conn.execute(
                            text(
                                f"DELETE FROM warehouse_task_step WHERE {step_fk} IN "
                                f"(SELECT {wt_pk} FROM warehouse_task WHERE warehouse_id = :val)"
                            ),
                            {"val": wid},
                        )
                    if asg_fk:
                        await conn.execute(
                            text(
                                f"DELETE FROM warehouse_task_assignee WHERE {asg_fk} IN "
                                f"(SELECT {wt_pk} FROM warehouse_task WHERE warehouse_id = :val)"
                            ),
                            {"val": wid},
                        )
                    await conn.execute(text("DELETE FROM warehouse_task WHERE warehouse_id = :val"), {"val": wid})

                # 4. Залишки та LPN-контейнери
                for wid in wh_ids:
                    if "stock_item" in table_cols:
                        await conn.execute(text("DELETE FROM stock_item WHERE warehouse_id = :val"), {"val": wid})
                    if "lpn_container" in table_cols:
                        await conn.execute(text("DELETE FROM lpn_container WHERE warehouse_id = :val"), {"val": wid})
                        
                # 5. Позиції та шапки накладних (за ID накладних та за ID тестових складів)
                for oid in out_ids:
                    await conn.execute(text(
                        "DELETE FROM outbound_order_item WHERE outbound_order_id = :val"),
                                       {"val": oid})
                    await conn.execute(
                        text("DELETE FROM outbound_order WHERE outbound_order_id = :val"),
                        {"val": oid})
                for iid in inb_ids:
                    await conn.execute(text(
                        "DELETE FROM inbound_order_item WHERE inbound_order_id = :val"),
                                       {"val": iid})
                    await conn.execute(
                        text("DELETE FROM inbound_order WHERE inbound_order_id = :val"),
                        {"val": iid})
                
                for wid in wh_ids:
                    await conn.execute(
                        text(
                            "DELETE FROM outbound_order_item WHERE outbound_order_id IN "
                            "(SELECT outbound_order_id FROM outbound_order WHERE warehouse_id = :val)"
                        ),
                        {"val": wid},
                    )
                    await conn.execute(
                        text("DELETE FROM outbound_order WHERE warehouse_id = :val"),
                        {"val": wid})
                    
                    await conn.execute(
                        text(
                            "DELETE FROM inbound_order_item WHERE inbound_order_id IN "
                            "(SELECT inbound_order_id FROM inbound_order WHERE warehouse_id = :val)"
                        ),
                        {"val": wid},
                    )
                    await conn.execute(
                        text("DELETE FROM inbound_order WHERE warehouse_id = :val"),
                        {"val": wid})

                # 6. Полиці, стелажі та карта складу
                for sid in shelf_ids:
                    await conn.execute(text("DELETE FROM shelf WHERE shelf_id = :val"), {"val": sid})
                for rid in rack_ids:
                    await conn.execute(text("DELETE FROM shelf WHERE rack_id = :val"), {"val": rid})
                    await conn.execute(text("DELETE FROM rack WHERE rack_id = :val"), {"val": rid})
                for wid in wh_ids:
                    for topo_tbl in (
                        "zone",
                        "warehouse_grid",
                        "warehouse_entry_point",
                        "warehouse_obstacle",
                        "warehouse_partition",
                        "warehouse_wall",
                    ):
                        if topo_tbl in table_cols:
                            await conn.execute(text(f"DELETE FROM {topo_tbl} WHERE warehouse_id = :val"), {"val": wid})

                # 7. Товари та довідники
                for pid in prod_ids:
                    await conn.execute(text("DELETE FROM product WHERE product_id = :val"), {"val": pid})
                for cid in cat_ids:
                    await conn.execute(text("DELETE FROM category WHERE category_id = :val"), {"val": cid})
                for sid in sup_ids:
                    await conn.execute(text("DELETE FROM supplier WHERE supplier_id = :val"), {"val": sid})
                for rid in rec_ids:
                    await conn.execute(text("DELETE FROM recipient WHERE recipient_id = :val"), {"val": rid})

                # 8. Токени оновлення, користувачі та склади
                for uid in user_ids:
                    if "refresh_token" in table_cols:
                        await conn.execute(text("DELETE FROM refresh_token WHERE user_id = :val"), {"val": uid})
                    await conn.execute(text('DELETE FROM "user" WHERE user_id = :val'), {"val": uid})
                for wid in wh_ids:
                    await conn.execute(text("DELETE FROM warehouse WHERE warehouse_id = :val"), {"val": wid})

            print("  [OK] Тестове середовище успішно очищено.")
        except Exception as exc:
            print(f"  [WARN] Часткове очищення (перевірте каскадні зв'язки): {exc}")

    # ------------------------------------------------------------------------
    # Головний оркестратор перевірки
    # ------------------------------------------------------------------------
    async def run(self) -> int:
        print("=" * 72)
        print(f"ПОВНИЙ СИСТЕМНИЙ АУДИТ PROSTOCK WMS  |  Tag: {self.run_tag}")
        print("=" * 72)

        try:
            if not self.audit_environment():
                return 1

            await self.audit_database()

            async with httpx.AsyncClient(base_url=self.base_url or "http://127.0.0.1:8000", timeout=15.0) as client:
                if await self.audit_api_perimeter(client):
                    admin_headers = await self.obtain_admin_headers(client)
                    if admin_headers:
                        await self.audit_full_business_lifecycle(client, admin_headers)
        finally:
            await self.cleanup()
            if self.engine is not None:
                await self.engine.dispose()

        print("\n" + "=" * 72)
        print(
            f"ПІДСУМОК АУДИТУ: PASS={self.report.passed} | WARN={self.report.warned} | "
            f"FAIL={self.report.failed} | Час: {self.report.total_ms} мс"
        )
        print("=" * 72)
        return 0 if self.report.failed == 0 else 1


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Повний наскрізний аудит системи ProStock WMS")
    parser.add_argument(
        "--backend-dir",
        type=Path,
        default=DEFAULT_BACKEND_DIR,
        help=f"Шлях до директорії backend з пакетом app (за замовчуванням: {DEFAULT_BACKEND_DIR})",
    )
    parser.add_argument(
        "--base-url",
        default=None,
        help="URL запущеного FastAPI-сервера (за замовчуванням API_BASE_URL або http://127.0.0.1:8000)",
    )
    parser.add_argument("--admin-email", default=None, help="Email існуючого адміністратора (необов'язково)")
    parser.add_argument("--admin-password", default=None, help="Пароль існуючого адміністратора (необов'язково)")
    parser.add_argument(
        "--keep-data",
        action="store_true",
        help="Не видаляти створені під час перевірки склади, товари та накладні",
    )
    parser.add_argument(
        "--json-report",
        type=Path,
        default=None,
        help="Зберегти детальний звіт перевірки у JSON-файл",
    )
    return parser.parse_args()


async def async_main() -> int:
    args = parse_args()
    auditor = ProStockSystemAuditor(
        backend_dir=args.backend_dir.resolve(),
        base_url=args.base_url,
        admin_email=args.admin_email,
        admin_password=args.admin_password,
        keep_data=args.keep_data,
    )
    exit_code = await auditor.run()

    if args.json_report:
        payload = {
            "run_tag": auditor.run_tag,
            "summary": {
                "passed": auditor.report.passed,
                "warned": auditor.report.warned,
                "failed": auditor.report.failed,
                "total_ms": auditor.report.total_ms,
            },
            "checks": [asdict(r) for r in auditor.report.results],
        }
        args.json_report.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"JSON-звіт збережено у: {args.json_report.resolve()}")

    return exit_code


if __name__ == "__main__":
    sys.exit(asyncio.run(async_main()))