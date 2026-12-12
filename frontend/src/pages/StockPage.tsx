import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query';
import { ChevronLeft, ChevronRight, Download, FileSpreadsheet, Info, Loader, PackageOpen, RefreshCw, Search, SearchX, TriangleAlert } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';
import { toast } from 'react-toastify';
import { ApiError } from '../api/client';
import { getCategories } from '../api/products';
import { exportStock, getStockBatches, getStockItems } from '../api/stock';
import type { StockAvailability, StockItem, StockQuery } from '../api/types';
import { ROLE_LABELS } from '../api/users';
import { useAuth } from '../auth/AuthContext';
import { AccessDenied } from '../auth/RequirePermission';
import { Button } from '../components/Button';
import { NoWarehouseState } from '../components/NoWarehouseState';
import { StatCard, StatGrid } from '../components/StatCard';
import { AvailabilityBadge } from '../components/stock/AvailabilityBadge';
import { StockDetailsDrawer } from '../components/stock/StockDetailsDrawer';
import { ErrorState, LoadingState, PageHeader } from '../components/ui';
import { useCurrentWarehouse } from '../hooks/useCurrentWarehouse';
import { useDebouncedValue } from '../hooks/useDebouncedValue';
import { useWarehouseName } from '../hooks/useWarehouse';
import { cx } from '../lib/cx';
import { plural } from '../lib/format';
import { AVAILABILITY_LABELS, formatQuantity, formatStockDate, stockAvailability, unitLabel } from '../lib/stock';
import styles from './StockPage.module.css';

const PAGE_SIZE = 20;

const POSITION_FORMS: [string, string, string] = ['позиція', 'позиції', 'позицій'];

function buildPages(current: number, total: number): number[] {
  const pages: number[] = [];
  const start = Math.max(1, Math.min(current - 2, total - 4));
  for (let page = start; page <= Math.min(total, start + 4); page += 1) pages.push(page);
  return pages;
}

/** «1–20», а для одного рядка - просто «1». */
function pageRange(page: number, pageSize: number, total: number): string {
  const first = (page - 1) * pageSize + 1;
  const last = Math.min(page * pageSize, total);
  return first === last ? String(first) : `${first}–${last}`;
}

/** «щойно», «5 хв тому», «о 14:05» - для підзаголовка сторінки. */
function freshness(updatedAt: number, now: number): string {
  const minutes = Math.floor((now - updatedAt) / 60_000);
  if (minutes < 1) return 'щойно';
  if (minutes < 60) return `${minutes} хв тому`;
  return `о ${new Intl.DateTimeFormat('uk-UA', { hour: '2-digit', minute: '2-digit' }).format(updatedAt)}`;
}

/** Поточний час, що оновлюється раз на 30 с, щоб «оновлено N хв тому» не застигало. */
function useNow(intervalMs = 30_000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), intervalMs);
    return () => window.clearInterval(timer);
  }, [intervalMs]);
  return now;
}

export function StockPage() {
  const warehouseId = useCurrentWarehouse();
  if (warehouseId === null) return <NoWarehouseState />;
  // key: при зміні складу адміністратором фільтри (партії, сторінка) скидаються
  return <StockView key={warehouseId} warehouseId={warehouseId} />;
}

