from enum import Enum


class RoleName(str, Enum):
    ROOT = "root"
    ADMIN = "administrator"
    WAREHOUSE_MANAGER = "warehouse_manager"
    WORKER = "storekeeper"
    GUEST = "guest"


class UserStatus(str, Enum):
    ACTIVE = "active"
    INACTIVE = "inactive"
    BLOCKED = "blocked"


class ShelfStatus(str, Enum):
    ACTIVE = "active"
    OCCUPIED = "occupied"
    INACTIVE = "inactive"  # Не функціонує


class InactiveReason(str, Enum):
    DAMAGED = "damaged"  # Фізичне пошкодження
    MAINTENANCE = "maintenance"  # Планове технічне обслуговування
    STOCKTAKING = "stocktaking"  # Інвентаризація
    QUALITY_CONTROL = "quality_control"  # Перевірка якості
    OTHER = "other"


class ZoneType(str, Enum):
    INBOUND_DOCK = "inbound_dock"  # Зона приймання
    STORAGE_AREA = "storage_area"  # Зона зберігання
    OUTBOUND_DOCK = "outbound_dock"  # Зона відвантаження


class ObstacleType(str, Enum):
    COLUMN = "column"  # Колона
    PILLAR = "pillar"  # Стовп
    NICHE = "niche"  # Заглиблення
    RESTRICTED_ZONE = "restricted_zone"  # Зона обмеженого доступу
    OTHER = "other"


class PointType(str, Enum):
    INBOUND = "inbound"  # Точка прийняття
    OUTBOUND = "outbound"  # Точка відвантаження
    GENERAL_ENTRY = "general_entry"  # Основний вхід


class UnitOfMeasure(str, Enum):
    PCS = "pcs"
    KG = "kg"
    POUND = "pound"
    BOX = "box"
    PALLET = "pallet"
    OTHER = "other"


class SupplierStatus(str, Enum):
    ACTIVE = "active"
    INACTIVE = "inactive"
    BLOCKED = "blocked"


class RecipientStatus(str, Enum):
    ACTIVE = "active"  # Дозвіл на співпрацю
    INACTIVE = "inactive"  # Архівування (видалення)
    BLOCKED = "blocked"  # Заборона співпраці


class OrderStatus(str, Enum):
    DRAFT = "draft"
    IN_PROGRESS = "in_progress"
    READY = "ready"  # сформовано завдання
    COMPLETED = "completed"
    CANCELED = "canceled"


class StockMovementType(str, Enum):
    INBOUND_ORDER = "inbound_order"  # приймання за прихідною накладною
    OUTBOUND_ORDER = "outbound_order"  # відвантаження за вихідною накладною
    MANUAL = "manual"  # ручна корекція залишку
    PUTAWAY = "putaway"  # розміщення товару на полицю
    PICKING = "picking"  # відбір товару з полиці
    CORRECTION = "correction"  # корекція залишку


class OrderType(str, Enum):
    INBOUND = "inbound"
    OUTBOUND = "outbound"


class TaskType(str, Enum):
    PUTAWAY = "putaway"  # розміщення товару з прихідної накладної
    PICKING = "picking"  # відбір товару (для вихідних накладних)


class TaskStatus(str, Enum):
    NEW = "new"  # створено, в черзі
    ASSIGNED = "assigned"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELED = "canceled"


class TaskStepStatus(str, Enum):
    PENDING = "pending"
    COMPLETED = "completed"
    CANCELED = "canceled"


class LpnStatus(str, Enum):
    """Де зараз LPN-контейнер прихідної накладної."""

    PLANNED = "planned"  # створений під час проведення, місце на полиці зарезервоване
    RECEIVED = "received"  # комірник відсканував контейнер
    STORED = "stored"  # стоїть на полиці, залишок зараховано
    CANCELED = "canceled"  # накладну скасовано, резерв звільнено
    SHIPPED = "shipped"  # усе відібрано, контейнер порожній і більше не на полиці


class AuditEventType(str, Enum):
    LOGIN_SUCCESS = "login_success"
    LOGIN_FAILED = "login_failed"
    ACCOUNT_BLOCKED = "account_blocked"
    PASSWORD_CHANGED = "password_changed"
    
    USER_CREATED = "user_created"
    USER_UPDATED = "user_updated"
    USER_DELETED = "user_deleted"
    
    WAREHOUSE_CREATED = "warehouse_created"
    WAREHOUSE_UPDATED = "warehouse_updated"
    WAREHOUSE_DELETED = "warehouse_deleted"
    TOPOLOGY_UPDATED = "topology_updated"
    
    PRODUCT_CREATED = "product_created"
    PRODUCT_UPDATED = "product_updated"
    PRODUCT_DELETED = "product_deleted"
    PRODUCTS_IMPORTED = "products_imported"
    
    ORDER_POSTED = "order_posted"
    ORDER_CANCELLED = "order_cancelled"
    
    TASK_CREATED = "task_created"
    TASK_STEP_COMPLETED = "task_step_completed"
    
    STOCK_ADJUSTED = "stock_adjusted"


class AuditEntityType(str, Enum):
    USER = "user"
    WAREHOUSE = "warehouse"
    RACK = "rack"
    SHELF = "shelf"
    PRODUCT = "product"
    INBOUND_ORDER = "inbound_order"
    OUTBOUND_ORDER = "outbound_order"
    WAREHOUSE_TASK = "warehouse_task"
    WAREHOUSE_TASK_STEP = "warehouse_task_step"
    STOCK_ITEM = "stock_item"


#: LPN у цих статусах ще не на полиці, але місце під них уже зайняте.
LPN_RESERVING_STATUSES: tuple[LpnStatus, ...] = (LpnStatus.PLANNED, LpnStatus.RECEIVED)
