import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ApiError } from '../api/client';
import { getAuditLogs, getStockMovements } from '../api/logs';
import { Button } from '../components/Button';
import { Card, ErrorState, LoadingState, PageHeader } from '../components/ui';
import styles from './LogsPage.module.css';

type Tab = 'audit' | 'movements';

const TABS: { key: Tab; label: string }[] = [
  { key: 'audit', label: 'Системні логи' },
  { key: 'movements', label: 'Історія руху товарів' },
];

const PAGE_SIZE = 25;

const formatMoment = (value: string) => {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? value
    : date.toLocaleString('uk-UA', {
        day: '2-digit',
        month: '2-digit',
        year: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
      });
};

/** Чи API журналів ще не існує (404) - тоді показуємо пояснення, не помилку. */
const isNotReady = (error: unknown) =>
  error instanceof ApiError && (error.status === 404 || error.status === 501);

export function LogsPage() {
  const [tab, setTab] = useState<Tab>('audit');
  const [page, setPage] = useState(1);
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const [term, setTerm] = useState('');

  const filters = {
    date_from: from || undefined,
    date_to: to || undefined,
    page,
    page_size: PAGE_SIZE,
  };

  const auditQuery = useQuery({
    queryKey: ['logs', 'audit', filters, term],
    queryFn: () =>
      getAuditLogs({
        ...filters,
        action: term || undefined,
        entity_type: term || undefined,
      }),
    retry: false,
    enabled: tab === 'audit',
  });
  const movementQuery = useQuery({
    queryKey: ['logs', 'movements', filters, term],
    queryFn: () =>
      getStockMovements({
        ...filters,
        lpn_qr: term || undefined,
        shelf_code: term || undefined,
      }),
    retry: false,
    enabled: tab === 'movements',
  });

  const query = tab === 'audit' ? auditQuery : movementQuery;
  const isAudit = tab === 'audit';
  const notReady = query.isError && isNotReady(query.error);
  const total = query.data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  return (
    <>
      <PageHeader
        title="Журнал"
        subtitle="Системні логи та історія руху товарів"
      />

      <Card>
        <div className={styles.tabs} role="tablist" aria-label="Розділи журналу">
          {TABS.map((item) => (
            <button
              key={item.key}
              type="button"
              role="tab"
              aria-selected={tab === item.key}
              className={tab === item.key ? styles.tabActive : styles.tab}
              onClick={() => {
                setTab(item.key);
                setPage(1);
              }}
            >
              {item.label}
            </button>
          ))}
        </div>

        <div className={styles.filters}>
          <label className={styles.field}>
            <span>Від</span>
            <input
              type="date"
              value={from}
              onChange={(event) => {
                setFrom(event.target.value);
                setPage(1);
              }}
            />
          </label>
          <label className={styles.field}>
            <span>До</span>
            <input
              type="date"
              value={to}
              onChange={(event) => {
                setTo(event.target.value);
                setPage(1);
              }}
            />
          </label>
          <label className={styles.field}>
            <span>{tab === 'audit' ? 'Дія / тип події / обʼєкт' : 'LPN або полиця'}</span>
            <input
              type="search"
              value={term}
              placeholder={tab === 'audit' ? 'напр., login, product' : 'напр., LPN-0000005'}
              onChange={(event) => {
                setTerm(event.target.value);
                setPage(1);
              }}
            />
          </label>
          <Button variant="secondary" onClick={() => query.refetch()}>
            Оновити
          </Button>
        </div>

        {query.isPending && <LoadingState label="Завантажуємо журнал…" />}
        {query.isError && !notReady && (
          <ErrorState error={query.error} onRetry={() => query.refetch()} />
        )}
        {notReady && (
          <p className={styles.notice}>
            API журналів ще не підключено до бекенду. Сторінка, фільтри та
            пагінація готові - дані зʼявляться, щойно ендпоінт
            {tab === 'audit' ? ' /logs' : ' /stock/movements'} буде в main.
          </p>
        )}

        {query.data && query.data.items.length === 0 && (
          <p className={styles.muted}>Записів немає - змініть період або фільтр.</p>
        )}

        {auditQuery.data && auditQuery.data.items.length > 0 && isAudit && (
          <div className={styles.tableWrap}>
            <table className={styles.table}>
              <thead>
                <tr>
                  <th scope="col">Час</th>
                  <th scope="col">Користувач</th>
                  <th scope="col">Дія</th>
                  <th scope="col">Обʼєкт</th>
                  <th scope="col">Деталі</th>
                </tr>
              </thead>
              <tbody>
                {auditQuery.data.items.map((row) => (
                  <tr key={row.log_id}>
                    <td className={styles.mono}>{formatMoment(row.timestamp)}</td>
                    <td>{row.user_name}</td>
                    <td>{row.action}</td>
                    <td>
                      {row.entity_type}
                      {row.entity_id !== null ? ` #${row.entity_id}` : ''}
                    </td>
                    <td className={styles.muted}>{row.details ?? '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {movementQuery.data && movementQuery.data.items.length > 0 && !isAudit && (
          <div className={styles.tableWrap}>
            <table className={styles.table}>
              <thead>
                <tr>
                  <th scope="col">Час</th>
                  <th scope="col">Товар</th>
                  <th scope="col">LPN</th>
                  <th scope="col">Полиця</th>
                  <th scope="col">Тип</th>
                  <th scope="col" className={styles.number}>Кількість</th>
                </tr>
              </thead>
              <tbody>
                {movementQuery.data.items.map((row) => (
                  <tr key={row.movement_id}>
                    <td className={styles.mono}>{formatMoment(row.timestamp)}</td>
                    <td>
                      <span className={styles.mono}>{row.sku_code}</span> {row.product_name}
                    </td>
                    <td className={styles.mono}>{row.lpn_qr ?? '—'}</td>
                    <td className={styles.mono}>{row.shelf_code ?? '—'}</td>
                    <td>{row.movement_type}</td>
                    <td className={styles.number}>{row.quantity}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {query.data && total > PAGE_SIZE && (
          <div className={styles.pager}>
            <Button
              variant="secondary"
              disabled={page <= 1}
              onClick={() => setPage((value) => Math.max(1, value - 1))}
            >
              Назад
            </Button>
            <span className={styles.muted}>
              Сторінка {page} з {pages}
            </span>
            <Button
              variant="secondary"
              disabled={page >= pages}
              onClick={() => setPage((value) => value + 1)}
            >
              Далі
            </Button>
          </div>
        )}
      </Card>
    </>
  );
}
