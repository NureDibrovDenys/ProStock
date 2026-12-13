#!/usr/bin/env python3
"""
Наповнення бази даних ProStock WMS реалістичними демонстраційними даними.
Повністю узгоджено зі специфікацією OpenAPI 3.1.0 (ProStock API v1.1.0)
та бізнес-логікою приймання, розміщення (Put-Away) і відвантаження.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import random
import sys
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

DEFAULT_BACKEND_DIR = Path(r"C:\ProStock\ProStock\backend")


# ============================================================================
# Реалістичні довідкові набори даних
# ============================================================================

CATEGORIES_DATA = [
    {"name": "Електроінструмент та обладнання", "description": "Професійний мережевий та акумуляторний інструмент"},
    {"name": "Кабельно-провідникова продукція", "description": "Силові, монтажні та слабкострумові кабелі"},
    {"name": "Освітлення та світлотехніка", "description": "Промислові та офісні LED-світильники, прожектори"},
    {"name": "Мережеве обладнання", "description": "Маршрутизатори, комутатори, точки доступу, патч-корди"},
    {"name": "Кріплення та метизи", "description": "Анкерна техніка, дюбелі, монтажні профілі"},
    {"name": "Засоби індивідуального захисту", "description": "Респіратори, захисні окуляри, діелектричні рукавички"},
]

SUPPLIERS_DATA = [
    {
        "company_name": 'ТОВ "Електротехніка Україна"',
        "tax_id": "38492014",
        "contact_person": "Коваленко Андрій Миколайович",
        "phone_number": "+380675421890",
        "email": "orders@electrotech-ua.com",
        "address": "м. Київ, вул. Промислова, 14-Б",
        "status": "active",
    },
    {
        "company_name": 'ТОВ "Схід-Кабель Пром"',
        "tax_id": "41205893",
        "contact_person": "Мельник Олена Вікторівна",
        "phone_number": "+380503219477",
        "email": "sales@skhidkabel.kh.ua",
        "address": "м. Харків, просп. Героїв Харкова, 199",
        "status": "active",
    },
    {
        "company_name": 'ПП "Балтік-Тулз Груп"',
        "tax_id": "35910472",
        "contact_person": "Савчук Тарас Богданович",
        "phone_number": "+380638841205",
        "email": "b2b@baltictools.lviv.ua",
        "address": "м. Львів, вул. Городоцька, 242",
        "status": "active",
    },
    {
        "company_name": 'ТОВ "Світлотехнології Плюс"',
        "tax_id": "40183921",
        "contact_person": "Бондаренко Дмитро Ігорович",
        "phone_number": "+380974105532",
        "email": "supply@svitloplus.dp.ua",
        "address": "м. Дніпро, Запорізьке шосе, 37",
        "status": "active",
    },
]

RECIPIENTS_DATA = [
    {
        "company_name": 'ТОВ "БудІнвест-Харків"',
        "tax_id": "39284710",
        "contact_person": "Ткаченко Сергій Володимирович",
        "phone_number": "+380509142830",
        "email": "zakupki@budinvest.kh.ua",
        "address": "м. Харків, вул. Клочківська, 93",
        "status": "active",
    },
    {
        "company_name": 'ТОВ "ТехноМаркет Мережа"',
        "tax_id": "42190384",
        "contact_person": "Лисенко Марина Олександрівна",
        "phone_number": "+380672398411",
        "email": "logistics@technomarket.ua",
        "address": "м. Київ, Кільцева дорога, 12",
        "status": "active",
    },
    {
        "company_name": 'ТОВ "ПромМонтаж Сервіс"',
        "tax_id": "37651209",
        "contact_person": "Гриценко Олег Анатолійович",
        "phone_number": "+380667451902",
        "email": "snab@prommontazh.pl.ua",
        "address": "м. Полтава, вул. Європейська, 146",
        "status": "active",
    },
    {
        "company_name": "ФОП Ковальчук Олександр Сергійович",
        "tax_id": "3184920154",
        "contact_person": "Ковальчук Олександр Сергійович",
        "phone_number": "+380935189044",
        "email": "o.kovalchuk.shop@gmail.com",
        "address": "м. Харків, просп. Науки, 48",
        "status": "active",
    },
]

PRODUCTS_CATALOG = [
    {
        "sku_code": "BSH-GBH-226",
        "name": "Перфоратор Bosch Professional GBH 2-26 DRE (800 Вт)",
        "category": "Електроінструмент та обладнання",
        "unit_of_measure": "pcs",
        "width": 0.38,
        "length": 0.44,
        "height": 0.12,
        "weight": 4.7,
        "min_stock_level": 8,
        "units_per_package": 1,
    },
    {
        "sku_code": "MKT-DGA-504",
        "name": "Кутова шліфувальна машина Makita DGA504Z (125 мм)",
        "category": "Електроінструмент та обладнання",
        "unit_of_measure": "pcs",
        "width": 0.36,
        "length": 0.16,
        "height": 0.14,
        "weight": 2.5,
        "min_stock_level": 10,
        "units_per_package": 1,
    },
    {
        "sku_code": "DWT-DCD-791",
        "name": "Дриль-шурупокрут акумуляторний DeWALT DCD791P2 (18В)",
        "category": "Електроінструмент та обладнання",
        "unit_of_measure": "pcs",
        "width": 0.35,
        "length": 0.42,
        "height": 0.15,
        "weight": 4.2,
        "min_stock_level": 6,
        "units_per_package": 1,
    },
    {
        "sku_code": "KAB-VVG-3X25",
        "name": "Кабель силовий ВВГнг-П 3х2.5 (бухта 100 м)",
        "category": "Кабельно-провідникова продукція",
        "unit_of_measure": "pcs",
        "width": 0.42,
        "length": 0.42,
        "height": 0.18,
        "weight": 14.5,
        "min_stock_level": 12,
        "units_per_package": 1,
    },
    {
        "sku_code": "KAB-UTP-5E",
        "name": "Кабель мережевий UTP Cat.5e 4х2х0.51 Cu (бухта 305 м)",
        "category": "Кабельно-провідникова продукція",
        "unit_of_measure": "box",
        "width": 0.36,
        "length": 0.36,
        "height": 0.22,
        "weight": 9.8,
        "min_stock_level": 15,
        "units_per_package": 1,
    },
    {
        "sku_code": "LED-PNL-600",
        "name": "Світильник світлодіодний офісний LED 595x595 40Вт 4000K",
        "category": "Освітлення та світлотехніка",
        "unit_of_measure": "pcs",
        "width": 0.60,
        "length": 0.60,
        "height": 0.05,
        "weight": 2.1,
        "min_stock_level": 20,
        "units_per_package": 4,
    },
    {
        "sku_code": "LED-FLD-100",
        "name": "Прожектор вуличний LED 100Вт IP65 6500K",
        "category": "Освітлення та світлотехніка",
        "unit_of_measure": "pcs",
        "width": 0.28,
        "length": 0.32,
        "height": 0.08,
        "weight": 2.8,
        "min_stock_level": 15,
        "units_per_package": 1,
    },
    {
        "sku_code": "MIK-RB4011",
        "name": "Маршрутизатор MikroTik RB4011iGS+RM (10x1G, SFP+)",
        "category": "Мережеве обладнання",
        "unit_of_measure": "pcs",
        "width": 0.25,
        "length": 0.48,
        "height": 0.09,
        "weight": 1.9,
        "min_stock_level": 5,
        "units_per_package": 1,
    },
    {
        "sku_code": "MET-ANC-M10",
        "name": "Анкер розпірний з гайкою М10х100 (упаковка 50 шт.)",
        "category": "Кріплення та метизи",
        "unit_of_measure": "box",
        "width": 0.22,
        "length": 0.30,
        "height": 0.14,
        "weight": 6.4,
        "min_stock_level": 25,
        "units_per_package": 50,
    },
    {
        "sku_code": "SIZ-3M-7502",
        "name": "Напівмаска захисна 3M 7502 (розмір M) з фільтрами",
        "category": "Засоби індивідуального захисту",
        "unit_of_measure": "pcs",
        "width": 0.18,
        "length": 0.20,
        "height": 0.15,
        "weight": 0.65,
        "min_stock_level": 18,
        "units_per_package": 1,
    },
]


# ============================================================================
# Статистика наповнення
# ============================================================================

@dataclass
class SeedSummary:
    started_at: float = field(default_factory=time.perf_counter)
    users_created: int = 0
    categories_created: int = 0
    suppliers_created: int = 0
    recipients_created: int = 0
    warehouses_created: int = 0
    racks_created: int = 0
    shelves_created: int = 0
    products_created: int = 0
    inbound_completed: int = 0
    inbound_pending: int = 0
    outbound_completed: int = 0
    outbound_drafts: int = 0
    warnings: list[str] = field(default_factory=list)

    def log(self, section: str, message: str) -> None:
        print(f"  [OK] [{section}] {message}")

    def warn(self, section: str, message: str) -> None:
        self.warnings.append(f"[{section}] {message}")
        print(f"  [WARN] [{section}] {message}")

    @property
    def elapsed_sec(self) -> float:
        return round(time.perf_counter() - self.started_at, 2)


# ============================================================================
# Допоміжні функції конфігурації та паролів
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
# Основний клас генерації реалістичних даних (Seeder)
# ============================================================================

class ProStockRealisticSeeder:
    def __init__(
        self,
        backend_dir: Path,
        base_url: str | None,
        admin_email: str | None,
        admin_password: str | None,
        staff_password: str,
    ) -> None:
        self.backend_dir = backend_dir
        self.base_url = base_url
        self.admin_email = admin_email
        self.admin_password = admin_password
        self.staff_password = staff_password
        self.summary = SeedSummary()

        self.settings: Any = None
        self.engine: AsyncEngine | None = None
        self.api_prefix: str = "/api/v1"

        self.batch_num = random.randint(100, 899)

        self.categories_map: dict[str, int] = {}
        self.suppliers_ids: list[int] = []
        self.recipients_ids: list[int] = []
        self.products_map: dict[str, int] = {}
        self.warehouses_ids: list[int] = []
        self.storekeeper_ids_by_wh: dict[int, list[int]] = {}
        self.created_accounts: list[tuple[str, str, str]] = []

    def init_environment(self) -> bool:
        if not self.backend_dir.is_dir():
            print(f"[ERROR] Директорію backend не знайдено: {self.backend_dir}")
            return False

        backend_str = str(self.backend_dir)
        if backend_str not in sys.path:
            sys.path.insert(0, backend_str)
        os.chdir(self.backend_dir)

        from app.core.config import settings  # type: ignore

        self.settings = settings
        if not self.base_url:
            self.base_url = get_setting_str(self.settings, "API_BASE_URL") or "http://127.0.0.1:8000"
        return True

    async def init_db_and_admin(self, client: httpx.AsyncClient) -> dict[str, str] | None:
        from app.core.db import engine  # type: ignore

        self.engine = engine
        email = self.admin_email or get_setting_str(self.settings, "FIRST_SUPERUSER", "ADMIN_EMAIL")
        password = self.admin_password or get_setting_str(self.settings, "FIRST_SUPERUSER_PASSWORD", "ADMIN_PASSWORD")

        if not email or not password:
            email = "admin@prostock.ua"
            password = self.staff_password
            hashed = hash_password_fallback(password)

            async with self.engine.begin() as conn:
                existing_id = (
                    await conn.execute(text('SELECT user_id FROM "user" WHERE user_email = :email'), {"email": email})
                ).scalar_one_or_none()

                if existing_id is None:
                    role_id = (
                        await conn.execute(
                            text("SELECT role_id FROM role WHERE LOWER(role_name) IN ('administrator', 'admin', 'root') ORDER BY role_id LIMIT 1")
                        )
                    ).scalar_one_or_none()
                    if role_id is None:
                        role_id = (
                            await conn.execute(text("INSERT INTO role (role_name) VALUES ('administrator') RETURNING role_id"))
                        ).scalar_one()

                    await conn.execute(
                        text(
                            'INSERT INTO "user" (user_email, password_hash, first_name, last_name, role_id, user_status) '
                            "VALUES (:email, :password_hash, :first_name, :last_name, :role_id, 'active')"
                        ),
                        {
                            "email": email,
                            "password_hash": hashed,
                            "first_name": "Олександр",
                            "last_name": "Кравченко",
                            "role_id": role_id,
                        },
                    )
                    self.summary.users_created += 1
                    self.created_accounts.append(("Адміністратор системи", email, password))
                    self.summary.log("Auth", f"Створено обліковий запис адміністратора: {email}")

        resp = await client.post(f"{self.api_prefix}/auth/login", json={"email": email, "password": password})
        if resp.status_code != 200:
            print(f"[ERROR] Не вдалося увійти під адміністратором {email} (HTTP {resp.status_code}): {resp.text}")
            return None

        token = resp.json().get("access_token")
        self.summary.log("Auth", f"Успішна авторизація: {email}")
        return {"Authorization": f"Bearer {token}"}

    # ------------------------------------------------------------------------
    # 1. Довідники: категорії, постачальники, отримувачі
    # ------------------------------------------------------------------------
    async def seed_references(self, client: httpx.AsyncClient, headers: dict[str, str]) -> None:
        print("\n=== [1/5] Наповнення довідників (категорії, постачальники, клієнти) ===")

        existing_cats_resp = await client.get(f"{self.api_prefix}/categories", headers=headers)
        if existing_cats_resp.status_code == 200:
            raw_cats = existing_cats_resp.json()
            cat_list = raw_cats if isinstance(raw_cats, list) else raw_cats.get("items", [])
            for c in cat_list:
                self.categories_map[c["name"]] = c["category_id"]

        for cat in CATEGORIES_DATA:
            if cat["name"] in self.categories_map:
                continue
            r = await client.post(f"{self.api_prefix}/categories", json=cat, headers=headers)
            if r.status_code == 201:
                self.categories_map[cat["name"]] = r.json()["category_id"]
                self.summary.categories_created += 1
            else:
                self.summary.warn("Categories", f"Не вдалося створити '{cat['name']}': HTTP {r.status_code}")

        self.summary.log("Categories", f"Доступно категорій: {len(self.categories_map)} (нових: {self.summary.categories_created})")

        for sup in SUPPLIERS_DATA:
            r = await client.post(f"{self.api_prefix}/suppliers", json=sup, headers=headers)
            if r.status_code == 201:
                self.suppliers_ids.append(r.json()["supplier_id"])
                self.summary.suppliers_created += 1

        if not self.suppliers_ids:
            r_list = await client.get(f"{self.api_prefix}/suppliers", headers=headers)
            if r_list.status_code == 200:
                items = r_list.json() if isinstance(r_list.json(), list) else r_list.json().get("items", [])
                self.suppliers_ids = [item["supplier_id"] for item in items]

        self.summary.log("Suppliers", f"Постачальників у роботі: {len(self.suppliers_ids)} (нових: {self.summary.suppliers_created})")

        for rec in RECIPIENTS_DATA:
            r = await client.post(f"{self.api_prefix}/recipients", json=rec, headers=headers)
            if r.status_code == 201:
                self.recipients_ids.append(r.json()["recipient_id"])
                self.summary.recipients_created += 1

        if not self.recipients_ids:
            r_list = await client.get(f"{self.api_prefix}/recipients", headers=headers)
            if r_list.status_code == 200:
                items = r_list.json() if isinstance(r_list.json(), list) else r_list.json().get("items", [])
                self.recipients_ids = [item["recipient_id"] for item in items]

        self.summary.log("Recipients", f"Отримувачів у роботі: {len(self.recipients_ids)} (нових: {self.summary.recipients_created})")

    # ------------------------------------------------------------------------
    # 2. Склади, персонал та топологія
    # ------------------------------------------------------------------------
    async def seed_warehouses_and_staff(self, client: httpx.AsyncClient, headers: dict[str, str]) -> None:
        print("\n=== [2/5] Створення складів, топології та персоналу ===")
        
        existing_wh_map: dict[str, int] = {}
        wh_list_resp = await client.get(f"{self.api_prefix}/warehouses", headers=headers)
        if wh_list_resp.status_code == 200:
            raw_wh = wh_list_resp.json()
            if isinstance(raw_wh, list):
                wh_items = raw_wh
            elif isinstance(raw_wh, dict):
                wh_items = (
                    raw_wh.get("items")
                    or raw_wh.get("warehouses")
                    or raw_wh.get("data")
                    or raw_wh.get("results")
                    or []
                )
            else:
                wh_items = []
            
            for w in wh_items:
                if isinstance(w, dict):
                    w_name = w.get("name") or w.get("warehouse_name")
                    w_id = w.get("warehouse_id") or w.get("id")
                    if w_name and w_id is not None:
                        existing_wh_map[w_name] = int(w_id)

        warehouses_spec = [
            {
                "name": 'Логістичний хаб "Харків-Північ"',
                "address": "м. Харків, вул. Логістична, 14",
                "total_area": 2400.0,
                "manager": ("Наталія", "Шевченко", "n.shevchenko@prostock.ua"),
                "storekeepers": [
                    ("Максим", "Бондар", "m.bondar@prostock.ua"),
                    ("Ігор", "Ткачук", "i.tkachuk@prostock.ua"),
                ],
                "racks": [
                    {"code": "A-01", "x": 4, "y": 4, "shelves": ["A-01-01", "A-01-02", "A-01-03"]},
                    {"code": "A-02", "x": 8, "y": 4, "shelves": ["A-02-01", "A-02-02", "A-02-03"]},
                    {"code": "B-01", "x": 14, "y": 4, "shelves": ["B-01-01", "B-01-02"], "maint_shelf": "B-01-03"},
                ],
            },
            {
                "name": 'Регіональний склад "Київ-Захід"',
                "address": "м. Київ, вул. Промислова, 28",
                "total_area": 1800.0,
                "manager": ("Віталій", "Мороз", "v.moroz@prostock.ua"),
                "storekeepers": [
                    ("Артем", "Козак", "a.kozak@prostock.ua"),
                ],
                "racks": [
                    {"code": "K-01", "x": 4, "y": 4, "shelves": ["K-01-01", "K-01-02", "K-01-03"]},
                    {"code": "K-02", "x": 9, "y": 4, "shelves": ["K-02-01", "K-02-02"]},
                ],
            },
        ]

        available_roles: set[str] = set()
        if self.engine is not None:
            async with self.engine.connect() as conn:
                rows = (await conn.execute(text("SELECT LOWER(role_name) FROM role"))).scalars().all()
                available_roles = set(rows)

        worker_role = "storekeeper" if "storekeeper" in available_roles else (
            "warehouse_worker" if "warehouse_worker" in available_roles else "warehouse_manager"
        )

        for wh_spec in warehouses_spec:
            if wh_spec["name"] in existing_wh_map:
                wh_id = existing_wh_map[wh_spec["name"]]
                self.summary.log("Warehouses", f"Використано існуючий склад '{wh_spec['name']}' (ID={wh_id})")
            else:
                wh_resp = await client.post(
                    f"{self.api_prefix}/warehouses",
                    json={
                        "name": wh_spec["name"],
                        "address": wh_spec["address"],
                        "total_area": wh_spec["total_area"],
                    },
                    headers=headers,
                )
                if wh_resp.status_code != 201:
                    self.summary.warn("Warehouses", f"Не вдалося створити '{wh_spec['name']}': {wh_resp.text[:120]}")
                    continue

                wh_id = wh_resp.json()["warehouse_id"]
                self.summary.warehouses_created += 1
                self.summary.log("Warehouses", f"Створено склад '{wh_spec['name']}' (ID={wh_id})")

            self.warehouses_ids.append(wh_id)
            self.storekeeper_ids_by_wh[wh_id] = []

            # Менеджер складу
            m_first, m_last, m_email = wh_spec["manager"]
            mgr_resp = await client.post(
                f"{self.api_prefix}/users",
                json={
                    "first_name": m_first,
                    "last_name": m_last,
                    "user_email": m_email,
                    "password": self.staff_password,
                    "role": "warehouse_manager",
                    "status": "active",
                    "warehouse_id": wh_id,
                },
                headers=headers,
            )
            if mgr_resp.status_code == 201:
                self.summary.users_created += 1
                self.created_accounts.append((f"Менеджер ({wh_spec['name']})", m_email, self.staff_password))

            # Комірники складу
            for s_first, s_last, s_email in wh_spec["storekeepers"]:
                sk_resp = await client.post(
                    f"{self.api_prefix}/users",
                    json={
                        "first_name": s_first,
                        "last_name": s_last,
                        "user_email": s_email,
                        "password": self.staff_password,
                        "role": worker_role,
                        "status": "active",
                        "warehouse_id": wh_id,
                    },
                    headers=headers,
                )
                if sk_resp.status_code == 201:
                    uid = sk_resp.json()["user_id"]
                    self.storekeeper_ids_by_wh[wh_id].append(uid)
                    self.summary.users_created += 1
                    self.created_accounts.append((f"Комірник ({wh_spec['name']})", s_email, self.staff_password))

            # Топологія складу (карта)
            racks_payload = [
                {
                    "rack_code": r["code"],
                    "coord_x": r["x"],
                    "coord_y": r["y"],
                    "width": 1.2,
                    "length": 4.5,
                    "rotation_angle": 0,
                    "shelves_count": 0,
                    "height": 2.4,
                    "shelf_max_weight": 800.0,
                }
                for r in wh_spec["racks"]
            ]

            map_payload = {
                "grid": {"cell_size": 1.0, "grid_width": 36, "grid_height": 24},
                "walls": [
                    {"vertex_order": 1, "coord_x": 0, "coord_y": 0},
                    {"vertex_order": 2, "coord_x": 36, "coord_y": 0},
                    {"vertex_order": 3, "coord_x": 36, "coord_y": 24},
                    {"vertex_order": 4, "coord_x": 0, "coord_y": 24},
                ],
                "partitions": [],
                "obstacles": [],
                "entry_points": [
                    {"point_name": "Ворота приймання №1", "point_type": "general_entry", "coord_x": 0, "coord_y": 6},
                    {"point_name": "Рампа відвантаження №2", "point_type": "general_entry", "coord_x": 36, "coord_y": 18},
                ],
                "zones": [
                    {
                        "zone_name": "Зона основного зберігання А",
                        "zone_type": "storage_area",
                        "coord_x": 2,
                        "coord_y": 2,
                        "width": 20,
                        "length": 18,
                        "rotation_angle": 0,
                        "max_capacity_m3": 750,
                    },
                    {
                        "zone_name": "Зона комплектації замовлень",
                        "zone_type": "storage_area",
                        "coord_x": 24,
                        "coord_y": 12,
                        "width": 10,
                        "length": 10,
                        "rotation_angle": 0,
                        "max_capacity_m3": 200,
                    },
                ],
                "racks": racks_payload,
            }

            map_resp = await client.put(f"{self.api_prefix}/warehouses/{wh_id}/map", json=map_payload, headers=headers)
            if map_resp.status_code != 200:
                self.summary.warn("Topology", f"Помилка збереження карти складу ID={wh_id}: {map_resp.text[:160]}")
                continue

            # Створення полиць для кожного стелажа
            for r_spec in wh_spec["racks"]:
                self.summary.racks_created += 1
                shelves_url = f"{self.api_prefix}/warehouses/{wh_id}/racks/{r_spec['code']}/shelves"

                for s_code in r_spec["shelves"]:
                    s_resp = await client.post(
                        shelves_url,
                        json={
                            "code": s_code,
                            "width": 1.2,
                            "length": 1.5,
                            "height": 0.8,
                            "max_weight": 800.0,
                            "status": "active",
                        },
                        headers=headers,
                    )
                    if s_resp.status_code == 201:
                        self.summary.shelves_created += 1

                if "maint_shelf" in r_spec:
                    m_resp = await client.post(
                        shelves_url,
                        json={
                            "code": r_spec["maint_shelf"],
                            "width": 1.2,
                            "length": 1.5,
                            "height": 0.8,
                            "max_weight": 800.0,
                            "status": "inactive",
                            "inactive_reason": "Планова ревізія та заміна настилу",
                        },
                        headers=headers,
                    )
                    if m_resp.status_code == 201:
                        self.summary.shelves_created += 1

        self.summary.log(
            "Topology",
            f"Створено стелажів: {self.summary.racks_created}, полиць: {self.summary.shelves_created}",
        )

    # ------------------------------------------------------------------------
    # 3. Номенклатура товарів
    # ------------------------------------------------------------------------
    async def seed_products(self, client: httpx.AsyncClient, headers: dict[str, str]) -> None:
        print("\n=== [3/5] Наповнення каталогу товарів ===")

        for item in PRODUCTS_CATALOG:
            cat_id = self.categories_map.get(item["category"])
            if not cat_id:
                cat_id = next(iter(self.categories_map.values()))

            payload = {
                "sku_code": item["sku_code"],
                "name": item["name"],
                "category_id": cat_id,
                "unit_of_measure": item["unit_of_measure"],
                "width": item["width"],
                "length": item["length"],
                "height": item["height"],
                "weight": item["weight"],
                "min_stock_level": item["min_stock_level"],
                "units_per_package": item["units_per_package"],
            }
            resp = await client.post(f"{self.api_prefix}/products", json=payload, headers=headers)
            if resp.status_code == 201:
                self.products_map[item["sku_code"]] = resp.json()["product_id"]
                self.summary.products_created += 1
            elif resp.status_code == 409:
                search_r = await client.get(
                    f"{self.api_prefix}/products",
                    params={"search": item["sku_code"]},
                    headers=headers,
                )
                if search_r.status_code == 200:
                    p_list = search_r.json() if isinstance(search_r.json(), list) else search_r.json().get("items", [])
                    for p in p_list:
                        if p.get("sku_code") == item["sku_code"]:
                            self.products_map[item["sku_code"]] = p["product_id"]
                            break
            else:
                self.summary.warn("Products", f"Не вдалося створити '{item['sku_code']}': HTTP {resp.status_code} — {resp.text[:140]}")

        self.summary.log("Products", f"Товарів у каталозі: {len(self.products_map)} (нових: {self.summary.products_created})")

    # ------------------------------------------------------------------------
    # 4. Прихідні накладні та виконання Put-Away (формування залишків)
    # ------------------------------------------------------------------------
    async def _create_and_process_inbound(
        self,
        client: httpx.AsyncClient,
        headers: dict[str, str],
        warehouse_id: int,
        supplier_id: int,
        invoice_number: str,
        days_offset: int,
        items: list[dict[str, Any]],
        complete_putaway: bool = True,
        notes: str = "",
    ) -> None:
        valid_items = [i for i in items if i is not None]
        if not valid_items:
            self.summary.warn("Inbound", f"Пропущено {invoice_number}: немає валідних позицій")
            return

        delivery_dt = (datetime.now(timezone.utc) + timedelta(days=days_offset)).isoformat()
        inb_resp = await client.post(
            f"{self.api_prefix}/inbound-orders",
            json={
                "supplier_id": supplier_id,
                "warehouse_id": warehouse_id,
                "invoice_number": invoice_number,
                "expected_delivery_date": delivery_dt,
                "order_status": "draft",
                "items": valid_items,
            },
            headers=headers,
        )
        if inb_resp.status_code != 201:
            self.summary.warn("Inbound", f"Помилка створення {invoice_number}: {inb_resp.text[:140]}")
            return

        inbound_id = inb_resp.json()["inbound_order_id"]

        post_resp = await client.post(f"{self.api_prefix}/inbound-orders/{inbound_id}/post", headers=headers)
        if post_resp.status_code != 200:
            self.summary.warn("Inbound", f"Не вдалося провести {invoice_number}: {post_resp.text[:140]}")
            return

        assignees = self.storekeeper_ids_by_wh.get(warehouse_id) or None
        task_resp = await client.post(
            f"{self.api_prefix}/inbound-orders/{inbound_id}/tasks",
            json={
                "assignee_user_ids": assignees[:1] if assignees else None,
                "priority": 2,
                "notes": notes or f"Розміщення поставки за накладною {invoice_number}",
            },
            headers=headers,
        )
        if task_resp.status_code != 201:
            self.summary.warn("Tasks", f"Завдання для {invoice_number} не створено: {task_resp.text[:140]}")
            return

        if not complete_putaway:
            self.summary.inbound_pending += 1
            self.summary.log("Inbound", f"Створено та проведено {invoice_number} (очікує розміщення комірником)")
            return

        task_data = task_resp.json()
        task_id = task_data["task_id"]
        steps = task_data.get("steps") or []

        await client.post(f"{self.api_prefix}/tasks/{task_id}/start", headers=headers)
        for step in steps:
            s_id = step["step_id"]
            await client.post(
                f"{self.api_prefix}/tasks/{task_id}/steps/{s_id}/lpn",
                json={"qr": step["lpn_qr"]},
                headers=headers,
            )
            await client.post(
                f"{self.api_prefix}/tasks/{task_id}/steps/{s_id}/scan",
                json={"qr": step["target_shelf_qr"]},
                headers=headers,
            )
            await client.post(
                f"{self.api_prefix}/tasks/{task_id}/steps/{s_id}/complete",
                json={},
                headers=headers,
            )

        self.summary.inbound_completed += 1
        self.summary.log("Inbound", f"Накладна {invoice_number} прийнята та розміщена на полицях ({len(steps)} LPN)")

    async def seed_inbound_and_outbound(self, client: httpx.AsyncClient, headers: dict[str, str]) -> None:
        print("\n=== [4/5] Генерація прихідних накладних та розміщення на полицях ===")

        if not self.warehouses_ids or not self.products_map or not self.suppliers_ids:
            self.summary.warn("Workflow", "Недостатньо базових сутностей для створення накладних")
            return

        wh_kharkiv = self.warehouses_ids[0]
        wh_kyiv = self.warehouses_ids[1] if len(self.warehouses_ids) > 1 else wh_kharkiv

        def item(sku: str, qty: int, pkg: str = "box") -> dict[str, Any] | None:
            pid = self.products_map.get(sku)
            if pid is None:
                self.summary.warn("Workflow", f"Товар {sku} відсутній у каталозі — позицію пропущено")
                return None
            return {"product_id": pid, "quantity": qty, "package_type": pkg}

        # Прихід №1 (Харків-Північ): інструмент та мережеве обладнання — виконано
        await self._create_and_process_inbound(
            client,
            headers,
            warehouse_id=wh_kharkiv,
            supplier_id=self.suppliers_ids[0],
            invoice_number=f"ПН-2026-00{self.batch_num}",
            days_offset=-4,
            items=[
                item("BSH-GBH-226", 18, "box"),
                item("MKT-DGA-504", 24, "box"),
                item("DWT-DCD-791", 14, "box"),
                item("MIK-RB4011", 12, "box"),
            ],
            complete_putaway=True,
            notes="Основна поставка електроінструменту та маршрутизаторів",
        )

        # Прихід №2 (Харків-Північ): кабель, світлотехніка, кріплення, ЗІЗ — виконано
        await self._create_and_process_inbound(
            client,
            headers,
            warehouse_id=wh_kharkiv,
            supplier_id=self.suppliers_ids[1 % len(self.suppliers_ids)],
            invoice_number=f"ПН-2026-00{self.batch_num + 1}",
            days_offset=-2,
            items=[
                item("KAB-VVG-3X25", 20, "pallet"),
                item("KAB-UTP-5E", 30, "box"),
                item("LED-PNL-600", 40, "box"),
                item("LED-FLD-100", 25, "box"),
                item("MET-ANC-M10", 45, "box"),
                item("SIZ-3M-7502", 35, "box"),
            ],
            complete_putaway=True,
            notes="Поповнення будівельно-монтажного асортименту",
        )

        # Прихід №3 (Київ-Захід): регіональний запас — виконано
        if wh_kyiv != wh_kharkiv:
            await self._create_and_process_inbound(
                client,
                headers,
                warehouse_id=wh_kyiv,
                supplier_id=self.suppliers_ids[2 % len(self.suppliers_ids)],
                invoice_number=f"ПН-2026-00{self.batch_num + 2}",
                days_offset=-1,
                items=[
                    item("BSH-GBH-226", 12, "box"),
                    item("KAB-UTP-5E", 20, "box"),
                    item("LED-PNL-600", 32, "box"),
                    item("MIK-RB4011", 8, "box"),
                ],
                complete_putaway=True,
                notes="Поставка для Київського регіонального складу",
            )

        # Прихід №4 (Харків-Північ): свіжа поставка, ще не розкладена по полицях (активне завдання в роботі)
        await self._create_and_process_inbound(
            client,
            headers,
            warehouse_id=wh_kharkiv,
            supplier_id=self.suppliers_ids[3 % len(self.suppliers_ids)],
            invoice_number=f"ПН-2026-00{self.batch_num + 3}",
            days_offset=0,
            items=[
                item("LED-FLD-100", 15, "box"),
                item("SIZ-3M-7502", 20, "box"),
            ],
            complete_putaway=False,
            notes="Термінове приймання — очікує розміщення у зоні А",
        )

        print("\n=== [5/5] Формування видаткових накладних (відвантаження клієнтам) ===")
        if not self.recipients_ids:
            return

        outbound_scenarios = [
            {
                "warehouse_id": wh_kharkiv,
                "recipient_id": self.recipients_ids[0],
                "invoice_number": f"ВН-2026-00{self.batch_num}",
                "days_offset": -1,
                "post": True,
                "items": [
                    item("BSH-GBH-226", 5, "box"),
                    item("KAB-VVG-3X25", 6, "pallet"),
                    item("MET-ANC-M10", 12, "box"),
                ],
            },
            {
                "warehouse_id": wh_kharkiv,
                "recipient_id": self.recipients_ids[1 % len(self.recipients_ids)],
                "invoice_number": f"ВН-2026-00{self.batch_num + 1}",
                "days_offset": 0,
                "post": True,
                "items": [
                    item("LED-PNL-600", 16, "box"),
                    item("KAB-UTP-5E", 10, "box"),
                    item("MIK-RB4011", 4, "box"),
                ],
            },
            {
                "warehouse_id": wh_kharkiv,
                "recipient_id": self.recipients_ids[2 % len(self.recipients_ids)],
                "invoice_number": f"ВН-2026-00{self.batch_num + 2}",
                "days_offset": 1,
                "post": False,
                "items": [
                    item("MKT-DGA-504", 6, "box"),
                    item("SIZ-3M-7502", 10, "box"),
                ],
            },
        ]

        for out_sc in outbound_scenarios:
            valid_out_items = [i for i in out_sc["items"] if i is not None]
            if not valid_out_items:
                continue

            ship_dt = (datetime.now(timezone.utc) + timedelta(days=out_sc["days_offset"])).isoformat()
            out_resp = await client.post(
                f"{self.api_prefix}/outbound-orders",
                json={
                    "recipient_id": out_sc["recipient_id"],
                    "warehouse_id": out_sc["warehouse_id"],
                    "planned_shipment_date": ship_dt,
                    "invoice_number": out_sc["invoice_number"],
                    "items": valid_out_items,
                },
                headers=headers,
            )
            if out_resp.status_code != 201:
                self.summary.warn("Outbound", f"Помилка створення {out_sc['invoice_number']}: {out_resp.text[:140]}")
                continue

            out_id = out_resp.json()["outbound_order_id"]
            if out_sc["post"]:
                p_resp = await client.post(f"{self.api_prefix}/outbound-orders/{out_id}/post", headers=headers)
                if p_resp.status_code == 200:
                    self.summary.outbound_completed += 1
                    self.summary.log("Outbound", f"Видаткова накладна {out_sc['invoice_number']} проведена (залишки списано)")
                else:
                    self.summary.warn("Outbound", f"Не вдалося провести {out_sc['invoice_number']}: HTTP {p_resp.status_code}")
            else:
                self.summary.outbound_drafts += 1
                self.summary.log("Outbound", f"Створено чернетку відвантаження {out_sc['invoice_number']}")

    # ------------------------------------------------------------------------
    # Головний запуск
    # ------------------------------------------------------------------------
    async def run(self) -> int:
        print("=" * 72)
        print("НАПОВНЕННЯ PROSTOCK WMS РЕАЛІСТИЧНИМИ ДАНИМИ")
        print("=" * 72)

        if not self.init_environment():
            return 1

        try:
            async with httpx.AsyncClient(base_url=self.base_url or "http://127.0.0.1:8000", timeout=20.0) as client:
                health = await client.get("/api/v1/health")
                if health.status_code != 200:
                    print(f"[ERROR] Сервер повернув HTTP {health.status_code} на /api/v1/health")
                    return 1

                headers = await self.init_db_and_admin(client)
                if not headers:
                    return 1

                await self.seed_references(client, headers)
                await self.seed_warehouses_and_staff(client, headers)
                await self.seed_products(client, headers)
                await self.seed_inbound_and_outbound(client, headers)
        finally:
            if self.engine is not None:
                await self.engine.dispose()

        print("\n" + "=" * 72)
        print(f"ГОТОВО! Час виконання: {self.summary.elapsed_sec} с")
        print(
            f"Створено: складів={self.summary.warehouses_created}, стелажів={self.summary.racks_created}, "
            f"полиць={self.summary.shelves_created}, товарів={self.summary.products_created}"
        )
        print(
            f"Накладні: прихід (розміщено)={self.summary.inbound_completed}, прихід (в роботі)={self.summary.inbound_pending}, "
            f"видаток (проведено)={self.summary.outbound_completed}, видаток (чернетки)={self.summary.outbound_drafts}"
        )
        if self.created_accounts:
            print("\nСтворені облікові записи для входу:")
            for role_label, acc_email, acc_pass in self.created_accounts:
                print(f"  - {role_label}: {acc_email}  |  Пароль: {acc_pass}")
        if self.summary.warnings:
            print(f"\nПопереджень під час наповнення: {len(self.summary.warnings)}")
        print("=" * 72)
        return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Генерація реалістичних бізнес-даних для ProStock WMS")
    parser.add_argument(
        "--backend-dir",
        type=Path,
        default=DEFAULT_BACKEND_DIR,
        help=f"Шлях до директорії backend (за замовчуванням: {DEFAULT_BACKEND_DIR})",
    )
    parser.add_argument(
        "--base-url",
        default=None,
        help="URL запущеного FastAPI-сервера (за замовчуванням API_BASE_URL або http://127.0.0.1:8000)",
    )
    parser.add_argument("--admin-email", default=None, help="Email існуючого адміністратора (необов'язково)")
    parser.add_argument("--admin-password", default=None, help="Пароль існуючого адміністратора (необов'язково)")
    parser.add_argument(
        "--staff-password",
        default="ProStock2026!",
        help="Пароль для нових облікових записів персоналу (за замовчуванням: ProStock2026!)",
    )
    return parser.parse_args()


async def async_main() -> int:
    args = parse_args()
    seeder = ProStockRealisticSeeder(
        backend_dir=args.backend_dir.resolve(),
        base_url=args.base_url,
        admin_email=args.admin_email,
        admin_password=args.admin_password,
        staff_password=args.staff_password,
    )
    return await seeder.run()


if __name__ == "__main__":
    sys.exit(asyncio.run(async_main()))