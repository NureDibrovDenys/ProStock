import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { BarChart3, ChevronLeft, ChevronRight, Download, TriangleAlert } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { toast } from 'react-toastify';
import { exportTurnoverAbcCsv, getTurnoverAbc, type TurnoverAbcOptions } from '../api/reports';
import { Button } from '../components/Button';
import { NoWarehouseState } from '../components/NoWarehouseState';
import { ParetoChart, ParetoLegend } from '../components/reports/ParetoChart';
import { PeriodRangePicker, type PeriodSelection } from '../components/reports/PeriodRangePicker';
import { Card, ErrorState, LoadingState, PageHeader } from '../components/ui';
import { useCurrentWarehouse } from '../hooks/useCurrentWarehouse';
import { useWarehouseName } from '../hooks/useWarehouse';
import {
  ABC_CLASS_META,
  type AbcClass,
  formatShareNumber,
  formatSharePercent,
  formatShortDate,
} from '../lib/abc';
import { cx } from '../lib/cx';
import { formatNumber, plural } from '../lib/format';
import styles from './AbcReportPage.module.css';

const PAGE_SIZE = 10;
const PRODUCT_FORMS: [string, string, string] = ['товар', 'товари', 'товарів'];
/** Запас вважаємо «малим», якщо його вистачає менш ніж на стільки днів. */
const LOW_STOCK_DAYS = 10;

function buildPages(current: number, total: number): number[] {
  if (total <= 5) {
    return Array.from({ length: total }, (_, index) => index + 1);
  }
  const pages = new Set<number>([1, 2, 3, total]);
  for (let p = current - 1; p <= current + 1; p += 1) {
    if (p >= 1 && p <= total) pages.add(p);
  }
  return [...pages].sort((a, b) => a - b);
}

function toIsoDate(date: Date): string {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}

function periodOptions(period: PeriodSelection): TurnoverAbcOptions {
  if (period.mode === 'custom') {
    return { dateFrom: period.dateFrom, dateTo: period.dateTo };
  }
  if (period.mode === 'month') {
    const today = new Date();
    return {
      dateFrom: toIsoDate(new Date(today.getFullYear(), today.getMonth(), 1)),
      dateTo: toIsoDate(today),
    };
  }
  return { periodDays: period.days };
}

export function AbcReportPage() {
  const warehouseId = useCurrentWarehouse();
  if (warehouseId === null) return <NoWarehouseState />;
  return <AbcReportView key={warehouseId} warehouseId={warehouseId} />;
}

