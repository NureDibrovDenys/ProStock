# API ProStock, яке очікує веб-панель

Базовий префікс: `/api/v1`. Формат — JSON. Авторизація — заголовок
`Authorization: Bearer <access_token>`.

Помилки — стандартні для FastAPI: `{"detail": "текст"}` або список помилок
валідації. Текст із `detail` показується користувачу як є.

---

## Авторизація

Схема сесії:

- **access-токен** (JWT, 15 хв) повертається в тілі відповіді. Фронтенд тримає його
  лише в памʼяті — не в `localStorage`;
- **refresh-токен** (JWT, 7 днів) передається в **httpOnly cookie**
  `prostock_refresh` з `Path=/api/v1/auth`, `SameSite=Lax`. JS до нього доступу не має;
- кожен refresh **ротується**: старий токен відкликається, видається новий;
- у БД зберігається лише SHA-256 хеш refresh-токена.

| Метод | Шлях | Опис |
|---|---|---|
| POST | `/auth/login` | Вхід, видає access + refresh |
| POST | `/auth/refresh` | Новий access за refresh-cookie |
| POST | `/auth/logout` | Відкликає refresh, чистить cookie |
| GET | `/auth/me` | Профіль, роль і права поточного користувача |

### POST /auth/login

```json
// запит
{ "email": "admin@prostock.com", "password": "Admin12345" }
// відповідь 200 + Set-Cookie: prostock_refresh=…; HttpOnly; Path=/api/v1/auth
{
  "access_token": "<JWT>",
  "token_type": "bearer",
  "expires_in": 900,
  "user": {
    "user_id": 1,
    "user_email": "admin@prostock.com",
    "first_name": "Адмін",
    "last_name": "Системи",
    "role": "administrator",
    "status": "active",
    "permissions": {
      "products_read": true, "products_write": true, "products_delete": true,
      "products_import": true, "products_export": true,
      "users_manage": true, "warehouse_map_write": true
    }
  }
}
```

Помилки: `401` — невірний email або пароль (однакова відповідь для обох випадків),
`403` — обліковий запис заблоковано, `422` — некоректний формат полів,
`429` — забагато спроб входу (заголовок `Retry-After`).

### GET /auth/me

Повертає той самий об'єкт `user` + `created_at`. Використовується для перевірки,
що сесія ще дійсна.

---

## Права доступу (RBAC)

| Дія | root | administrator | warehouse_manager | storekeeper | guest |
|---|---|---|---|---|---|
| Читання товарів / експорт | + | + | + | + | + |
| Створення / редагування товарів | + | + | + | – | – |
| Видалення товарів | + | + | – | – | – |
| Імпорт товарів | + | + | + | – | – |
| Керування користувачами | + | + | – | – | – |
| Редагування мапи складу | + | + | – | – | – |

Перевірка виконується на бекенді (не лише в UI). Статус користувача перевіряється
на кожному запиті: заблокований втрачає доступ негайно, навіть із дійсним access-токеном.

---

## Користувачі

| Метод | Шлях | Права |
|---|---|---|
| GET | `/users?search=&role=&status=&page=&page_size=` | root, administrator |
| POST | `/users` | root, administrator |
| GET | `/users/{id}` | root, administrator |
| PATCH | `/users/{id}` | root, administrator |
| DELETE | `/users/{id}` | root, administrator |

```json
// POST /users
{
  "first_name": "Іван",
  "last_name": "Петренко",
  "user_email": "i.petrenko@prostock.ua",
  "password": "Temp12345",
  "role": "storekeeper",
  "warehouse_id": 1
}
```

Роль: `root | administrator | warehouse_manager | storekeeper | guest`.
Пароль: 8–128 символів, велика й мала літери, цифра (перевіряється і на фронті, і на сервері).
Відповідь — елемент списку:

```json
{
  "user_id": 5, "user_email": "i.petrenko@prostock.ua",
  "first_name": "Іван", "last_name": "Петренко",
  "role": "storekeeper", "status": "active",
  "position": null, "on_shift": false,
  "created_at": "2026-10-26T13:40:00Z"
}
```

