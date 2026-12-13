import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, ChevronLeft, ChevronRight, Download, Info, Loader, RefreshCw, Search, SearchX, X } from 'lucide-react';
import { useMemo, useState, type ReactNode } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { toast } from 'react-toastify';
import { ApiError } from '../api/client';
import {
  AUDIT_ENTITY_LABELS,
  AUDIT_EVENT_LABELS,
  MOVEMENT_KIND_FILTER,
  MOVEMENT_KIND_LABELS,
  fetchAllPages,
  getAuditLogs,
  getStockMovements,
  type AuditEntityType,
  type AuditEventType,
  type AuditLogFilters,
  type AuditLogRow,
  type LogPage,
  type MovementFilters,
  type MovementKind,
} from '../api/logs';
import type { RoleName, User } from '../api/types';
import { ROLE_LABELS, getUsers } from '../api/users';
import { useAuth } from '../auth/AuthContext';
import { AccessDenied } from '../auth/RequirePermission';
import { Button } from '../components/Button';
import { StatCard } from '../components/StatCard';
import { AuditLogDrawer } from '../components/logs/AuditLogDrawer';
import { EventBadge, MovementBadge } from '../components/logs/LogBadge';
import { LogUser } from '../components/logs/LogUser';
import { ErrorState, LoadingState, PageHeader } from '../components/ui';
import { useDebouncedValue } from '../hooks/useDebouncedValue';
import { useWarehouseName } from '../hooks/useWarehouse';
import { cx } from '../lib/cx';
import { formatNumber } from '../lib/format';
import {
  PERIOD_LABELS,
  csvFilename,
  detailsSummary,
  downloadCsv,
  eventLabel,
  isFailure,
  kyivDate,
  kyivDateTime,
  kyivMoment,
  kyivTime,
  movementDestination,
  movementDocumentLink,
  movementLabel,
  movementSource,
  objectLabel,
  periodCaption,
  periodRange,
  readMovementLink,
  subjectEmail,
  type PeriodPreset,
} from '../lib/logs';
import styles from './LogsPage.module.css';

type Tab = 'audit' | 'movements';

const TABS: { key: Tab; label: string }[] = [
  { key: 'audit', label: 'Системні логи' },
  { key: 'movements', label: 'Рух товарів' },
];

const PAGE_SIZE = 10;
const DEFAULT_PERIOD: PeriodPreset = '7d';
const SEARCH_MAX = 100;

export function LogsPage() {
  // З мапи складу приходять на «Рух товарів» з фільтрами в адресі (movementHistoryLink)
  const [searchParams] = useSearchParams();
  const [tab, setTab] = useState<Tab>(searchParams.get('tab') === 'movements' ? 'movements' : 'audit');
  const tabs = <LogTabs value={tab} onChange={setTab} />;
  return tab === 'audit' ? <AuditLogView tabs={tabs} /> : <MovementLogView tabs={tabs} />;
}

// ── Спільне ──────────────────────────────────────────────────────────────

function LogTabs({ value, onChange }: { value: Tab; onChange: (tab: Tab) => void }) {
  return (
    <div className={styles.tabs} role="tablist" aria-label="Розділи журналу">
      {TABS.map((item) => (
        <button
          key={item.key}
          type="button"
          role="tab"
          aria-selected={value === item.key}
          className={cx(styles.tab, value === item.key && styles.tabActive)}
          onClick={() => onChange(item.key)}
        >
          {item.label}
        </button>
      ))}
    </div>
  );
}

function HeaderActions({
  onRefresh,
  refreshing,
  onExport,
  exporting,
  canExport,
}: {
  onRefresh: () => void;
  refreshing: boolean;
  onExport: () => void;
  exporting: boolean;
  canExport: boolean;
}) {
  return (
    <>
      <Button variant="secondary" className={styles.headerButton} onClick={onRefresh} disabled={refreshing}>
        <RefreshCw size={16} className={refreshing ? 'spin' : undefined} aria-hidden />
        Оновити
      </Button>
      <Button className={styles.headerButton} onClick={onExport} disabled={exporting || !canExport}>
        {exporting ? <Loader size={16} className="spin" aria-hidden /> : <Download size={16} aria-hidden />}
        Експорт CSV
      </Button>
    </>
  );
}