function AbcReportView({ warehouseId }: { warehouseId: number }) {
  const warehouseName = useWarehouseName();
  const [period, setPeriod] = useState<PeriodSelection>({ mode: 'preset', days: 30 });
  const [abcClass, setAbcClass] = useState<AbcClass | undefined>(undefined);
  const [page, setPage] = useState(1);
  const [exporting, setExporting] = useState(false);

  useEffect(() => {
    setPage(1);
  }, [period, abcClass]);

  const basePeriod = useMemo(() => periodOptions(period), [period]);

  // Повний зріз для Парето-діаграми й підсумків (не залежить від фільтра класу й пагінації таблиці)
  const chartQuery = useQuery({
    queryKey: ['turnover-abc', warehouseId, 'chart', basePeriod],
    queryFn: () => getTurnoverAbc(warehouseId, { ...basePeriod, includeUnshipped: true }),
    placeholderData: keepPreviousData,
  });

  const tableQuery = useQuery({
    queryKey: ['turnover-abc', warehouseId, 'table', basePeriod, abcClass ?? 'all', page],
    queryFn: () =>
      getTurnoverAbc(warehouseId, {
        ...basePeriod,
        abcClass,
        offset: (page - 1) * PAGE_SIZE,
        limit: PAGE_SIZE,
        includeUnshipped: true,
      }),
    placeholderData: keepPreviousData,
  });

  const summary = chartQuery.data ?? tableQuery.data;
  const tableData = tableQuery.data;
  const totalItems = tableData?.total_items ?? 0;
  const totalPages = Math.max(1, Math.ceil(totalItems / PAGE_SIZE));
  const pages = buildPages(page, totalPages);

  const handleExport = async () => {
    setExporting(true);
    try {
      await exportTurnoverAbcCsv(warehouseId, { ...basePeriod, abcClass, includeUnshipped: true });
    } catch (error) {
      toast.error(error instanceof Error ? error.message : 'Не вдалося експортувати звіт');
    } finally {
      setExporting(false);
    }
  };

  const zeroShippedByClass = useMemo(() => {
    const map: Record<AbcClass, number> = { A: 0, B: 0, C: 0 };
    chartQuery.data?.items.forEach((item) => {
      if (Number(item.shipped_quantity) === 0) map[item.abc_class] += 1;
    });
    return map;
  }, [chartQuery.data]);

  const displayWarehouseName = /склад/i.test(warehouseName ?? '')
    ? warehouseName
    : `Склад ${warehouseName}`;
  const subtitle = summary
    ? `${displayWarehouseName} · відвантаження за ${formatShortDate(summary.period_start)} – ${formatShortDate(summary.period_end)} · ${summary.products_count} ${plural(summary.products_count, PRODUCT_FORMS)}`
    : displayWarehouseName;

  return (
    <>
      <nav className={styles.breadcrumb} aria-label="Навігаційний ланцюжок">
        <Link to="/dashboard" className={styles.breadcrumbLink}>
          Головна
        </Link>
        <span className={styles.breadcrumbSep} aria-hidden>
          /
        </span>
        <span className={styles.breadcrumbCurrent}>Звіт оборотності</span>
      </nav>

      <PageHeader
        title="Звіт оборотності (ABC)"
        subtitle={subtitle}
        actions={
          <div className={styles.actions}>
            <PeriodRangePicker value={period} onChange={setPeriod} />
            <Button
              className={styles.exportBtn}
              onClick={handleExport}
              disabled={exporting || !summary || summary.products_count === 0}
            >
              <Download size={15} aria-hidden />
              {exporting ? 'Експорт…' : 'Експорт CSV'}
            </Button>
          </div>
        }
      />

      {chartQuery.isPending && !summary && <LoadingState label="Формуємо звіт оборотності…" />}
      {chartQuery.isError && !summary && <ErrorState error={chartQuery.error} onRetry={() => chartQuery.refetch()} />}

      {summary && (
        <>
          <div className={styles.kpiGrid}>
            {summary.classes.map((cls) => {
              const meta = ABC_CLASS_META[cls.abc_class];
              const includesUnshipped = cls.abc_class === 'C' && zeroShippedByClass.C > 0;
              return (
                <div key={cls.abc_class} className={styles.kpiCard}>
                  <div className={styles.kpiHead}>
                    <span className={cx(styles.classPill, styles[`pill_${cls.abc_class}`])}>{meta.title}</span>
                  </div>
                  <p className={styles.kpiCount}>
                    {cls.products_count} {plural(cls.products_count, PRODUCT_FORMS)}
                  </p>
                  <p className={styles.kpiValue}>{formatSharePercent(cls.share, 1)}</p>
                  <p className={styles.kpiMeta}>
                    відвантажено {formatNumber(Number(cls.shipped_quantity))} од.
                    {includesUnshipped ? ' · вкл. без відвантаження' : ''}
                  </p>
                </div>
              );
            })}
          </div>

          {summary.products_count === 0 ? (
            <Card className={styles.emptyCard}>
              <div className={styles.empty}>
                <span className={styles.emptyIcon} aria-hidden>
                  <BarChart3 size={24} />
                </span>
                <p className={styles.emptyTitle}>За обраний період відвантажень не знайдено</p>
                <p className={styles.emptyHint}>
                  Оберіть довший діапазон дат або проведіть видаткову накладну на складі
                </p>
              </div>
            </Card>
          ) : (
            <>
              <Card
                title="Парето-діаграма: частка товарів в обороті"
                className={styles.paretoCard}
                headerRight={<ParetoLegend />}
              >
                <ParetoChart items={chartQuery.data?.items ?? []} />
              </Card>

              <Card className={styles.tableCard}>
                <div className={styles.tabsRow} role="tablist" aria-label="Фільтр за ABC-класом">
                  <button
                    type="button"
                    role="tab"
                    aria-selected={abcClass === undefined}
                    className={cx(styles.tabBtn, abcClass === undefined && styles.tabActive)}
                    onClick={() => setAbcClass(undefined)}
                  >
                    Усі
                  </button>
                  {(['A', 'B', 'C'] as const).map((cls) => (
                    <button
                      key={cls}
                      type="button"
                      role="tab"
                      aria-selected={abcClass === cls}
                      className={cx(styles.tabBtn, abcClass === cls && styles.tabActive)}
                      onClick={() => setAbcClass(cls)}
                    >
                      Клас {cls}
                    </button>
                  ))}
                </div>

                {tableQuery.isError ? (
                  <ErrorState error={tableQuery.error} onRetry={() => tableQuery.refetch()} />
                ) : (
                  <>
                    <div className={styles.tableWrap}>
                      <table className={styles.table}>
                        <thead>
                          <tr>
                            <th scope="col" className={styles.numCol}>
                              №
                            </th>
                            <th scope="col">SKU</th>
                            <th scope="col">Товар</th>
                            <th scope="col">Клас</th>
                            <th scope="col" className={styles.numCol}>
                              Відвантажено, од.
                            </th>
                            <th scope="col" className={styles.numCol}>
                              Частка, %
                            </th>
                            <th scope="col" className={styles.numCol}>
                              Накопичено, %
                            </th>
                            <th scope="col" className={styles.numCol}>
                              Залишок
                            </th>
                            <th scope="col" className={styles.numCol}>
                              Днів запасу
                            </th>
                          </tr>
                        </thead>
                        <tbody>
                          {(tableData?.items ?? []).length === 0 ? (
                            <tr>
                              <td colSpan={9} className={styles.noRows}>
                                У цьому класі позицій немає
                              </td>
                            </tr>
                          ) : (
                            (tableData?.items ?? []).map((item, idx) => {
                              const rowNumber = (page - 1) * PAGE_SIZE + idx + 1;
                              const cumPct = Math.min(
                                100,
                                Math.max(0, Number(item.cumulative_share) * 100),
                              );
                              return (
                                <tr key={item.product_id}>
                                  <td className={cx(styles.numCol, styles.muted)}>{rowNumber}</td>
                                  <td className={styles.sku}>{item.sku_code}</td>
                                  <td className={styles.productName}>{item.product_name}</td>
                                  <td>
                                    <span className={cx(styles.classBadge, styles[`badge_${item.abc_class}`])}>
                                      {item.abc_class}
                                    </span>
                                  </td>
                                  <td className={styles.numCol}>
                                    {formatNumber(Number(item.shipped_quantity))}
                                  </td>
                                  <td className={styles.numCol}>{formatShareNumber(item.share, 1)}</td>
                                  <td className={styles.numCol}>
                                    <span className={styles.cumCell}>
                                      <span>{formatShareNumber(item.cumulative_share, 1)}</span>
                                      <span className={styles.miniTrack}>
                                        <span
                                          className={cx(styles.miniBar, styles[`bar_${item.abc_class}`])}
                                          style={{ width: `${Math.max(cumPct, 2)}%` }}
                                        />
                                      </span>
                                    </span>
                                  </td>
                                  <td className={styles.numCol}>
                                    {formatNumber(Number(item.stock_quantity))}
                                  </td>
                                  <td className={styles.numCol}>
                                    {item.days_of_supply === null ? (
                                      <span className={styles.muted}>—</span>
                                    ) : item.days_of_supply < LOW_STOCK_DAYS ? (
                                      <span className={styles.lowStock}>
                                        <TriangleAlert size={13} aria-hidden />
                                        {item.days_of_supply} дн. · мало
                                      </span>
                                    ) : (
                                      `${item.days_of_supply} дн.`
                                    )}
                                  </td>
                                </tr>
                              );
                            })
                          )}
                        </tbody>
                      </table>
                    </div>

                    {totalItems > 0 && (
                      <div className={styles.pagination}>
                        <span className={styles.pageInfo}>
                          Показано {(page - 1) * PAGE_SIZE + 1}–{Math.min(page * PAGE_SIZE, totalItems)} з{' '}
                          {totalItems} · сортування за відвантаженнями ↓
                        </span>
                        <div className={styles.pageButtons}>
                          <button
                            type="button"
                            className={styles.pageBtn}
                            disabled={page <= 1}
                            aria-label="Попередня сторінка"
                            onClick={() => setPage((p) => Math.max(1, p - 1))}
                          >
                            <ChevronLeft size={15} />
                          </button>
                          {pages.map((p) => (
                            <button
                              key={p}
                              type="button"
                              className={cx(styles.pageBtn, p === page && styles.pageActive)}
                              aria-current={p === page ? 'page' : undefined}
                              onClick={() => setPage(p)}
                            >
                              {p}
                            </button>
                          ))}
                          <button
                            type="button"
                            className={styles.pageBtn}
                            disabled={page >= totalPages}
                            aria-label="Наступна сторінка"
                            onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                          >
                            <ChevronRight size={15} />
                          </button>
                        </div>
                      </div>
                    )}
                  </>
                )}
              </Card>
            </>
          )}
        </>
      )}
    </>
  );
}