Список — `{ "items": [...], "total": 12, "page": 1, "page_size": 20, "pages": 1 }`.

Помилки: `409` — email зайнятий / спроба видалити себе / останній адміністратор.

---

## Товари

| Метод | Шлях | Права |
|---|---|---|
| GET | `/products` | будь-який автентифікований |
| POST | `/products` | root, administrator, warehouse_manager |
| GET | `/products/{id}` | будь-який автентифікований |
| PATCH | `/products/{id}` | root, administrator, warehouse_manager |
| DELETE | `/products/{id}` | root, administrator |
| POST | `/products/import` | root, administrator, warehouse_manager |
| GET | `/products/import/template?format=csv\|xlsx` | будь-який автентифікований |
| GET | `/products/export?format=csv\|xlsx` | будь-який автентифікований |

### GET /products

Параметри: `search` (SKU або назва), `category_id`, `unit_of_measure`,
`sort_by` (`product_id|sku_code|name|weight|min_stock_level`), `sort_order` (`asc|desc`),
`page`, `page_size` (1–200).

```json
{
  "items": [{
    "product_id": 1, "sku_code": "CHEM-001", "name": "Мило рідке, 1 л",
    "category_id": 1, "category_name": "Побутова хімія",
    "unit_of_measure": "pcs",
    "width": "0.10", "length": "0.10", "height": "0.25",
    "weight": "1.100", "min_stock_level": "10.00"
  }],
  "total": 42, "page": 1, "page_size": 20, "pages": 3
}
```

`unit_of_measure`: `pcs | kg | pound | box | pallet | other`.
Габарити — метри, вага — кілограми.

Помилки: `409` — SKU вже існує, `422` — некоректні поля або категорія.

### POST /products/import

`multipart/form-data`, поле `file` — `.csv` або `.xlsx`, до 5 МБ, до 5000 рядків.

Колонки (регістр не важливий, підтримуються українські назви):
`sku_code, name, category, unit_of_measure, width, length, height, weight, min_stock_level`.

- категорія вказується назвою; невідома створюється автоматично;
- існуючий `sku_code` оновлюється, новий — створюється;
- коректні рядки зберігаються навіть якщо інші містять помилки.

```json
{
  "filename": "products.csv",
  "total": 5, "created": 2, "updated": 1, "failed": 2,
  "categories_created": 1,
  "errors": [
    { "row": 4, "sku_code": "BAD-001", "field": "width", "message": "Некоректне число" },
    { "row": 6, "sku_code": "", "field": "sku_code", "message": "Поле не може бути порожнім" }
  ]
}
```

`row` — номер рядка у файлі (заголовок = 1). Помилки структури файлу → `422`,
завеликий файл → `413`.

### GET /products/export

Повертає файл `products_YYYYMMDD_HHMMSS.csv` (UTF-8 BOM, `;`) або `.xlsx`.
Ті самі фільтри, що й у списку. Заголовок `X-Total-Count` — кількість рядків.

---

## Категорії

| Метод | Шлях | Права |
|---|---|---|
| GET | `/categories` | будь-який автентифікований |
| POST | `/categories` | root, administrator, warehouse_manager |
| PATCH | `/categories/{id}` | root, administrator, warehouse_manager |
| DELETE | `/categories/{id}` | root, administrator |

```json
[ { "category_id": 1, "name": "Побутова хімія", "description": null, "products_count": 2 } ]
```

Видалити категорію з товарами не можна (`409`).

---

## Склад (залишено з попереднього етапу)

| Метод | Шлях | Статус |
|---|---|---|
| GET | `/warehouses/{id}/map` | тимчасово зберігається в памʼяті процесу |
| PUT | `/warehouses/{id}/map` | те саме; відповідь — збережена мапа з `*_id` нових об'єктів |