function StockView({ warehouseId }: { warehouseId: number }) {
  const warehouseName = useWarehouseName();
  const now = useNow();
  const queryClient = useQueryClient();
  const [selected, setSelected] = useState<StockItem | null>(null);

  const [search, setSearch] = useState('');
  const debouncedSearch = useDebouncedValue(search.trim(), 350);
  const [batch, setBatch] = useState('');
  const [categoryId, setCategoryId] = useState('');
  const [availability, setAvailability] = useState<StockAvailability | ''>('');
  const [page, setPage] = useState(1);
  const [exporting, setExporting] = useState<'csv' | 'xlsx' | null>(null);

  const filters: StockQuery = {
    warehouse_id: warehouseId,
    search: debouncedSearch || undefined,
    inbound_order_id: batch ? Number(batch) : undefined,
    category_id: categoryId ? Number(categoryId) : undefined,
    availability: availability || undefined,
  };

  const stockQuery = useQuery({
    queryKey: ['stock', 'items', filters, page],
    queryFn: () => getStockItems({ ...filters, page, page_size: PAGE_SIZE }),
    placeholderData: keepPreviousData,
  });
  const batchesQuery = useQuery({
    queryKey: ['stock', 'batches', warehouseId],
    queryFn: () => getStockBatches(warehouseId),
  });
  const categoriesQuery = useQuery({ queryKey: ['categories'], queryFn: getCategories });

  useEffect(() => {
    setPage(1);
  }, [debouncedSearch, batch, categoryId, availability]);

  const batchOptions = useMemo(() => {
    const batches = batchesQuery.data ?? [];
    const counts = new Map<string, number>();
    batches.forEach((b) => counts.set(b.invoice_number, (counts.get(b.invoice_number) ?? 0) + 1));
    // Однаковий номер у різних постачальників - додаємо назву постачальника
    return batches.map((b) => ({
      inbound_order_id: b.inbound_order_id,
      label:
        (counts.get(b.invoice_number) ?? 0) > 1 && b.supplier_name
          ? `${b.invoice_number} · ${b.supplier_name}`
          : b.invoice_number,
    }));
  }, [batchesQuery.data]);

  const data = stockQuery.data;
  const items = data?.items ?? [];
  const summary = data?.summary;
  const hasFilters = Boolean(search.trim() || batch || categoryId || availability);

  const resetFilters = () => {
    setSearch('');
    setBatch('');
    setCategoryId('');
    setAvailability('');
    setPage(1);
  };

  // Оновлює і таблицю, і партії, і відкриту панель деталей
  const refresh = () => void queryClient.invalidateQueries({ queryKey: ['stock'] });

  // Експорт бере ті самі фільтри, що й таблиця, але всі сторінки
  const handleExport = async (format: 'csv' | 'xlsx') => {
    setExporting(format);
    try {
      await exportStock(format, filters);
      toast.success(`Залишки експортовано у ${format === 'csv' ? 'CSV' : 'Excel'}`);
    } catch (error) {
      toast.error(error instanceof ApiError ? error.message : 'Не вдалося експортувати залишки');
    } finally {
      setExporting(null);
    }
  };

  const subtitle = data
    ? `Склад ${warehouseName} · оновлено ${freshness(stockQuery.dataUpdatedAt, now)}`
    : `Склад ${warehouseName}`;

  return (
    <>
      <PageHeader
        title="Залишки товарів"
        subtitle={subtitle}
        actions={
          <>
            <Button variant="secondary" className={styles.headerButton} onClick={refresh} disabled={stockQuery.isFetching}>
              <RefreshCw size={16} className={stockQuery.isFetching ? 'spin' : undefined} aria-hidden />
              Оновити
            </Button>
            <Button
              variant="secondary"
              className={styles.headerButton}
              onClick={() => void handleExport('xlsx')}
              disabled={exporting !== null || !data?.total}
            >
              {exporting === 'xlsx' ? (
                <Loader size={16} className="spin" aria-hidden />
              ) : (
                <FileSpreadsheet size={16} aria-hidden />
              )}
              Excel
            </Button>
            <Button
              className={styles.headerButton}
              onClick={() => void handleExport('csv')}
              disabled={exporting !== null || !data?.total}
            >
              {exporting === 'csv' ? <Loader size={16} className="spin" aria-hidden /> : <Download size={16} aria-hidden />}
              Експорт CSV
            </Button>
          </>
        }
      />

      {summary && (
        <div className={styles.stats}>
          <StatGrid>
            <StatCard
              label="Позицій"
              value={formatQuantity(summary.positions)}
              caption={`товарів у ${formatQuantity(summary.batches)} ${plural(summary.batches, ['партії', 'партіях', 'партіях'])}`}
            />
            <StatCard label="Фактично на складі" value={formatQuantity(summary.on_hand)} caption="одиниць на полицях" />
            <StatCard label="Зарезервовано" value={formatQuantity(summary.reserved)} caption="під вихідні накладні" />
            <StatCard label="Доступно" value={formatQuantity(summary.available)} caption="Фактично − Резерв" />
          </StatGrid>
        </div>
      )}

      {summary && summary.below_min > 0 && (
        <div className={styles.lowBanner} role="status">
          <TriangleAlert size={18} aria-hidden />
          <span>
            {summary.below_min} {plural(summary.below_min, ['товар', 'товари', 'товарів'])} нижче мінімального
            залишку - {summary.below_min === 1 ? 'його рядок підсвічено' : 'їхні рядки підсвічено'} в таблиці.
          </span>
        </div>
      )}

      <section className={cx(styles.panel, styles.filters)} aria-label="Пошук і фільтри">
        <div className={styles.search}>
          <Search size={16} className={styles.searchIcon} aria-hidden />
          <input
            type="search"
            className={styles.searchInput}
            placeholder="Пошук за SKU або назвою"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            aria-label="Пошук за SKU або назвою"
          />
        </div>

        <select
          className={styles.filterSelect}
          value={batch}
          onChange={(event) => setBatch(event.target.value)}
          aria-label="Фільтр за партією"
        >
          <option value="">Партія: усі</option>
          {batchOptions.map((item) => (
            <option key={item.inbound_order_id} value={item.inbound_order_id}>
              {item.label}
            </option>
          ))}
        </select>

        <select
          className={styles.filterSelect}
          value={categoryId}
          onChange={(event) => setCategoryId(event.target.value)}
          aria-label="Фільтр за категорією"
        >
          <option value="">Категорія: усі</option>
          {(categoriesQuery.data ?? []).map((category) => (
            <option key={category.category_id} value={category.category_id}>
              {category.name}
            </option>
          ))}
        </select>

        <select
          className={styles.filterSelect}
          value={availability}
          onChange={(event) => setAvailability(event.target.value as StockAvailability | '')}
          aria-label="Фільтр за наявністю"
        >
          <option value="">Наявність: усі</option>
          {(Object.keys(AVAILABILITY_LABELS) as StockAvailability[]).map((value) => (
            <option key={value} value={value}>
              {value === 'low' ? 'Мало (нижче мінімуму)' : AVAILABILITY_LABELS[value]}
            </option>
          ))}
        </select>

        <div className={styles.filtersEnd}>
          {hasFilters && (
            <button type="button" className={styles.resetChip} onClick={resetFilters}>
              Скинути фільтри
            </button>
          )}
          {data && (
            <span className={styles.found}>
              Знайдено: {data.total} {plural(data.total, POSITION_FORMS)}
            </span>
          )}
        </div>
      </section>

      <section className={styles.panel}>
        {stockQuery.isPending && <LoadingState label="Завантаження залишків…" />}
        {stockQuery.isError && !data && <ErrorState error={stockQuery.error} onRetry={() => stockQuery.refetch()} />}

        {data && items.length === 0 && (
          <div className={styles.empty}>
            <span className={styles.emptyIcon} aria-hidden>
              {hasFilters ? <SearchX size={26} /> : <PackageOpen size={26} />}
            </span>
            <p className={styles.emptyTitle}>{hasFilters ? 'Нічого не знайдено' : 'На складі ще немає товарів'}</p>
            <p className={styles.emptyText}>
              {hasFilters
                ? `${debouncedSearch ? `За запитом «${debouncedSearch}»` : 'За обраними фільтрами'} немає товарів на складі ${warehouseName}. Перевірте SKU або назву чи скиньте фільтри.`
                : 'Залишки з’являться, щойно комірник розмістить товар з прихідної накладної на полиці.'}
            </p>
            {hasFilters && <Button onClick={resetFilters}>Скинути фільтри</Button>}
          </div>
        )}

        {items.length > 0 && (
          <div className={styles.tableWrap}>
            <table className={cx(styles.table, stockQuery.isPlaceholderData && styles.stale)}>
              <thead>
                <tr>
                  <th scope="col">SKU</th>
                  <th scope="col">Товар</th>
                  <th scope="col">Партія</th>
                  <th scope="col">Полиці</th>
                  <th scope="col" className={styles.num}>
                    Фактично
                  </th>
                  <th scope="col" className={styles.num}>
                    Резерв
                  </th>
                  <th scope="col">Доступно</th>
                  <th scope="col">Од.</th>
                  <th scope="col">Оновлено</th>
                  <th scope="col">
                    <span className="visually-hidden">Деталі</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {items.map((item) => (
                  <StockRow key={item.product_id} item={item} onOpen={() => setSelected(item)} />
                ))}
              </tbody>
            </table>
          </div>
        )}

        {data && data.total > 0 && (
          <div className={styles.footer}>
            <span className={styles.hint}>
              <Info size={14} aria-hidden /> Доступно = Фактично − Резерв
            </span>
            <div className={styles.pagination}>
              <span className={styles.pageInfo}>
                Показано {pageRange(data.page, data.page_size, data.total)} з {data.total}
              </span>
              <button
                type="button"
                className={styles.pageButton}
                onClick={() => setPage((value) => Math.max(1, value - 1))}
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
                  onClick={() => setPage(pageNumber)}
                  aria-current={pageNumber === data.page ? 'page' : undefined}
                >
                  {pageNumber}
                </button>
              ))}
              <button
                type="button"
                className={styles.pageButton}
                onClick={() => setPage((value) => Math.min(data.pages, value + 1))}
                disabled={data.page >= data.pages}
                aria-label="Наступна сторінка"
              >
                <ChevronRight size={16} aria-hidden />
              </button>
            </div>
          </div>
        )}
      </section>

      {selected && (
        <StockDetailsDrawer item={selected} warehouseId={warehouseId} onClose={() => setSelected(null)} />
      )}
    </>
  );
}

