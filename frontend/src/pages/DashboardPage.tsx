import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Activity,
  ArrowDownToLine,
  ArrowRight,
  Clock,
  FileCheck2,
  PackageCheck,
  PhoneOff,
  RefreshCw,
} from 'lucide-react';
import { Link } from 'react-router-dom';
import { getDashboard } from '../api/warehouse';
import { useAuth } from '../auth/AuthContext';
import { Button } from '../components/Button';
import { NoWarehouseState } from '../components/NoWarehouseState';
import { RackFillChart, RackFillLegend } from '../components/RackFillChart';
import { StatCard, StatGrid } from '../components/StatCard';
import { TurnoverReport } from '../components/TurnoverReport';
import { Card, LoadingState, PageHeader, ProgressBar } from '../components/ui';
import { useCurrentWarehouse } from '../hooks/useCurrentWarehouse';
import { useWarehouseName } from '../hooks/useWarehouse';
import { cx } from '../lib/cx';
import { formatNumber, formatOperationTime, formatTime, plural } from '../lib/format';
import styles from './DashboardPage.module.css';

const OPERATION_TYPE_LABELS: Record<string, string> = {
  putaway: 'Прийом',
  picking: 'Відбір',
  outbound_order: 'Відвантаження',
  task_step: 'Завдання',
};

function operationTypeLabel(type?: string | null): string {
  return (type && OPERATION_TYPE_LABELS[type]) || 'Операція';
}

function OperationIcon({ type }: { type?: string | null }) {
  if (type === 'putaway') {
    return (
      <span className={cx(styles.opIcon, styles.opPutaway)} aria-hidden>
        <ArrowDownToLine size={15} />
      </span>
    );
  }
  if (type === 'picking') {
    return (
      <span className={cx(styles.opIcon, styles.opPicking)} aria-hidden>
        <PackageCheck size={15} />
      </span>
    );
  }
  if (type === 'outbound_order') {
    return (
      <span className={cx(styles.opIcon, styles.opOutbound)} aria-hidden>
        <FileCheck2 size={15} />
      </span>
    );
  }
  return (
    <span className={cx(styles.opIcon, styles.opDefault)} aria-hidden>
      <Activity size={15} />
    </span>
  );
}