Формат мапи — `WarehouseMapUpdateSchema` у `backend/app/schemas.py` (приклад — у Swagger):
метри, `coord_x`/`coord_y` — центр об'єкта, `rotation_angle` — градуси за годинниковою стрілкою [0, 360).
`walls` — вершини контуру з `vertex_order` (простий полігон, площа > 0), `partitions` — перегородки
`start_x/start_y/end_x/end_y/thickness/height`, далі `racks`, `obstacles`, `zones`, `entry_points`.
Об'єкти з `*_id` зберігають його, без `*_id` — отримують новий. Числа віддаються числами.

Усі ці ендпоінти вимагають авторизації; запис мапи — root / administrator / warehouse_manager.

---

## Стелажі та полиці

| Метод | Шлях | Права |
|---|---|---|
| GET | `/warehouses/{id}/racks` | будь-який автентифікований (свої склади; адміні — усі) |
| GET | `/warehouses/{id}/racks/{rack_code}` | те саме; полиці у скороченому вигляді |
| GET | `/warehouses/{id}/racks/{rack_code}/shelves` | те саме; повні дані полиць |
| GET | `/warehouses/{id}/racks/{rack_code}/shelves/{shelf_id}` | те саме |
| POST | `/warehouses/{id}/racks/{rack_code}/shelves` | root, administrator, warehouse_manager |
| PATCH | `/warehouses/{id}/racks/{rack_code}/shelves/{shelf_id}` | root, administrator, warehouse_manager |
| DELETE | `/warehouses/{id}/racks/{rack_code}/shelves/{shelf_id}` | root, administrator, warehouse_manager |

```json
[ {
  "shelf_id": 1, "shelf_code": "A-01", "qr": "RR1-A-01", "rack_id": 3,
  "width": "1.20", "length": "2.40", "height": "1.50", "max_weight": "500.000",
  "is_occupied": false, "status": "active", "inactive_reason": null, "volume_m3": 4.32
} ]
```

- `code` унікальний у стелажі, змінювати його PATCH-ем не можна; `qr` генерується на бекенді як `R{rack_code}-{shelf_code}`;
- габарити — `decimal(8, 2)` > 0, `max_weight` — `decimal(10, 3)` > 0;
- `status`: `active` | `occupied` | `inactive`; `occupied` вручну встановити не можна;
- для `status: "inactive"` обовʼязковий `inactive_reason`
  (`damaged | maintenance | stocktaking | quality_control | other`);
  при поверненні у `active` разом зі статусом треба надіслати `inactive_reason: null`;
- дублікат коду/QR — `409`, видалення зайнятої полиці — `409`, порожнє тіло PATCH — `422`.

---

## Залишки товарів

Сторінка «Залишки» (`/stock`). Реалізація — `backend/app/stock/router.py` і `listing.py`.
Старий `GET /stock` (суми по товарах для форм накладних) лишається без змін.

| Метод | Шлях | Права |
|---|---|---|
| GET | `/stock/items` | root, administrator, warehouse_manager (лише свій склад) |
| GET | `/stock/items/{product_id}` | те саме |
| GET | `/stock/items/export?format=csv\|xlsx` | те саме |
| GET | `/stock/batches` | те саме |
| GET | `/stock/details` | те саме; рядок — окремий залишок (товар × полиця × LPN) |

Комірнику та гостю — `403`. Менеджеру `warehouse_id` можна не передавати
(береться склад із профілю), чужий склад — `403`. Адміністратору `warehouse_id` обовʼязковий (`422`).

**Терміни.**

- Партія — прихідна накладна, з якою товар надійшов: `stock_item → LPN → inbound_order_item → inbound_order`.
  Фільтр за `inbound_order_id`, показується `invoice_number` (номер унікальний лише в межах постачальника).
- `on_hand` (фактично) — те, що лежить на полицях.
- `reserved` — сума `stock_reservation` по залишках товару (резерв під вихідні накладні, FIFO по LPN).
- `available = on_hand − reserved`.
- Кількості — рядки-decimal без хвостових нулів (`"1200"`, `"12.5"`).

До списку потрапляють товари, що зараз є на складі, і ті, що вже були на ньому (є рух товару),
але закінчились — вони показуються як «Немає».

**Наявність** (`availability`), те саме правило, що й бейдж на сторінці:

