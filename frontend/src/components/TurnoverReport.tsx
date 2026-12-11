import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { getTurnoverAbc } from '../api/reports';
import { Button } from './Button';
import { Card, ErrorState, LoadingState } from './ui';
import { formatNumber } from '../lib/format';
import styles from './TurnoverReport.module.css';

const PERIODS = [7, 30, 90] as const;

const CLASS_LABELS: Record<'A' | 'B' | 'C', string> = {
  A: 'A · найбільший оборот',
  B: 'B · середній',
  C: 'C · решта',
};

/** Звіт оборотності складу за період із ABC-класами (BE: /reports/turnover-abc). */
export function TurnoverReport({ warehouseId }: { warehouseId: number }) {
  const [periodDays, setPeriodDays] = useState<number>(30);
  const query = useQuery({
    queryKey: ['turnover-abc', warehouseId, periodDays],
    queryFn: () => getTurnoverAbc(warehouseId, periodDays, { limit: 10 }),
  });

  return (
    <Card title="Оборотність за ABC-аналізом">
      <div className={styles.toolbar}>
        <div className={styles.periods} role="group" aria-label="Період звіту">
          {PERIODS.map((days) => (
            <Button
              key={days}
              variant={days === periodDays ? 'primary' : 'secondary'}
              className={styles.periodButton}
              onClick={() => setPeriodDays(days)}
            >
              {days} днів
            </Button>
          ))}
        </div>
        {query.data && (
          <span className={styles.total}>
            Відвантажено: {formatNumber(Number(query.data.total_shipped_quantity))}{' '}
            · товарів: {query.data.products_count}
          </span>
        )}
      </div>

      {query.isPending && <LoadingState label="Рахуємо оборотність…" />}
      {query.isError && <ErrorState error={query.error} onRetry={() => query.refetch()} />}

      {query.data && query.data.products_count === 0 && (
        <p className={styles.muted}>
          За останні {periodDays} днів відвантажень не було.
        </p>
      )}

      {query.data && query.data.products_count > 0 && (
        <>
          <ul className={styles.classes}>
            {query.data.classes.map((row) => (
              <li key={row.abc_class} className={styles.classRow}>
                <span className={`${styles.classBadge} ${styles[`class${row.abc_class}`]}`}>
                  {row.abc_class}
                </span>
                <span className={styles.classLabel}>{CLASS_LABELS[row.abc_class]}</span>
                <span className={styles.classShare}>
                  {(Number(row.share) * 100).toFixed(0)}%
                </span>
                <span className={styles.classQuantity}>
                  {formatNumber(Number(row.shipped_quantity))}
                </span>
              </li>
            ))}
          </ul>

          <table className={styles.table}>
            <thead>
              <tr>
                <th scope="col">Товар</th>
                <th scope="col">Клас</th>
                <th scope="col" className={styles.number}>Відвантажено</th>
                <th scope="col" className={styles.number}>Частка</th>
              </tr>
            </thead>
            <tbody>
              {query.data.items.map((item) => (
                <tr key={item.product_id}>
                  <td>
                    <span className={styles.sku}>{item.sku_code}</span> {item.product_name}
                  </td>
                  <td>
                    <span className={`${styles.classBadge} ${styles[`class${item.abc_class}`]}`}>
                      {item.abc_class}
                    </span>
                  </td>
                  <td className={styles.number}>
                    {formatNumber(Number(item.shipped_quantity))} {item.unit_of_measure}
                  </td>
                  <td className={styles.number}>
                    {(Number(item.share) * 100).toFixed(1)}%
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </Card>
  );
}
