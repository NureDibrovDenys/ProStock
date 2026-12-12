import { request } from './client';

/**
 * Журнали: GET /api/v1/logs/audit і /api/v1/logs/movements (backend/app/logs).
 * Читати можуть лише root і адміністратор (дозвіл audit_log_read).
 */

export type AuditEventType =
  | 'login_success'
  | 'login_failed'
  | 'account_blocked'
  | 'password_changed'
  | 'user_created'
  | 'user_updated'
  | 'user_deleted'
  | 'product_created'
  | 'product_updated'
  | 'product_deleted'
  | 'products_imported'
  | 'order_posted'
  | 'order_cancelled'
  | 'task_step_completed'
  // Події складу й залишків (backend feature/logs-api); до злиття бекенду не приходять
  | 'warehouse_created'
  | 'warehouse_updated'
  | 'warehouse_deleted'
  | 'topology_updated'
  | 'task_created'
  | 'stock_adjusted';

export type AuditEntityType =
  | 'user'
  | 'product'
  | 'inbound_order'
  | 'outbound_order'
  | 'warehouse_task'
  | 'warehouse_task_step'
  | 'warehouse'
  | 'rack'
  | 'shelf'
  | 'stock_item';

export type StockMovementType = 'inbound_order' | 'outbound_order' | 'manual';

export interface AuditLogUser {
  user_id: number;
  user_email: string;
  first_name: string;
  last_name: string;
}

export interface AuditLogRow {
  audit_log_id: number;
  action: AuditEventType;
  entity_type: AuditEntityType | null;
  entity_id: number | null;
  details: Record<string, unknown> | null;
  ip_address: string | null;
  user_agent: string | null;
  created_at: string;
  user: AuditLogUser | null;
}

export interface StockMovementRow {
  movement_id: number;
  product_id: number;
  sku_code: string;
  product_name: string;
  warehouse_id: number;
  shelf_id: number;
  shelf_code: string;
  rack_code: string;
  /**
   * LPN і партія (номер прихідної накладної) руху. Бекенд віддає їх після злиття
   * feature/logs-api; до того полів немає - тому необовʼязкові.
   */
  lpn_container_id?: number | null;
  lpn_qr?: string | null;
  inbound_order_id?: number | null;
  invoice_number?: string | null;
  /** Decimal приходить рядком, напр. "12.000". */
  quantity: string;
  movement_type: StockMovementType;
  order_id: number | null;
  created_by_user_id: number | null;
  user_email: string | null;
  user_full_name: string | null;
  created_at: string;
}

export interface LogPage<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
  pages: number;
}

export interface AuditLogFilters {
  /** ISO 8601 з часовим поясом. */
  date_from?: string;
  date_to?: string;
  user_id?: number;
  action?: AuditEventType;
  entity_type?: AuditEntityType;
  entity_id?: number;
  /** Email, ПІБ, номер накладної, SKU або LPN; 1–100 символів. */
  search?: string;
  page?: number;
  /** Не більше 100. */
  page_size?: number;
}

export interface MovementFilters {
  date_from?: string;
  date_to?: string;
  warehouse_id?: number;
  product_id?: number;
  /** Точний збіг SKU. */
  sku_code?: string;
  /** Партія: id або точний номер прихідної накладної. */
  inbound_order_id?: number;
  invoice_number?: string;
  /** LPN: id або точний QR («LPN-0000025»). */
  lpn_container_id?: number;
  lpn_qr?: string;
  shelf_id?: number;
  /** Точний код полиці. */
  shelf_code?: string;
  order_id?: number;
  user_id?: number;
  movement_type?: StockMovementType;
  page?: number;
  page_size?: number;
}

export const getAuditLogs = (filters: AuditLogFilters) =>
  request<LogPage<AuditLogRow>>('/logs/audit', { query: { ...filters } });

export const getStockMovements = (filters: MovementFilters) =>
  request<LogPage<StockMovementRow>>('/logs/movements', { query: { ...filters } });

/** Короткі назви подій - як на мітках і у фільтрі «Тип події» з макета. */
export const AUDIT_EVENT_LABELS: Record<AuditEventType, string> = {
  login_success: 'Вхід',
  login_failed: 'Невдалий вхід',
  account_blocked: 'Блокування',
  password_changed: 'Зміна пароля',
  user_created: 'Новий користувач',
  user_updated: 'Зміна користувача',
  user_deleted: 'Видалення користувача',
  product_created: 'Новий товар',
  product_updated: 'Зміна товару',
  product_deleted: 'Видалення товару',
  products_imported: 'Імпорт товарів',
  order_posted: 'Проведення накладної',
  order_cancelled: 'Скасування накладної',
  task_step_completed: 'Крок завдання',
  warehouse_created: 'Новий склад',
  warehouse_updated: 'Зміна складу',
  warehouse_deleted: 'Видалення складу',
  topology_updated: 'Зміна карти складу',
  task_created: 'Нове завдання',
  stock_adjusted: 'Корекція залишку',
};

export const AUDIT_ENTITY_LABELS: Record<AuditEntityType, string> = {
  user: 'Користувач',
  product: 'Товар',
  inbound_order: 'Прихідна накладна',
  outbound_order: 'Вихідна накладна',
  warehouse_task: 'Завдання',
  warehouse_task_step: 'Крок завдання',
  warehouse: 'Склад',
  rack: 'Стелаж',
  shelf: 'Полиця',
  stock_item: 'Позиція залишку',
};

export const MOVEMENT_TYPE_LABELS: Record<StockMovementType, string> = {
  inbound_order: 'Розміщення',
  outbound_order: 'Відбір',
  manual: 'Корекція',
};

/** Усі сторінки за фільтрами (для експорту): бекенд віддає щонайбільше 100 рядків за раз. */
export async function fetchAllPages<T, F extends { page?: number; page_size?: number }>(
  load: (filters: F) => Promise<LogPage<T>>,
  filters: F,
  maxRows = 10_000,
): Promise<{ items: T[]; total: number }> {
  const items: T[] = [];
  let page = 1;
  let total = 0;
  for (;;) {
    const data = await load({ ...filters, page, page_size: 100 });
    total = data.total;
    items.push(...data.items);
    if (page >= data.pages || items.length >= maxRows) break;
    page += 1;
  }
  return { items: items.slice(0, maxRows), total };
}