export function DashboardPage() {
  const { can } = useAuth();
  const warehouseId = useCurrentWarehouse();
  const warehouseName = useWarehouseName();
  const queryClient = useQueryClient();
  const displayWarehouseName = /склад/i.test(warehouseName ?? '')
    ? warehouseName
    : `Склад ${warehouseName}`;

  const query = useQuery({
    queryKey: ['dashboard', warehouseId],
    enabled: warehouseId !== null,
    queryFn: () => {
      if (warehouseId === null) {
        throw new Error('Склад не призначено');
      }
      return getDashboard(warehouseId);
    },
  });

  if (warehouseId === null) {
    return <NoWarehouseState />;
  }

  const data = query.data;
  const allOpsPath = can('audit_log_read') ? '/logs' : can('orders_manage') ? '/orders' : null;
  const racksWithStock = data ? data.rack_fill.filter((rack) => rack.shelves_used > 0).length : 0;

  const subtitle = query.isError
    ? `${displayWarehouseName} · дані не оновлено`
    : data
      ? `${displayWarehouseName} · ${data.racks_count === 0 ? 'новий склад · ' : ''}оновлено ${formatTime(data.updated_at)}`
      : displayWarehouseName;

  const handleRefresh = () => {
    void query.refetch();
    void queryClient.invalidateQueries({ queryKey: ['turnover-abc', warehouseId] });
  };

  return (
    <>
      <PageHeader
        title="Головна"
        subtitle={subtitle}
        actions={
          !query.isError ? (
            <div className={styles.headerActions}>
              <button type="button" className={styles.refreshBtn} onClick={handleRefresh} disabled={query.isFetching}>
                <RefreshCw size={15} className={cx(query.isFetching && 'spin')} aria-hidden />
                Оновити
              </button>
            </div>
          ) : undefined
        }
      />

      {query.isPending && <LoadingState />}

      {query.isError && (
        <div className={styles.errorWrap} role="alert">
          <div className={styles.errorCard}>
            <span className={styles.errorIcon} aria-hidden>
              <PhoneOff size={24} />
            </span>
            <h2 className={styles.errorTitle}>Не вдалося завантажити дашборд</h2>
            <p className={styles.errorMessage}>
              Сервер не відповів на запит даних складу {displayWarehouseName}. Перевірте з&apos;єднання з мережею та
              спробуйте ще раз. Якщо помилка повторюється, зверніться до адміністратора.
            </p>
            <Button onClick={handleRefresh} className={styles.errorRetry}>
              Повторити
            </Button>
          </div>
        </div>
      )}

      {data && (
        <>
          <StatGrid>
            <StatCard
              label="Стелажів"
              value={String(data.racks_count)}
              caption={
                data.racks_count === 0
                  ? 'мапу складу ще не створено'
                  : `на ${data.zones_count} ${plural(data.zones_count, ['зоні', 'зонах', 'зонах'])} складу`
              }
            />
            <StatCard
              label="Завантаженість об'єму"
              value={`${formatNumber(Math.round(data.fill_percent))} %`}
              caption={`${formatNumber(Math.round(data.used_volume_m3))} з ${formatNumber(
                Math.round(data.total_volume_m3),
              )} м³`}
            >
              <ProgressBar percent={data.fill_percent} fullWidth />
            </StatCard>
            <StatCard
              label="Операцій за день"
              value={String(data.operations_today)}
              caption={
                data.operations_today === 0
                  ? 'сьогодні операцій ще не було'
                  : `прийнято ${data.operations_received} · відібрано ${data.operations_picked} · накладних ${data.operations_orders}`
              }
            />
            <StatCard
              label="Активні завдання"
              value={String(data.active_tasks)}
              caption={
                data.active_tasks === 0
                  ? 'немає завдань'
                  : `${data.tasks_queued} у черзі · ${data.tasks_in_progress} в роботі`
              }
            />
          </StatGrid>

          <div className={styles.row}>
            <Card
              title="Індикатори стелажів, % заповненості"
              subtitle={
                data.rack_fill.length > 0
                  ? `${racksWithStock} з ${data.rack_fill.length} стелажів мають залишки`
                  : undefined
              }
              className={styles.chart}
              headerRight={data.rack_fill.length > 0 ? <RackFillLegend /> : undefined}
            >
              <RackFillChart data={data.rack_fill} />
            </Card>

            <Card
              title="Останні операції"
              className={styles.operations}
              headerRight={
                allOpsPath ? (
                  <Link to={allOpsPath} className={styles.allOpsLink}>
                    Усі операції
                    <ArrowRight size={14} aria-hidden />
                  </Link>
                ) : undefined
              }
            >
              {data.recent_operations.length === 0 ? (
                <div className={styles.emptyOps}>
                  <span className={styles.emptyOpsIcon} aria-hidden>
                    <Clock size={20} />
                  </span>
                  <p className={styles.emptyOpsTitle}>Операцій сьогодні ще не було</p>
                  <p className={styles.emptyOpsHint}>
                    Тут з&apos;являться прийоми, відвантаження та переміщення.
                  </p>
                </div>
              ) : (
                <ul className={styles.operationList}>
                  {data.recent_operations.map((op) => (
                    <li key={op.log_id} className={styles.operationItem}>
                      <OperationIcon type={op.operation_type} />
                      <div className={styles.operationBody}>
                        <span className={styles.operationText}>{op.action}</span>
                        <span className={styles.operationTime}>
                          {[
                            operationTypeLabel(op.operation_type),
                            op.user_name,
                            formatOperationTime(op.timestamp),
                          ]
                            .filter(Boolean)
                            .join(' · ')}
                        </span>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          </div>

          <TurnoverReport warehouseId={warehouseId} />
        </>
      )}
    </>
  );
}