/** Вибір періоду: пресети з макета, а «власний» відкриває два поля дат. */
function PeriodFilter({
  preset,
  from,
  to,
  onPreset,
  onFrom,
  onTo,
}: {
  preset: PeriodPreset;
  from: string;
  to: string;
  onPreset: (value: PeriodPreset) => void;
  onFrom: (value: string) => void;
  onTo: (value: string) => void;
}) {
  return (
    <>
      <select
        className={styles.filterSelect}
        value={preset}
        onChange={(event) => onPreset(event.target.value as PeriodPreset)}
        aria-label="Період"
      >
        {(Object.keys(PERIOD_LABELS) as PeriodPreset[]).map((value) => (
          <option key={value} value={value}>
            Період: {PERIOD_LABELS[value]}
          </option>
        ))}
      </select>
      {preset === 'custom' && (
        <>
          <input
            type="date"
            className={styles.dateInput}
            value={from}
            max={to || undefined}
            onChange={(event) => onFrom(event.target.value)}
            aria-label="Період від"
          />
          <input
            type="date"
            className={styles.dateInput}
            value={to}
            min={from || undefined}
            onChange={(event) => onTo(event.target.value)}
            aria-label="Період до"
          />
        </>
      )}
    </>
  );
}

function buildPages(current: number, total: number): number[] {
  const pages: number[] = [];
  const start = Math.max(1, Math.min(current - 2, total - 4));
  for (let page = start; page <= Math.min(total, start + 4); page += 1) pages.push(page);
  return pages;
}

function TableFooter({ hint, data, onPage }: { hint: string; data: LogPage<unknown>; onPage: (page: number) => void }) {
  const first = (data.page - 1) * data.page_size + 1;
  const last = Math.min(data.page * data.page_size, data.total);
  return (
    <div className={styles.footer}>
      <span className={styles.hint}>
        <Info size={14} aria-hidden /> {hint}
      </span>
      <div className={styles.pagination}>
        <span className={styles.pageInfo}>
          Показано {first === last ? first : `${first}–${last}`} з {formatNumber(data.total)}
        </span>
        <button
          type="button"
          className={styles.pageButton}
          onClick={() => onPage(Math.max(1, data.page - 1))}
          disabled={data.page <= 1}
          aria-label="Попередня сторінка"
        >
          <ChevronLeft size={16} aria-hidden />
        </button>
        {buildPages(data.page, data.pages).map((pageNumber) => (
          <button
            key={pageNumber}
            type="button"
            className={cx(styles.pageButton, pageNumber === data.page && styles.pageActive)}
            onClick={() => onPage(pageNumber)}
            aria-current={pageNumber === data.page ? 'page' : undefined}
          >
            {pageNumber}
          </button>
        ))}
        <button
          type="button"
          className={styles.pageButton}
          onClick={() => onPage(Math.min(data.pages, data.page + 1))}
          disabled={data.page >= data.pages}
          aria-label="Наступна сторінка"
        >
          <ChevronRight size={16} aria-hidden />
        </button>
      </div>
    </div>
  );
}

function EmptyState({ title, text, onReset }: { title: string; text: string; onReset?: () => void }) {
  return (
    <div className={styles.empty}>
      <span className={styles.emptyIcon} aria-hidden>
        <SearchX size={26} />
      </span>
      <p className={styles.emptyTitle}>{title}</p>
      <p className={styles.emptyText}>{text}</p>
      {onReset && <Button onClick={onReset}>Скинути фільтри</Button>}
    </div>
  );
}

function TimeCell({ iso }: { iso: string }) {
  return (
    <>
      <span className={styles.time}>{kyivTime(iso)}</span>
      <span className={styles.date}>{kyivDate(iso)}</span>
    </>
  );
}

/** Повідомлення про помилку експорту без технічних подробиць. */
const exportError = (error: unknown) => (error instanceof ApiError ? error.message : 'Не вдалося сформувати CSV');

// ── Системні логи ────────────────────────────────────────────────────────