function StockRow({ item, onOpen }: { item: StockItem; onOpen: () => void }) {
  const belowMin = item.below_min;
  const reservedZero = Number(item.reserved) === 0;

  return (
    <tr className={cx(styles.row, belowMin && styles.rowLow)} onClick={onOpen}>
      <td className={styles.sku}>{item.sku_code}</td>
      <td>
        <span className={styles.name}>{item.product_name}</span>
        {item.category_name && <span className={styles.category}>{item.category_name}</span>}
      </td>
      <td>
        <div className={styles.chips}>
          {item.batches.length === 0 && <span className={styles.muted}>-</span>}
          {item.batches.map((value) => (
            <span key={value.inbound_order_id} className={styles.chip}>
              {value.invoice_number}
            </span>
          ))}
        </div>
      </td>
      <td className={styles.shelves}>{item.shelves.length ? item.shelves.join(', ') : '-'}</td>
      <td className={styles.num}>{formatQuantity(item.on_hand)}</td>
      <td className={cx(styles.num, reservedZero && styles.muted)}>{formatQuantity(item.reserved)}</td>
      <td>
        <div className={styles.available}>
          <strong>{formatQuantity(item.available)}</strong>
          <AvailabilityBadge status={stockAvailability(item)} />
        </div>
        {belowMin && <span className={styles.minHint}>мін. {formatQuantity(item.min_stock_level)}</span>}
      </td>
      <td className={styles.muted}>{unitLabel(item.unit_of_measure)}</td>
      <td className={styles.muted}>{formatStockDate(item.updated_at)}</td>
      <td>
        <button
          type="button"
          className={styles.detailsButton}
          onClick={(event) => {
            event.stopPropagation();
            onOpen();
          }}
          aria-label={`Деталі: ${item.product_name}`}
          title="Розміщення на полицях"
        >
          <ChevronRight size={16} aria-hidden />
        </button>
      </td>
    </tr>
  );
}

/** Екран відмови з макета: пояснює, кому доступна сторінка і під ким увійшов користувач. */
export function StockAccessDenied() {
  const { session } = useAuth();
  const warehouseName = useWarehouseName();
  const user = session?.user;
  const role = user ? (ROLE_LABELS[user.role] ?? user.role).toLowerCase() : null;
  const who = role && user?.warehouse_id != null ? ` Ви увійшли як ${role} (склад «${warehouseName}»).` : '';

  return (
    <AccessDenied
      message={`Сторінка «Залишки товарів» доступна лише менеджеру цього складу та адміністратору.${who} Якщо доступ потрібен, зверніться до адміністратора.`}
    />
  );
}