- `out_of_stock` — `available <= 0`;
- `low` — `available > 0` і `available < min_stock_level` (лише якщо мінімум задано);
- `in_stock` — решта.

`below_min` у рядку — `available < min_stock_level` (рядок підсвічується, включно з `available = 0`).

### GET /stock/items

Параметри: `warehouse_id`, `search` (SKU або назва, без урахування регістру), `inbound_order_id`
(партія), `category_id`, `availability`, `page`, `page_size` (1–200). Сортування — за `sku_code`.
Фільтр партії відбирає товари, частина яких лежить на складі з цієї партії; суми — по всьому товару.

```json
{
  "items": [{
    "product_id": 7, "sku_code": "BRK-100", "product_name": "Цегла червона М100",
    "category_id": 2, "category_name": "Стінові матеріали",
    "unit_of_measure": "pcs",
    "batches": [{ "inbound_order_id": 104, "invoice_number": "П-2026-104" }],
    "shelves": ["A-01-01-01", "R-5 · 1"],
    "on_hand": "1200", "reserved": "200", "available": "1000",
    "min_stock_level": "300", "below_min": false,
    "updated_at": "2026-12-05T22:58:00Z"
  }],
  "total": 6, "page": 1, "page_size": 20, "pages": 1,
  "summary": {
    "positions": 6, "batches": 6,
    "on_hand": "2414", "reserved": "765", "available": "1649",
    "below_min": 2
  }
}
```

- `shelves` — полиці, де товар лежить зараз, разом зі стелажем: `"R-5 · 1"`; якщо код полиці вже містить
  код стелажа (`"R-1-2"`), він не дублюється;
- `updated_at` — остання зміна залишку чи рух товару на складі;
- `summary` рахується по всьому складу **без** фільтрів (картки над таблицею).

### GET /stock/items/{product_id}

Ті самі поля, що й у рядку списку, плюс розміщення (від старіших партій до новіших) та резерви:

```json
{
  "product_id": 7, "sku_code": "BRK-100", "...": "...",
  "placements": [
    { "stock_item_id": 31, "inbound_order_id": 104, "batch": "П-2026-104",
      "shelf_id": 11, "shelf_code": "A-01-01-01", "rack_code": "A-01",
      "lpn": "LPN-0004211", "on_hand": "700", "reserved": "200", "available": "500" }
  ],
  "reservations": [
    { "outbound_order_id": 21, "invoice_number": "ВН-0021", "quantity": "200" }
  ]
}
```

`batch`, `inbound_order_id` і `lpn` — `null` для залишків, внесених до появи LPN.
Товару немає і не було на складі — `404`.

### GET /stock/items/export

Ті самі фільтри, що й у списку (без пагінації), плюс `format=csv|xlsx`.
Файл `stock_YYYYMMDD_HHMMSS.csv` (UTF-8 BOM, `;`) або `.xlsx` (кількості — числами,
рядки нижче мінімуму підсвічені), колонки: SKU, Товар, Категорія, Партії, Полиці, Фактично, Резерв,
Доступно, Мін. залишок, Од., Оновлено, Нижче мінімуму (так/ні). Заголовок `X-Total-Count`.

### GET /stock/batches

Партії, товар з яких зараз лежить на складі (для фільтра), від новіших до старіших:

```json
[ { "inbound_order_id": 121, "invoice_number": "П-2026-121",
    "supplier_name": "ТОВ «Будмайстер»", "received_at": "2026-12-05T18:12:00Z" } ]
```

### GET /stock/details

Деталізація по окремих залишках із пагінацією (`page_size` до 100). Фільтри: `search`,
`category_id`, `shelf_id`, `inbound_order_id`, `lpn_container_id`, `product_id`.
Поля: `stock_item_id`, товар і категорія, `shelf_id/shelf_code/rack_code`, `package_type`,
`lpn_container_id/lpn_qr`, `inbound_order_id/invoice_number`, `actual/reserved/available`.

---

## Службові

| Метод | Шлях | Опис |
|---|---|---|
| GET | `/` | перевірка, що API працює |
| GET | `/health` | стан API та підключення до БД |
| GET | `/docs` | Swagger UI |
