import { request } from './client';

/**
 * Журнали. Контракт узгоджений із задачею «API системних логів» (BE):
 * ендпоінтів ще немає в main, тому виклик може віддати 404 - сторінка
 * показує стан «API ще не готовий» замість порожньої таблиці.
 */

export interface AuditLogRow {
  log_id: number;
  timestamp: string;
  user_id: number | null;
  user_name: string;
  action: string;
  entity_type: string;
  entity_id: number | null;
  details: string | null;
}

export interface StockMovementRow {
  movement_id: number;
  timestamp: string;
  product_id: number;
  product_name: string;
  sku_code: string;
  lpn_qr: string | null;
  shelf_code: string | null;
  movement_type: string;
  quantity: string;
  order_id: number | null;
}

export interface Page<T> {
  items: T[];
  total: number;
}

export interface AuditLogFilters {
  date_from?: string;
  date_to?: string;
  user_id?: number;
  action?: string;
  entity_type?: string;
  page?: number;
  page_size?: number;
}

export interface MovementFilters {
  date_from?: string;
  date_to?: string;
  product_id?: number;
  lpn_qr?: string;
  shelf_code?: string;
  page?: number;
  page_size?: number;
}

export const getAuditLogs = (filters: AuditLogFilters) =>
  request<Page<AuditLogRow>>('/logs', { query: { ...filters } });

export const getStockMovements = (filters: MovementFilters) =>
  request<Page<StockMovementRow>>('/stock/movements', { query: { ...filters } });
