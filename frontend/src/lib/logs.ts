import {
  AUDIT_ENTITY_LABELS,
  AUDIT_EVENT_LABELS,
  MOVEMENT_KIND,
  MOVEMENT_KIND_LABELS,
  type AuditEventType,
  type AuditLogRow,
  type MovementKind,
  type StockMovementRow,
  type StockMovementType,
} from '../api/logs';
import type { RoleName } from '../api/types';
import { shelfLocation } from '../components/labels/labelData';
import { ROLE_LABELS } from '../api/users';

// ── Час ──────────────────────────────────────────────────────────────────

/** Журнал показує київський час незалежно від часового поясу браузера (див. підказку під таблицею). */
const KYIV = 'Europe/Kyiv';
const timeFormat = new Intl.DateTimeFormat('uk-UA', { timeZone: KYIV, hour: '2-digit', minute: '2-digit' });
const dateFormat = new Intl.DateTimeFormat('uk-UA', {
  timeZone: KYIV,
  day: '2-digit',
  month: '2-digit',
  year: 'numeric',
});
const dateTimeFormat = new Intl.DateTimeFormat('uk-UA', {
  timeZone: KYIV,
  day: '2-digit',
  month: '2-digit',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
});

export const kyivTime = (iso: string) => timeFormat.format(new Date(iso));
export const kyivDate = (iso: string) => dateFormat.format(new Date(iso));
export const kyivDateTime = (iso: string) => dateTimeFormat.format(new Date(iso));

/** «сьогодні 21:12», «вчора 09:02» або «05.12.2026 17:20». */
export function kyivMoment(iso: string, now = new Date()): string {
  const day = kyivDate(iso);
  if (day === kyivDate(now.toISOString())) return `сьогодні ${kyivTime(iso)}`;
  const yesterday = new Date(now.getTime() - 86_400_000);
  if (day === kyivDate(yesterday.toISOString())) return `вчора ${kyivTime(iso)}`;
  return `${day} ${kyivTime(iso)}`;
}

// ── Період ───────────────────────────────────────────────────────────────

export type PeriodPreset = 'today' | '7d' | '30d' | '90d' | 'all' | 'custom';

export const PERIOD_LABELS: Record<PeriodPreset, string> = {
  today: 'сьогодні',
  '7d': '7 днів',
  '30d': '30 днів',
  '90d': '90 днів',
  all: 'увесь час',
  custom: 'власний',
};

const PRESET_DAYS: Partial<Record<PeriodPreset, number>> = { today: 1, '7d': 7, '30d': 30, '90d': 90 };

/** Початок доби в локальному часі браузера, `daysAgo` днів тому. */
function startOfDay(daysAgo: number): Date {
  const date = new Date();
  date.setHours(0, 0, 0, 0);
  date.setDate(date.getDate() - daysAgo);
  return date;
}

/**
 * Межі періоду для API (ISO з часовим поясом). Пресет «7 днів» - сьогодні й шість
 * попередніх діб; власний період - дати з полів, «До» включно до кінця дня.
 */
export function periodRange(
  preset: PeriodPreset,
  customFrom: string,
  customTo: string,
): { date_from?: string; date_to?: string } {
  if (preset === 'all') return {};
  if (preset === 'custom') {
    return {
      date_from: customFrom ? new Date(`${customFrom}T00:00:00`).toISOString() : undefined,
      date_to: customTo ? new Date(`${customTo}T23:59:59.999`).toISOString() : undefined,
    };
  }
  return { date_from: startOfDay((PRESET_DAYS[preset] ?? 1) - 1).toISOString() };
}

const shortDate = (day: string) => day.split('-').reverse().join('.');

/** Для підзаголовка: «останні 7 днів», «сьогодні», «01.12.2026–12.12.2026». */
export function periodCaption(preset: PeriodPreset, customFrom: string, customTo: string): string {
  if (preset === 'today') return 'сьогодні';
  if (preset === 'all') return 'за весь час';
  if (preset !== 'custom') return `останні ${PERIOD_LABELS[preset]}`;
  if (customFrom && customTo) return `${shortDate(customFrom)}–${shortDate(customTo)}`;
  if (customFrom) return `з ${shortDate(customFrom)}`;
  if (customTo) return `до ${shortDate(customTo)}`;
  return 'за весь час';
}