function AuditLogView({ tabs }: { tabs: ReactNode }) {
  const queryClient = useQueryClient();
  const [preset, setPreset] = useState<PeriodPreset>(DEFAULT_PERIOD);
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const [userId, setUserId] = useState('');
  const [action, setAction] = useState<AuditEventType | ''>('');
  const [entityType, setEntityType] = useState<AuditEntityType | ''>('');
  const [search, setSearch] = useState('');
  const debouncedSearch = useDebouncedValue(search.trim(), 350);
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<AuditLogRow | null>(null);
  const [exporting, setExporting] = useState(false);

  // Будь-яка зміна фільтра повертає на першу сторінку
  const update =
    <T,>(setter: (value: T) => void) =>
    (value: T) => {
      setter(value);
      setPage(1);
    };

  const period = periodRange(preset, from, to);
  const filters: AuditLogFilters = {
    ...period,
    user_id: userId ? Number(userId) : undefined,
    action: action || undefined,
    entity_type: entityType || undefined,
    search: debouncedSearch || undefined,
  };

  const listQuery = useQuery({
    queryKey: ['logs', 'audit', 'list', filters, page],
    queryFn: () => getAuditLogs({ ...filters, page, page_size: PAGE_SIZE }),
    placeholderData: keepPreviousData,
  });
  // Картки рахують за період без інших фільтрів: досить total і найсвіжішого запису
  const countQuery = (key: string, extra: AuditLogFilters) =>
    ({
      queryKey: ['logs', 'audit', 'count', key, period],
      queryFn: () => getAuditLogs({ ...period, ...extra, page: 1, page_size: 1 }),
    }) as const;
  const totalQuery = useQuery(countQuery('all', {}));
  const failedQuery = useQuery(countQuery('failed', { action: 'login_failed' }));
  const blockedQuery = useQuery(countQuery('blocked', { action: 'account_blocked' }));
  const usersQuery = useQuery({
    queryKey: ['users', 'all-for-logs'],
    queryFn: () => getUsers({ page_size: 100 }),
    staleTime: 5 * 60_000,
  });

  const users = useMemo(
    () =>
      [...(usersQuery.data?.items ?? [])].sort((a, b) =>
        `${a.first_name} ${a.last_name}`.localeCompare(`${b.first_name} ${b.last_name}`, 'uk'),
      ),
    [usersQuery.data],
  );
  const usersById = useMemo(() => new Map<number, User>(users.map((user) => [user.user_id, user])), [users]);
  const roleOf = (id: number): RoleName | undefined => usersById.get(id)?.role;

  const data = listQuery.data;
  const hasFilters = Boolean(search.trim() || userId || action || entityType || preset !== DEFAULT_PERIOD);

  const resetFilters = () => {
    setPreset(DEFAULT_PERIOD);
    setFrom('');
    setTo('');
    setUserId('');
    setAction('');
    setEntityType('');
    setSearch('');
    setPage(1);
  };

  const handleExport = async () => {
    setExporting(true);
    try {
      const { items, total } = await fetchAllPages(getAuditLogs, filters);
      downloadCsv(
        csvFilename('journal'),
        ['Час (Київ)', 'Користувач', 'Email', 'Роль', 'Подія', 'Обʼєкт', 'Деталі', 'IP', 'Результат'],
        items.map((row) => {
          const role = row.user ? roleOf(row.user.user_id) : undefined;
          return [
            kyivDateTime(row.created_at),
            row.user ? `${row.user.first_name} ${row.user.last_name}`.trim() : '',
            row.user?.user_email ?? subjectEmail(row) ?? '',
            role ? ROLE_LABELS[role] : '',
            eventLabel(row.action),
            objectLabel(row),
            detailsSummary(row),
            row.ip_address ?? '',
            isFailure(row.action) ? 'помилка' : 'успіх',
          ];
        }),
      );
      if (items.length < total)
        toast.info(`Експортовано перші ${formatNumber(items.length)} з ${formatNumber(total)} записів`);
      else toast.success('Журнал експортовано у CSV');
    } catch (error) {
      toast.error(exportError(error));
    } finally {
      setExporting(false);
    }
  };

  const failedLast = failedQuery.data?.items[0];
  const blockedLast = blockedQuery.data?.items[0];
  const periodText = periodCaption(preset, from, to);

  return (
    <>
      <PageHeader
        title="Журнали"
        subtitle={`Усі склади · ${periodText}`}
        actions={
          <HeaderActions
            onRefresh={() => void queryClient.invalidateQueries({ queryKey: ['logs', 'audit'] })}
            refreshing={listQuery.isFetching}
            onExport={() => void handleExport()}
            exporting={exporting}
            canExport={Boolean(data?.total)}
          />
        }
      />
      {tabs}

      <div className={styles.stats}>
        <StatCard
          label="Подій за період"
          value={totalQuery.data ? formatNumber(totalQuery.data.total) : '—'}
          caption={`усі склади · ${periodText}`}
        />
        <StatCard
          label="Невдалих входів"
          value={failedQuery.data ? formatNumber(failedQuery.data.total) : '—'}
          caption={failedLast ? `остання — ${subjectEmail(failedLast) ?? 'невідомий'}` : 'за період не було'}
        />
        <StatCard
          label="Заблоковано акаунтів"
          value={blockedQuery.data ? formatNumber(blockedQuery.data.total) : '—'}
          caption={
            blockedLast
              ? `${subjectEmail(blockedLast) ?? 'обліковий запис'} · ${kyivMoment(blockedLast.created_at)}`
              : 'за період не було'
          }
        />
      </div>

      <section className={cx(styles.panel, styles.filters)} aria-label="Пошук і фільтри">
        <div className={styles.search}>
          <Search size={16} className={styles.searchIcon} aria-hidden />
          <input
            type="search"
            className={styles.searchInput}
            placeholder="Email, ПІБ, накладна, SKU, LPN"
            value={search}
            maxLength={SEARCH_MAX}
            onChange={(event) => update(setSearch)(event.target.value)}
            aria-label="Пошук за email, ПІБ, накладною, SKU або LPN"
          />
        </div>

        <PeriodFilter
          preset={preset}
          from={from}
          to={to}
          onPreset={update(setPreset)}
          onFrom={update(setFrom)}
          onTo={update(setTo)}
        />

        <select
          className={styles.filterSelect}
          value={userId}
          onChange={(event) => update(setUserId)(event.target.value)}
          aria-label="Користувач"
        >
          <option value="">Користувач: усі</option>
          {users.map((user) => (
            <option key={user.user_id} value={user.user_id}>
              {`${user.first_name} ${user.last_name}`.trim() || user.user_email}
            </option>
          ))}
        </select>

        <select
          className={styles.filterSelect}
          value={action}
          onChange={(event) => update(setAction)(event.target.value as AuditEventType | '')}
          aria-label="Тип події"
        >
          <option value="">Тип події: усі</option>
          {(Object.keys(AUDIT_EVENT_LABELS) as AuditEventType[]).map((value) => (
            <option key={value} value={value}>
              {AUDIT_EVENT_LABELS[value]}
            </option>
          ))}
        </select>

        <select
          className={styles.filterSelect}
          value={entityType}
          onChange={(event) => update(setEntityType)(event.target.value as AuditEntityType | '')}
          aria-label="Обʼєкт"
        >
          <option value="">Обʼєкт: усі</option>
          {(Object.keys(AUDIT_ENTITY_LABELS) as AuditEntityType[]).map((value) => (
            <option key={value} value={value}>
              {AUDIT_ENTITY_LABELS[value]}
            </option>
          ))}
        </select>

        <div className={styles.filtersEnd}>
          {hasFilters && (
            <button type="button" className={styles.resetChip} onClick={resetFilters}>
              Скинути фільтри
            </button>
          )}
          {data && <span className={styles.found}>Знайдено: {formatNumber(data.total)}</span>}
        </div>
      </section>

      <section className={styles.panel}>
        {listQuery.isPending && <LoadingState label="Завантажуємо журнал…" />}
        {listQuery.isError && !data && <ErrorState error={listQuery.error} onRetry={() => listQuery.refetch()} />}

        {data && data.items.length === 0 && (
          <EmptyState
            title="Нічого не знайдено"
            text={
              hasFilters
                ? `${debouncedSearch ? `За запитом «${debouncedSearch}»` : 'За обраними фільтрами'} немає подій за обраний період. Перевірте запит або скиньте фільтри.`
                : 'У журналі ще немає подій - вони зʼявляться після входів і дій користувачів.'
            }
            onReset={hasFilters ? resetFilters : undefined}
          />
        )}

        {data && data.items.length > 0 && (
          <>
            <div className={styles.tableWrap}>
              <table className={cx(styles.table, listQuery.isPlaceholderData && styles.stale)}>
                <thead>
                  <tr>
                    <th scope="col">Час</th>
                    <th scope="col">Користувач</th>
                    <th scope="col">Подія</th>
                    <th scope="col">Обʼєкт</th>
                    <th scope="col">Деталі</th>
                    <th scope="col">IP</th>
                    <th scope="col">Результат</th>
                    <th scope="col">
                      <span className="visually-hidden">Деталі події</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {data.items.map((row) => (
                    <tr
                      key={row.audit_log_id}
                      className={cx(styles.row, row.action === 'account_blocked' && styles.rowDanger)}
                      onClick={() => setSelected(row)}
                    >
                      <td className={styles.timeCell}>
                        <TimeCell iso={row.created_at} />
                      </td>
                      <td className={styles.userCell}>
                        <LogUser row={row} roleOf={roleOf} />
                      </td>
                      <td>
                        <EventBadge action={row.action} />
                      </td>
                      <td className={styles.object} title={objectLabel(row)}>
                        {objectLabel(row)}
                      </td>
                      <td className={styles.details}>{detailsSummary(row)}</td>
                      <td className={styles.ip}>{row.ip_address ?? '—'}</td>
                      <td>
                        {isFailure(row.action) ? (
                          <span className={styles.failure}>
                            <X size={14} aria-hidden /> помилка
                          </span>
                        ) : (
                          <span className={styles.success}>
                            <Check size={14} aria-hidden /> успіх
                          </span>
                        )}
                      </td>
                      <td>
                        <button
                          type="button"
                          className={styles.detailsButton}
                          onClick={(event) => {
                            event.stopPropagation();
                            setSelected(row);
                          }}
                          aria-label={`Деталі події: ${eventLabel(row.action)}, ${kyivDateTime(row.created_at)}`}
                        >
                          <ChevronRight size={16} aria-hidden />
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <TableFooter
              hint="Час київський · записи журналу не можна змінити чи видалити"
              data={data}
              onPage={setPage}
            />
          </>
        )}
      </section>

      {selected && <AuditLogDrawer row={selected} roleOf={roleOf} onClose={() => setSelected(null)} />}
    </>
  );
}

// ── Рух товарів ──────────────────────────────────────────────────────────

const formatQuantity = (value: string) => {
  const number = Number(value);
  if (Number.isNaN(number)) return value;
  const text = Math.abs(number).toLocaleString('uk-UA', { maximumFractionDigits: 3 });
  return number > 0 ? `+${text}` : number < 0 ? `−${text}` : text;
};

function MovementLogView({ tabs }: { tabs: ReactNode }) {
  const queryClient = useQueryClient();
  const [searchParams] = useSearchParams();
  const [initial] = useState(() => readMovementLink(searchParams));
  const [preset, setPreset] = useState<PeriodPreset>(initial.preset ?? DEFAULT_PERIOD);
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const [movementKind, setMovementKind] = useState<MovementKind | ''>('');
  // Один рядок пошуку: «LPN-…» шукає контейнер, решта - SKU (бекенд порівнює точно)
  const [term, setTerm] = useState(initial.term);
  const [batch, setBatch] = useState(initial.batch);
  const [rack, setRack] = useState('');
  // Полиця з мапи стоїть у полі «Полиця», але шукаємо за id: коди полиць повторюються в різних
  // стелажах. Щойно текст поля змінили - зв'язок із мапою відпадає і пошук іде за кодом.
  const [shelfLink, setShelfLink] = useState(
    initial.shelfId ? { id: initial.shelfId, label: initial.shelfLabel || `#${initial.shelfId}` } : null,
  );
  const [shelf, setShelf] = useState(shelfLink?.label ?? '');
  const debouncedTerm = useDebouncedValue(term.trim(), 350);
  const debouncedBatch = useDebouncedValue(batch.trim(), 350);
  const debouncedRack = useDebouncedValue(rack.trim(), 350);
  const debouncedShelf = useDebouncedValue(shelf.trim(), 350);
  const [page, setPage] = useState(1);
  const [exporting, setExporting] = useState(false);

  const update =
    <T,>(setter: (value: T) => void) =>
    (value: T) => {
      setter(value);
      setPage(1);
    };

  const isLpn = /^LPN-/i.test(debouncedTerm);
  const period = periodRange(preset, from, to);
  const filters: MovementFilters = {
    ...period,
    movement_type: movementKind ? MOVEMENT_KIND_FILTER[movementKind] : undefined,
    sku_code: debouncedTerm && !isLpn ? debouncedTerm : undefined,
    lpn_qr: isLpn ? debouncedTerm.toUpperCase() : undefined,
    invoice_number: debouncedBatch || undefined,
    // Полиця-джерело або полиця-призначення; стелаж уточнює, бо коди полиць повторюються.
    // Полиця з мапи - точно за id.
    shelf_id: shelfLink?.id,
    rack_code: shelfLink ? undefined : debouncedRack || undefined,
    shelf_code: shelfLink ? undefined : debouncedShelf || undefined,
  };

  const listQuery = useQuery({
    queryKey: ['logs', 'movements', 'list', filters, page],
    queryFn: () => getStockMovements({ ...filters, page, page_size: PAGE_SIZE }),
    placeholderData: keepPreviousData,
  });
  const countQuery = (key: string, extra: MovementFilters) =>
    ({
      queryKey: ['logs', 'movements', 'count', key, period],
      queryFn: () => getStockMovements({ ...period, ...extra, page: 1, page_size: 1 }),
    }) as const;
  const totalQuery = useQuery(countQuery('all', {}));
  const inboundQuery = useQuery(countQuery('putaway', { movement_type: MOVEMENT_KIND_FILTER.putaway }));
  const outboundQuery = useQuery(countQuery('picking', { movement_type: MOVEMENT_KIND_FILTER.picking }));
  const manualQuery = useQuery(countQuery('correction', { movement_type: MOVEMENT_KIND_FILTER.correction }));

  const data = listQuery.data;
  const hasFilters = Boolean(
    term.trim() || batch.trim() || rack.trim() || shelf.trim() || movementKind || preset !== DEFAULT_PERIOD,
  );
  const activeQuery = [
    debouncedTerm && (isLpn ? `LPN «${debouncedTerm.toUpperCase()}»` : `SKU «${debouncedTerm}»`),
    debouncedBatch && `партією «${debouncedBatch}»`,
    shelfLink
      ? `полицею «${shelfLink.label}»`
      : [debouncedRack && `стелажем «${debouncedRack}»`, debouncedShelf && `полицею «${debouncedShelf}»`]
          .filter(Boolean)
          .join(', '),
  ]
    .filter(Boolean)
    .join(', ');
  const periodText = periodCaption(preset, from, to);
  const count = (query: { data?: LogPage<unknown> }) => (query.data ? formatNumber(query.data.total) : '—');

  const resetFilters = () => {
    setPreset(DEFAULT_PERIOD);
    setFrom('');
    setTo('');
    setMovementKind('');
    setTerm('');
    setBatch('');
    setRack('');
    setShelf('');
    setShelfLink(null);
    setPage(1);
  };

  const handleExport = async () => {
    setExporting(true);
    try {
      const { items, total } = await fetchAllPages(getStockMovements, filters);
      downloadCsv(
        csvFilename('stock_movements'),
        [
          'Час (Київ)',
          'Тип руху',
          'SKU',
          'Товар',
          'Партія',
          'LPN',
          'Звідки: стелаж',
          'Звідки: полиця',
          'Куди: стелаж',
          'Куди: полиця',
          'Кількість',
          'Накладна (id)',
          'Виконавець',
        ],
        items.map((row) => [
          kyivDateTime(row.created_at),
          movementLabel(row.movement_type),
          row.sku_code,
          row.product_name,
          row.invoice_number ?? '',
          row.lpn_qr ?? '',
          row.source_rack_code ?? '',
          row.source_shelf_code ?? '',
          row.destination_rack_code ?? '',
          row.destination_shelf_code ?? '',
          row.quantity,
          row.order_id,
          row.user_full_name ?? row.user_email ?? '',
        ]),
        [10, 11],
      );
      if (items.length < total)
        toast.info(`Експортовано перші ${formatNumber(items.length)} з ${formatNumber(total)} рухів`);
      else toast.success('Рух товарів експортовано у CSV');
    } catch (error) {
      toast.error(exportError(error));
    } finally {
      setExporting(false);
    }
  };

  return (
    <>
      <PageHeader
        title="Журнали"
        subtitle={`Усі склади · ${periodText}`}
        actions={
          <HeaderActions
            onRefresh={() => void queryClient.invalidateQueries({ queryKey: ['logs', 'movements'] })}
            refreshing={listQuery.isFetching}
            onExport={() => void handleExport()}
            exporting={exporting}
            canExport={Boolean(data?.total)}
          />
        }
      />
      {tabs}

      <div className={styles.stats}>
        <StatCard label="Рухів за період" value={count(totalQuery)} caption="розміщення, відбори, корекції" />
        <StatCard
          label="Розміщень і відборів"
          value={inboundQuery.data && outboundQuery.data ? `${count(inboundQuery)} / ${count(outboundQuery)}` : '—'}
          caption="на полиці / з полиць під накладні"
        />
        <StatCard label="Корекцій" value={count(manualQuery)} caption="ручні зміни залишку" />
      </div>

      <section className={cx(styles.panel, styles.filters)} aria-label="Пошук і фільтри">
        <div className={styles.search}>
          <Search size={16} className={styles.searchIcon} aria-hidden />
          <input
            type="search"
            className={styles.searchInput}
            placeholder="SKU або LPN (точно)"
            value={term}
            maxLength={SEARCH_MAX}
            onChange={(event) => update(setTerm)(event.target.value)}
            aria-label="SKU товару або LPN контейнера, точний збіг"
          />
        </div>

        <input
          type="search"
          className={styles.textFilter}
          placeholder="Партія"
          value={batch}
          maxLength={50}
          onChange={(event) => update(setBatch)(event.target.value)}
          aria-label="Партія: точний номер прихідної накладної"
        />

        <input
          type="search"
          className={cx(styles.textFilter, styles.rackFilter)}
          placeholder="Стелаж"
          value={rack}
          maxLength={50}
          onChange={(event) => {
            // Полиця з мапи прийшла як підпис («R-1 · 2»), а не код - зі зміною стелажа її знімаємо
            if (shelfLink) {
              setShelfLink(null);
              setShelf('');
            }
            update(setRack)(event.target.value);
          }}
          aria-label="Стелаж: точний код, звідки або куди рухався товар"
        />

        <input
          type="search"
          className={styles.textFilter}
          placeholder="Полиця (код)"
          value={shelf}
          maxLength={50}
          onChange={(event) => {
            setShelfLink(null);
            update(setShelf)(event.target.value);
          }}
          aria-label="Полиця: точний код, звідки або куди рухався товар"
        />

        <select
          className={styles.filterSelect}
          value={movementKind}
          onChange={(event) => update(setMovementKind)(event.target.value as MovementKind | '')}
          aria-label="Тип руху"
        >
          <option value="">Тип руху: усі</option>
          {(Object.keys(MOVEMENT_KIND_LABELS) as MovementKind[]).map((value) => (
            <option key={value} value={value}>
              {MOVEMENT_KIND_LABELS[value]}
            </option>
          ))}
        </select>

        <PeriodFilter
          preset={preset}
          from={from}
          to={to}
          onPreset={update(setPreset)}
          onFrom={update(setFrom)}
          onTo={update(setTo)}
        />

        <div className={styles.filtersEnd}>
          {hasFilters && (
            <button type="button" className={styles.resetChip} onClick={resetFilters}>
              Скинути фільтри
            </button>
          )}
          {data && <span className={styles.found}>Знайдено: {formatNumber(data.total)}</span>}
        </div>
      </section>

      <section className={styles.panel}>
        {listQuery.isPending && <LoadingState label="Завантажуємо рух товарів…" />}
        {listQuery.isError && !data && <ErrorState error={listQuery.error} onRetry={() => listQuery.refetch()} />}

        {data && data.items.length === 0 && (
          <EmptyState
            title="Нічого не знайдено"
            text={
              hasFilters
                ? `${activeQuery ? `За ${activeQuery}` : 'За обраними фільтрами'} немає рухів товарів за обраний період. Перевірте значення (пошук точний) або скиньте фільтри.`
                : 'Рухи зʼявляться, щойно товар розмістять на полицях або відберуть під накладну.'
            }
            onReset={hasFilters ? resetFilters : undefined}
          />
        )}

        {data && data.items.length > 0 && (
          <>
            <div className={styles.tableWrap}>
              <table className={cx(styles.table, listQuery.isPlaceholderData && styles.stale)}>
                <thead>
                  <tr>
                    <th scope="col">Час</th>
                    <th scope="col">Тип руху</th>
                    <th scope="col">Товар</th>
                    <th scope="col">Партія</th>
                    <th scope="col">LPN</th>
                    <th scope="col">Звідки → куди</th>
                    <th scope="col" className={styles.num}>
                      К-сть
                    </th>
                    <th scope="col">Виконавець</th>
                    <th scope="col">Документ</th>
                  </tr>
                </thead>
                <tbody>
                  {data.items.map((row) => {
                    const quantity = Number(row.quantity);
                    const documentLink = movementDocumentLink(row);
                    const source = movementSource(row);
                    const destination = movementDestination(row);
                    return (
                      <tr key={row.movement_id}>
                        <td className={styles.timeCell}>
                          <TimeCell iso={row.created_at} />
                        </td>
                        <td>
                          <MovementBadge type={row.movement_type} />
                        </td>
                        <td>
                          <span className={styles.productName}>{row.product_name}</span>
                          <span className={styles.sku}>{row.sku_code}</span>
                        </td>
                        <td className={styles.shelf}>
                          {row.invoice_number ? (
                            <button
                              type="button"
                              className={styles.filterLink}
                              onClick={() => update(setBatch)(row.invoice_number ?? '')}
                              title="Показати рухи цієї партії"
                            >
                              {row.invoice_number}
                            </button>
                          ) : (
                            '—'
                          )}
                        </td>
                        <td className={styles.shelf}>
                          {row.lpn_qr ? (
                            <button
                              type="button"
                              className={styles.filterLink}
                              onClick={() => update(setTerm)(row.lpn_qr ?? '')}
                              title="Показати історію цього LPN"
                            >
                              {row.lpn_qr}
                            </button>
                          ) : (
                            '—'
                          )}
                        </td>
                        <td className={styles.shelf}>
                          <span className={cx(!source && styles.routeNone)}>{source ?? 'ззовні'}</span>
                          <span className={styles.routeArrow} aria-label="до">
                            {' → '}
                          </span>
                          <span className={cx(!destination && styles.routeNone)}>{destination ?? 'зі складу'}</span>
                        </td>
                        <td
                          className={cx(
                            styles.num,
                            styles.quantity,
                            quantity > 0 && styles.quantityIn,
                            quantity < 0 && styles.quantityOut,
                          )}
                        >
                          {formatQuantity(row.quantity)}
                        </td>
                        <td>{row.user_full_name ?? row.user_email ?? '—'}</td>
                        <td className={styles.document}>
                          {documentLink ? (
                            <Link to={documentLink}>Накладна #{row.order_id}</Link>
                          ) : row.order_id !== null ? (
                            `Накладна #${row.order_id}`
                          ) : (
                            '—'
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <TableFooter
              hint="Кількість: + надходження на полицю, − списання з полиці · час київський"
              data={data}
              onPage={setPage}
            />
          </>
        )}
      </section>
    </>
  );
}

// ── Недостатньо прав ─────────────────────────────────────────────────────

/** Екран відмови з макета: кому доступний журнал і під ким увійшов користувач. */
export function LogsAccessDenied() {
  const { session } = useAuth();
  const warehouseName = useWarehouseName();
  const user = session?.user;
  const role = user ? (ROLE_LABELS[user.role] ?? user.role).toLowerCase() : null;
  const who = role
    ? user?.warehouse_id != null
      ? ` Ви увійшли як ${role} (склад «${warehouseName}»).`
      : ` Ви увійшли як ${role}.`
    : '';
  return (
    <AccessDenied
      message={`Журнали дій і руху товарів доступні лише адміністратору (root / administrator).${who} Якщо доступ потрібен, зверніться до адміністратора.`}
    />
  );
}
