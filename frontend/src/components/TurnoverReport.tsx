import { useQuery } from '@tanstack/react-query';
import { ArrowRight, BarChart3 } from 'lucide-react';
import { Link } from 'react-router-dom';
import { getTurnoverAbc } from '../api/reports';
import { ABC_CLASS_META, formatSharePercent } from '../lib/abc';
import { cx } from '../lib/cx';
import { formatNumber, plural } from '../lib/format';
import { Card, ErrorState, LoadingState } from './ui';
import styles from './TurnoverReport.module.css';

const PERIOD_DAYS = 30;
const PRODUCT_FORMS: [string, string, string] = ['товар', 'товари', 'товарів'];

/** Віджет «ABC-аналіз оборотності · 30 днів» на головній сторінці (екрани 1, 5). */
export function TurnoverReport({ warehouseId }: { warehouseId: number }) {
  const query = useQuery({
    queryKey: ['turnover-abc', warehouseId, 'summary', PERIOD_DAYS],
    queryFn: () =>
      getTurnoverAbc(warehouseId, { periodDays: PERIOD_DAYS, includeUnshipped: true }),
  });

  const data = query.data;
  const isEmpty = data !== undefined && Number(data.total_shipped_quantity) === 0;
  const topClassA = data?.items.filter((item) => item.abc_class === 'A').slice(0, 3) ?? [];

  return (
    <Card
      title={`ABC-аналіз оборотності · ${PERIOD_DAYS} днів`}
      className={styles.card}
      headerRight={
        isEmpty ? (
          <span className={cx(styles.openReport, styles.openReportDisabled)} aria-disabled="true">
            Детальний звіт
            <ArrowRight size={14} aria-hidden />
          </span>
        ) : (
          <Link to="/reports/abc" className={styles.openReport}>
            Детальний звіт
            <ArrowRight size={14} aria-hidden />
          </Link>
        )
      }
    >
      {query.isPending && <LoadingState label="Рахуємо оборотність…" />}
      {query.isError && <ErrorState error={query.error} onRetry={() => query.refetch()} />}

      {isEmpty && (
        <div className={styles.empty}>
          <span className={styles.emptyIcon} aria-hidden>
            <BarChart3 size={22} />
          </span>
          <p className={styles.emptyTitle}>Недостатньо відвантажень за період</p>
          <p className={styles.emptyHint}>
            ABC-аналіз з&apos;явиться після перших відвантажень за {PERIOD_DAYS} днів.
          </p>
        </div>
      )}

      {data && !isEmpty && (
        <div className={styles.layout}>
          <div className={styles.summarySide}>
            <div className={styles.classCards}>
              {data.classes.map((row) => {
                const meta = ABC_CLASS_META[row.abc_class];
                return (
                  <div key={row.abc_class} className={styles.classCard}>
                    <span className={cx(styles.classBadge, styles[`badge_${row.abc_class}`])}>{meta.title}</span>
                    <p className={styles.classCount}>
                      {row.products_count} {plural(row.products_count, PRODUCT_FORMS)}
                    </p>
                    <p className={styles.classMeta}>{formatSharePercent(row.share, 0)} обороту</p>
                  </div>
                );
              })}
            </div>

            <div className={styles.proportionBlock}>
              <div className={styles.proportionBar} aria-label="Розподіл обороту між класами A, B, C">
                {data.classes.map((row) => {
                  const pct = Math.max(0, Number(row.share) * 100);
                  if (pct <= 0) return null;
                  return (
                    <span
                      key={row.abc_class}
                      className={cx(styles.proportionSegment, styles[`bar_${row.abc_class}`])}
                      style={{ width: `${pct}%` }}
                      title={`${ABC_CLASS_META[row.abc_class].title}: ${formatSharePercent(row.share, 1)}`}
                    />
                  );
                })}
              </div>
              <div className={styles.proportionLegend}>
                {data.classes.map((row) => (
                  <span key={row.abc_class} className={styles.legendItem}>
                    <span className={cx(styles.legendDot, styles[`bar_${row.abc_class}`])} />
                    {row.abc_class} — {formatSharePercent(row.share, 0)}
                  </span>
                ))}
              </div>
              <p className={styles.caption}>
                Клас A — до 80 % відвантажень, B — 80–95 %, C — решта й товари без відвантаження.
              </p>
            </div>
          </div>

          <div className={styles.topCard}>
            <h3 className={styles.topTitle}>Топ-3 товари класу A</h3>
            {topClassA.length === 0 ? (
              <p className={styles.topEmpty}>Товарів класу A за період немає</p>
            ) : (
              <ul className={styles.topList}>
                {topClassA.map((item) => (
                  <li key={item.product_id} className={styles.topItem}>
                    <span className={styles.topDot} aria-hidden />
                    <div className={styles.topInfo}>
                      <span className={styles.topName}>{item.product_name}</span>
                      <span className={styles.topMeta}>
                        {item.sku_code} · {formatNumber(Number(item.shipped_quantity))} {item.unit_of_measure} ·{' '}
                        {formatSharePercent(item.share, 1)}
                      </span>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      )}
    </Card>
  );
}