// ── Системні логи ────────────────────────────────────────────────────────

export type EventTone = 'neutral' | 'olive' | 'success' | 'info' | 'warning' | 'danger' | 'dangerSolid';

export const EVENT_TONES: Record<AuditEventType, EventTone> = {
  login_success: 'neutral',
  login_failed: 'warning',
  account_blocked: 'dangerSolid',
  password_changed: 'neutral',
  user_created: 'olive',
  user_updated: 'olive',
  user_deleted: 'danger',
  product_created: 'olive',
  product_updated: 'olive',
  product_deleted: 'danger',
  products_imported: 'olive',
  order_posted: 'success',
  order_cancelled: 'danger',
  task_step_completed: 'info',
  warehouse_created: 'olive',
  warehouse_updated: 'olive',
  warehouse_deleted: 'danger',
  topology_updated: 'olive',
  task_created: 'info',
  stock_adjusted: 'warning',
};

const FAILED_EVENTS = new Set<AuditEventType>(['login_failed', 'account_blocked']);

/** Невдалий вхід і блокування - «помилка», решта подій записується лише після успішної дії. */
export const isFailure = (action: AuditEventType) => FAILED_EVENTS.has(action);

export const eventLabel = (action: string) => AUDIT_EVENT_LABELS[action as AuditEventType] ?? action;

const text = (value: unknown): string | null =>
  typeof value === 'string' && value.trim() ? value : typeof value === 'number' ? String(value) : null;

/** Email користувача, якого стосується подія: різні події кладуть його під різними ключами. */
export const subjectEmail = (row: AuditLogRow): string | null =>
  text(row.details?.user_email) ?? text(row.details?.target_email) ?? text(row.details?.email);

/** Колонка «Обʼєкт»: «Накладна ПН-000005», «Товар BRK-100», «Користувач worker@…». */
export function objectLabel(row: AuditLogRow): string {
  const details = row.details ?? {};
  switch (row.entity_type) {
    case 'user':
      return `Користувач ${subjectEmail(row) ?? (row.entity_id !== null ? `#${row.entity_id}` : '')}`.trim();
    case 'product':
      if (row.action === 'products_imported') return `Імпорт ${text(details.filename) ?? 'товарів'}`;
      return `Товар ${text(details.sku_code) ?? (row.entity_id !== null ? `#${row.entity_id}` : '')}`.trim();
    case 'inbound_order':
    case 'outbound_order':
      return `Накладна ${text(details.invoice_number) ?? `#${row.entity_id ?? ''}`}`;
    case 'warehouse_task':
      return `Завдання #${row.entity_id ?? ''}`;
    case 'warehouse_task_step':
      return text(details.task_id) ? `Завдання #${text(details.task_id)}` : `Крок #${row.entity_id ?? ''}`;
    case 'warehouse':
      return `Склад ${text(details.warehouse_name) ?? text(details.name) ?? `#${row.entity_id ?? ''}`}`;
    case 'rack':
      return `Стелаж ${text(details.rack_code) ?? text(details.code) ?? `#${row.entity_id ?? ''}`}`;
    case 'shelf':
      return `Полиця ${text(details.shelf_code) ?? text(details.code) ?? `#${row.entity_id ?? ''}`}`;
    case 'stock_item':
      return text(details.sku_code) ? `Залишок ${text(details.sku_code)}` : `Позиція залишку #${row.entity_id ?? ''}`;
    case null:
      return subjectEmail(row) ? `Користувач ${subjectEmail(row)}` : '—';
    default:
      return AUDIT_ENTITY_LABELS[row.entity_type] ?? '—';
  }
}

const REASON_LABELS: Record<string, string> = {
  user_not_found: 'користувача не знайдено',
  invalid_credentials: 'невірний пароль',
  max_failed_login_attempts_exceeded: 'забагато невдалих спроб',
  status_blocked: 'обліковий запис заблоковано',
  status_inactive: 'обліковий запис неактивний',
};

