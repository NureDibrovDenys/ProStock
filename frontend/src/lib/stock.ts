import type { StockAvailability, StockItem, UnitOfMeasure } from '../api/types';
import { UNIT_LABELS } from '../api/types';

const quantityFormat = new Intl.NumberFormat('uk-UA', { maximumFractionDigits: 3 });
const dateTimeFormat = new Intl.DateTimeFormat('uk-UA', {
  day: '2-digit',
  month: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
});

/** Кількість-рядок з бекенду ("1200.000") → "1 200". */
export function formatQuantity(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === '') return '-';
  const parsed = Number(value);
  return Number.isFinite(parsed) ? quantityFormat.format(parsed) : String(value);
}

/** "05.12, 22:58" для колонки «Оновлено». */
export function formatStockDate(iso: string | null): string {
  if (!iso) return '-';
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? '-' : dateTimeFormat.format(date);
}

export const unitLabel = (unit: UnitOfMeasure) => UNIT_LABELS[unit] ?? unit;

/** Мінімальний залишок задано і доступна кількість під ним - рядок підсвічується. */
export function isBelowMin(item: Pick<StockItem, 'available' | 'min_stock_level'>): boolean {
  if (item.min_stock_level === null) return false;
  return Number(item.available) < Number(item.min_stock_level);
}

/** Те саме правило, що й фільтр `availability` на бекенді (API.md). */
export function stockAvailability(item: Pick<StockItem, 'available' | 'min_stock_level'>): StockAvailability {
  if (Number(item.available) <= 0) return 'out_of_stock';
  return isBelowMin(item) ? 'low' : 'in_stock';
}

export const AVAILABILITY_LABELS: Record<StockAvailability, string> = {
  in_stock: 'Доступно',
  low: 'Мало',
  out_of_stock: 'Немає',
};