/** Назви полів у «Зміни» (users.build_diff / products.build_diff). */
export const FIELD_LABELS: Record<string, string> = {
  role: 'Роль',
  warehouse_id: 'Склад',
  status: 'Статус',
  first_name: 'Імʼя',
  last_name: 'Прізвище',
  user_email: 'Email',
  email: 'Email',
  position: 'Посада',
  name: 'Назва',
  sku_code: 'SKU',
  category_id: 'Категорія',
  unit_of_measure: 'Од. виміру',
  min_stock_level: 'Мін. залишок',
  width: 'Ширина',
  length: 'Довжина',
  height: 'Висота',
  weight: 'Вага',
  description: 'Опис',
  barcode: 'Штрихкод',
  warehouse_name: 'Склад',
  address: 'Адреса',
  rack_code: 'Стелаж',
  shelf_code: 'Полиця',
  quantity: 'Кількість',
  invoice_number: 'Накладна',
  lpn_qr: 'LPN',
  reason: 'Причина',
};

const STATUS_LABELS: Record<string, string> = {
  active: 'активний',
  inactive: 'неактивний',
  blocked: 'заблокований',
};

/** Значення поля зміни людською мовою: ролі й статуси - українською, порожнє - тире. */
export function changeValue(field: string, value: unknown): string {
  if (value === null || value === undefined || value === '') return '—';
  if (field === 'role' && typeof value === 'string') return (ROLE_LABELS[value as RoleName] ?? value).toLowerCase();
  if (field === 'status' && typeof value === 'string') return STATUS_LABELS[value] ?? value;
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

export type Change = { field: string; label: string; before: string; after: string };

/** Пари «було → стало» з details.changes; поля без before/after пропускаємо. */
export function detailChanges(row: AuditLogRow): Change[] {
  const changes = row.details?.changes;
  if (!changes || typeof changes !== 'object') return [];
  return Object.entries(changes as Record<string, unknown>).flatMap(([field, change]) => {
    if (!change || typeof change !== 'object' || !('before' in change) || !('after' in change)) return [];
    const { before, after } = change as { before: unknown; after: unknown };
    return [
      {
        field,
        label: FIELD_LABELS[field] ?? field,
        before: changeValue(field, before),
        after: changeValue(field, after),
      },
    ];
  });
}

const roleName = (value: unknown) => changeValue('role', value);

/** Колонка «Деталі»: короткий опис того, що сталося. */
export function detailsSummary(row: AuditLogRow): string {
  const d = row.details ?? {};
  const changes = detailChanges(row);
  const changesText = changes.map((c) => `${c.label.toLowerCase()}: ${c.before} → ${c.after}`).join(' · ');

  switch (row.action) {
    case 'login_success':
      return text(d.role) ? `вхід у систему · ${roleName(d.role)}` : 'вхід у систему';
    case 'login_failed':
      return REASON_LABELS[text(d.reason) ?? ''] ?? 'невдала спроба входу';
    case 'account_blocked':
      return text(d.max_attempts)
        ? `заблоковано після ${text(d.max_attempts)} невдалих спроб`
        : (REASON_LABELS[text(d.reason) ?? ''] ?? 'обліковий запис заблоковано');
    case 'password_changed':
      return d.method === 'admin_reset' ? 'пароль скинуто адміністратором' : 'пароль змінено власником';
    case 'user_created':
      return text(d.role) ? `роль: ${roleName(d.role)}` : 'створено обліковий запис';
    case 'user_deleted':
      return text(d.role) ? `видалено · роль: ${roleName(d.role)}` : 'обліковий запис видалено';
    case 'user_updated':
    case 'product_updated':
      return changesText || 'дані змінено';
    case 'product_created':
    case 'product_deleted':
      return text(d.name) ?? '—';
    case 'products_imported':
      return `створено ${text(d.created) ?? 0}, оновлено ${text(d.updated) ?? 0}, помилок ${text(d.failed) ?? 0}`;
    case 'order_posted': {
      const lpn = text(d.lpn_count) ?? text(d.containers_count);
      if (lpn) return `проведено, ${lpn} LPN`;
      if (text(d.items_count)) return `проведено, ${text(d.items_count)} позицій`;
      return 'проведено';
    }
    case 'order_cancelled':
      return text(d.canceled_containers) ? `скасовано, звільнено ${text(d.canceled_containers)} LPN` : 'скасовано';
    case 'task_step_completed': {
      const parts = [
        text(d.sku_code),
        text(d.quantity) ? `${Number(text(d.quantity))} од.` : null,
        text(d.lpn_qr),
      ].filter(Boolean);
      return parts.length ? `розміщено · ${parts.join(' · ')}` : 'крок виконано';
    }
    default:
      // Події, для яких ще немає окремого опису (склад, карта, завдання, корекція):
      // зміни, якщо є, інакше перші кілька пар «ключ: значення»
      return changesText || genericSummary(d);
  }
}

/** До трьох простих полів details - щоб нова подія не показувалась порожнім тире. */
function genericSummary(details: Record<string, unknown>): string {
  const parts = Object.entries(details)
    .filter(([key, value]) => key !== 'changes' && text(value) !== null)
    .slice(0, 3)
    .map(([key, value]) => `${(FIELD_LABELS[key] ?? key).toLowerCase()}: ${changeValue(key, value)}`);
  return parts.length ? parts.join(' · ') : '—';
}

/** Куди веде «Відкрити обʼєкт»; null - для видалених обʼєктів і подій без сторінки. */
export function objectLink(row: AuditLogRow): string | null {
  const d = row.details ?? {};
  switch (row.entity_type) {
    case 'user': {
      // /employees/:id/edit - лише для менеджера (редагування комірника); журнал читає адміністратор,
      // тому відкриваємо список співробітників, відфільтрований за email
      if (row.action === 'user_deleted') return null;
      const email = subjectEmail(row);
      return email ? `/employees?search=${encodeURIComponent(email)}` : '/employees';
    }
    case 'product': {
      const sku = text(d.sku_code);
      return row.action === 'product_deleted' || !sku
        ? row.action === 'products_imported'
          ? '/products'
          : null
        : `/products?search=${encodeURIComponent(sku)}`;
    }
    case 'inbound_order':
      return row.entity_id !== null ? `/orders/inbound/${row.entity_id}/edit` : null;
    case 'outbound_order':
      return row.entity_id !== null ? `/orders/outbound/${row.entity_id}/edit` : null;
    case 'warehouse_task':
    case 'warehouse_task_step':
      return text(d.inbound_order_id) ? `/orders/inbound/${text(d.inbound_order_id)}/edit` : null;
    case 'warehouse':
      return row.action === 'warehouse_deleted' ? null : '/warehouses';
    case 'rack': {
      const code = text(d.rack_code) ?? text(d.code);
      return code ? `/warehouse/racks/${encodeURIComponent(code)}` : '/warehouse';
    }
    case 'shelf':
      return '/warehouse';
    case 'stock_item':
      return '/stock';
    default:
      return null;
  }
}

/** «Windows · Chrome 131», «Android · мобільний застосунок». Без претензій на повноту - лише для людини. */
export function describeUserAgent(ua: string | null): string | null {
  if (!ua) return null;
  const os = /Windows/.test(ua)
    ? 'Windows'
    : /iPhone|iPad|iOS/.test(ua)
      ? 'iOS'
      : /Mac OS X|Macintosh/.test(ua)
        ? 'macOS'
        : /Android/.test(ua)
          ? 'Android'
          : /Linux/.test(ua)
            ? 'Linux'
            : null;
  const version = (pattern: RegExp) => ua.match(pattern)?.[1]?.split('.')[0];
  let client: string | null = null;
  if (/^Dart\//.test(ua) || /okhttp/i.test(ua)) client = 'мобільний застосунок';
  else if (version(/Edg\/([\d.]+)/)) client = `Edge ${version(/Edg\/([\d.]+)/)}`;
  else if (version(/Firefox\/([\d.]+)/)) client = `Firefox ${version(/Firefox\/([\d.]+)/)}`;
  else if (version(/Chrome\/([\d.]+)/)) client = `Chrome ${version(/Chrome\/([\d.]+)/)}`;
  else if (/Safari/.test(ua) && version(/Version\/([\d.]+)/)) client = `Safari ${version(/Version\/([\d.]+)/)}`;
  const parts = [os, client].filter(Boolean);
  return parts.length ? parts.join(' · ') : ua.slice(0, 60);
}

// ── Рух товарів ──────────────────────────────────────────────────────────

export type MovementTone = 'success' | 'info' | 'warning';

export const MOVEMENT_KIND_TONES: Record<MovementKind, MovementTone> = {
  putaway: 'success',
  picking: 'info',
  correction: 'warning',
};

export const movementKind = (type: StockMovementType): MovementKind | undefined => MOVEMENT_KIND[type];

export const movementLabel = (type: StockMovementType) => {
  const kind = movementKind(type);
  return kind ? MOVEMENT_KIND_LABELS[kind] : type;
};

/** Полиця-джерело руху («R-1 · 2»), або null, якщо товар прийшов ззовні. */
export const movementSource = (row: StockMovementRow): string | null =>
  row.source_shelf_code ? shelfLocation(row.source_rack_code, row.source_shelf_code) : null;

/** Полиця-призначення руху, або null, якщо товар пішов зі складу. */
export const movementDestination = (row: StockMovementRow): string | null =>
  row.destination_shelf_code ? shelfLocation(row.destination_rack_code, row.destination_shelf_code) : null;

/** Документ руху: розміщення - прихідна, відбір - вихідна накладна. */
export function movementDocumentLink(row: StockMovementRow): string | null {
  if (row.order_id === null) return null;
  const kind = movementKind(row.movement_type);
  if (kind === 'putaway') return `/orders/inbound/${row.order_id}/edit`;
  if (kind === 'picking') return `/orders/outbound/${row.order_id}/edit`;
  return null;
}

/** Фільтри «Руху товарів», які можна передати в журнал через адресу. */
export interface MovementLinkFilters {
  /** SKU або QR LPN («LPN-…») - як у рядку пошуку журналу. */
  term?: string | null;
  /** Номер прихідної накладної. */
  batch?: string | null;
  shelfId?: number | null;
  /** Підпис полиці для чипа фільтра, напр. «A · 3». */
  shelfLabel?: string | null;
}

/** Посилання на вкладку «Рух товарів» з фільтрами за весь час - для переходу з мапи. */
export function movementHistoryLink({ term, batch, shelfId, shelfLabel }: MovementLinkFilters): string {
  const params = new URLSearchParams({ tab: 'movements', period: 'all' });
  if (term) params.set('q', term);
  if (batch) params.set('batch', batch);
  if (shelfId) {
    params.set('shelf_id', String(shelfId));
    if (shelfLabel) params.set('shelf', shelfLabel);
  }
  return `/logs?${params.toString()}`;
}

/** Зворотне до movementHistoryLink: початкові фільтри журналу з адреси. */
export function readMovementLink(params: URLSearchParams) {
  const shelfId = Number(params.get('shelf_id'));
  const period = params.get('period');
  return {
    term: params.get('q') ?? '',
    batch: params.get('batch') ?? '',
    shelfId: Number.isInteger(shelfId) && shelfId > 0 ? shelfId : null,
    shelfLabel: params.get('shelf') ?? '',
    preset: period && period in PERIOD_LABELS && period !== 'custom' ? (period as PeriodPreset) : null,
  };
}

// ── CSV ──────────────────────────────────────────────────────────────────

const FORMULA_PREFIXES = ['=', '+', '-', '@', '\t', '\r'];

/** Комірка CSV: лапки за потреби і захист від формул (як в експорті залишків на бекенді). */
function csvCell(value: string | number | null | undefined, numeric = false): string {
  if (value === null || value === undefined) return '';
  let cell = String(value);
  if (!numeric && FORMULA_PREFIXES.some((prefix) => cell.startsWith(prefix))) cell = `'${cell}`;
  return /[";\r\n]/.test(cell) ? `"${cell.replace(/"/g, '""')}"` : cell;
}

/** UTF-8 з BOM і «;» - щоб Excel з українською локаллю відкрив файл одразу. */
export function downloadCsv(
  filename: string,
  header: string[],
  rows: (string | number | null)[][],
  numericColumns: number[] = [],
): void {
  const lines = [header.map((cell) => csvCell(cell)).join(';')].concat(
    rows.map((row) => row.map((cell, index) => csvCell(cell, numericColumns.includes(index))).join(';')),
  );
  const blob = new Blob(['﻿' + lines.join('\r\n')], { type: 'text/csv;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

/** «journal_2026-12-12.csv» у київській даті. */
export function csvFilename(prefix: string): string {
  const [day, month, year] = kyivDate(new Date().toISOString()).split('.');
  return `${prefix}_${year}-${month}-${day}.csv`;
}
