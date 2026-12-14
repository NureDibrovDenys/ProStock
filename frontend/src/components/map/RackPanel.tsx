import { useQuery, type UseQueryResult } from '@tanstack/react-query';
import { ExternalLink, History, QrCode, X } from 'lucide-react';
import { useState } from 'react';
import { Link } from 'react-router-dom';
import { LPN_STATUS_LABELS, PACKAGE_LABELS, inboundNumber } from '../../api/orders';
import type { PackageType, Shelf, ShelfStockItem } from '../../api/types';
import { getShelfContents } from '../../api/warehouse';
import { useAuth } from '../../auth/AuthContext';
import { cx } from '../../lib/cx';
import { plural } from '../../lib/format';
import { movementHistoryLink } from '../../lib/logs';
import { formatQuantity } from '../../lib/stock';
import { Button } from '../Button';
import { LpnQrModal, type LpnQrTarget } from '../LpnQrModal';
import { shelfLocation } from '../labels/labelData';
import { ErrorState, LoadingState, ProgressBar } from '../ui';
import styles from './RackPanel.module.css';

type Props = {
  warehouseId: number;
  rackCode: string;
  fillPercent: number | undefined;
  shelvesQuery: UseQueryResult<Shelf[]>;
  selectedShelfId: number | null;
  onSelectShelf: (shelfId: number) => void;
  onClose: () => void;
  /** Журнал руху доступний лише ролям з audit_log_read - без нього посилань не показуємо. */
  canSeeHistory: boolean;
};

const packageLabel = (value: string) => PACKAGE_LABELS[value as PackageType] ?? value;

/** Бічна панель мапи: полиці вибраного стелажа і вміст вибраної полиці. */
export function RackPanel({
  warehouseId,
  rackCode,
  fillPercent,
  shelvesQuery,
  selectedShelfId,
  onSelectShelf,
  onClose,
  canSeeHistory,
}: Props) {
  const shelves = shelvesQuery.data ?? [];
  const shelf = shelves.find((s) => s.shelf_id === selectedShelfId) ?? null;

  return (
    <section className={styles.panel} aria-label={`Стелаж ${rackCode}`}>
      <header className={styles.header}>
        <div>
          <h2 className={styles.title}>Стелаж {rackCode}</h2>
          <p className={styles.meta}>
            {shelvesQuery.isSuccess && `${shelves.length} ${plural(shelves.length, ['полиця', 'полиці', 'полиць'])} · `}
            {fillPercent !== undefined ? `заповнений на ${fillPercent}%` : 'немає даних про заповнення'}
          </p>
        </div>
        <button type="button" className={styles.close} onClick={onClose} aria-label="Закрити панель стелажа">
          <X size={16} aria-hidden />
        </button>
      </header>

      {shelvesQuery.isPending && <LoadingState label="Завантажуємо полиці…" />}
      {shelvesQuery.isError && <ErrorState error={shelvesQuery.error} onRetry={() => shelvesQuery.refetch()} />}

      {shelvesQuery.isSuccess &&
        (shelves.length === 0 ? (
          <p className={styles.muted}>У стелажа ще немає полиць.</p>
        ) : (
          <div className={styles.shelves} role="listbox" aria-label="Полиці стелажа">
            {shelves.map((s) => {
              const percent = Math.round(s.volume_fill_percent ?? 0);
              const selected = s.shelf_id === selectedShelfId;
              return (
                <button
                  key={s.shelf_id}
                  type="button"
                  role="option"
                  aria-selected={selected}
                  className={cx(
                    styles.shelf,
                    selected && styles.shelfSelected,
                    s.status === 'inactive' && styles.shelfInactive,
                  )}
                  onClick={() => onSelectShelf(s.shelf_id)}
                  title={s.status === 'inactive' ? 'Полиця не функціонує' : undefined}
                >
                  <span className={styles.shelfCode}>{s.shelf_code}</span>
                  <span className={styles.shelfFill}>{percent}%</span>
                </button>
              );
            })}
          </div>
        ))}

      {shelvesQuery.isSuccess && shelves.length > 0 && !shelf && (
        <p className={styles.muted}>Оберіть полицю - у списку або клацнувши її секцію на стелажі.</p>
      )}

      {shelf && (
        <ShelfContentsView
          key={shelf.shelf_id}
          warehouseId={warehouseId}
          rackCode={rackCode}
          shelf={shelf}
          canSeeHistory={canSeeHistory}
        />
      )}

      <Button variant="secondary" to={`/warehouse/racks/${encodeURIComponent(rackCode)}`} block>
        Відкрити сторінку стелажа
      </Button>
    </section>
  );
}

function ShelfContentsView({
  warehouseId,
  rackCode,
  shelf,
  canSeeHistory,
}: {
  warehouseId: number;
  rackCode: string;
  shelf: Shelf;
  canSeeHistory: boolean;
}) {
  const query = useQuery({
    queryKey: ['shelf-contents', warehouseId, rackCode, shelf.shelf_id],
    queryFn: () => getShelfContents(warehouseId, rackCode, shelf.shelf_id),
  });
  const location = shelfLocation(rackCode, shelf.shelf_code);
  const [qrLpn, setQrLpn] = useState<LpnQrTarget | null>(null);
  const items = query.data?.items ?? [];
  // Фактичний залишок - у items; тут лише контейнери, під які місце зарезервоване, але товару ще немає
  const pending = (query.data?.lpn_containers ?? []).filter((lpn) => lpn.status !== 'stored');
  const volumePercent = Math.round(shelf.volume_fill_percent ?? 0);
  const weightPercent = Math.round(shelf.weight_fill_percent ?? 0);

  return (
    <div className={styles.contents}>
      <div className={styles.contentsHeader}>
        <h3 className={styles.subtitle}>Полиця {location}</h3>
        {canSeeHistory && (
          <Link
            className={styles.historyLink}
            to={movementHistoryLink({ shelfId: shelf.shelf_id, shelfLabel: location })}
          >
            <History size={14} aria-hidden /> Історія полиці
          </Link>
        )}
      </div>

      {/* Об'єм і вага - різні межі: повна коробками полиця може бути легкою, тож показуємо обидві */}
      <div className={styles.fill}>
        <span className={styles.fillLabel}>Об'єм</span>
        <ProgressBar percent={volumePercent} />
        <span className={styles.fillText}>
          {volumePercent}% · {formatQuantity(shelf.used_volume_m3)} / {formatQuantity(shelf.volume_m3)} м³
        </span>
        <span className={styles.fillLabel}>Вага</span>
        <ProgressBar percent={weightPercent} />
        <span className={styles.fillText}>
          {weightPercent}% · {formatQuantity(shelf.used_weight_kg)} / {formatQuantity(shelf.max_weight)} кг
        </span>
      </div>
      {shelf.status === 'inactive' && (
        <p className={styles.warning}>Полиця не функціонує - нові товари на неї не розміщуються.</p>
      )}

      {query.isPending && <LoadingState label="Завантажуємо вміст…" />}
      {query.isError && <ErrorState error={query.error} onRetry={() => query.refetch()} />}

      {query.isSuccess && items.length === 0 && pending.length === 0 && <p className={styles.muted}>Полиця порожня.</p>}

      {items.length > 0 && (
        <ul className={styles.items} aria-label={`Товари на полиці ${location}`}>
          {items.map((item) => (
            <ShelfItem
              key={item.stock_item_id}
              item={item}
              canSeeHistory={canSeeHistory}
              onShowQr={() =>
                item.lpn_qr &&
                setQrLpn({
                  qr: item.lpn_qr,
                  productName: item.product_name,
                  skuCode: item.sku_code,
                  quantity: formatQuantity(item.quantity),
                  location,
                  orderNumber: item.inbound_order_id !== null ? inboundNumber(item.inbound_order_id) : null,
                })
              }
            />
          ))}
        </ul>
      )}

      {pending.length > 0 && (
        <div className={styles.pending}>
          <h4 className={styles.pendingTitle}>Очікують розміщення</h4>
          <ul className={styles.pendingList}>
            {pending.map((lpn) => (
              <li key={lpn.lpn_container_id} className={styles.pendingRow}>
                <span className={styles.code}>{lpn.qr}</span>
                <span className={styles.muted}>
                  {lpn.quantity !== null && `${formatQuantity(lpn.quantity)} · `}
                  {LPN_STATUS_LABELS[lpn.status]}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {qrLpn && <LpnQrModal lpn={qrLpn} onClose={() => setQrLpn(null)} />}
    </div>
  );
}

function ShelfItem({
  item,
  canSeeHistory,
  onShowQr,
}: {
  item: ShelfStockItem;
  canSeeHistory: boolean;
  onShowQr: () => void;
}) {
  // Партія - номер документа постачальника; поруч наш номер ПН-…, як у списку накладних
  const canOpenOrders = useAuth().can('orders_manage');
  // Значення партії й LPN ведуть до їхньої історії - так само, як клік по них у журналі
  const value = (text: string, link: string, title: string) =>
    canSeeHistory ? (
      <Link className={styles.code} to={link} title={title}>
        {text}
      </Link>
    ) : (
      <span className={styles.code}>{text}</span>
    );

  return (
    <li className={styles.item}>
      <div className={styles.itemHead}>
        <span className={styles.itemName}>{item.product_name}</span>
        <span className={styles.itemMeta}>
          <span className={styles.code}>{item.sku_code}</span> · {packageLabel(item.package_type)}
        </span>
      </div>
      <dl className={styles.facts}>
        <dt>Кількість</dt>
        <dd className={styles.quantity}>{formatQuantity(item.quantity)}</dd>
        <dt>Партія</dt>
        <dd>
          {item.batch ? value(item.batch, movementHistoryLink({ batch: item.batch }), 'Рух товарів цієї партії') : '—'}
          {item.inbound_order_id !== null && (
            <>
              {' · '}
              {canOpenOrders ? (
                <Link
                  className={styles.code}
                  to={`/orders/inbound/${item.inbound_order_id}/edit`}
                  title="Відкрити прихідну накладну"
                >
                  {inboundNumber(item.inbound_order_id)} <ExternalLink size={11} aria-hidden />
                </Link>
              ) : (
                <span className={styles.code}>{inboundNumber(item.inbound_order_id)}</span>
              )}
            </>
          )}
        </dd>
        <dt>LPN</dt>
        <dd>
          {item.lpn_qr ? (
            <>
              {value(item.lpn_qr, movementHistoryLink({ term: item.lpn_qr }), 'Увесь шлях цього контейнера')}
              <button
                type="button"
                className={styles.qrButton}
                onClick={onShowQr}
                title="Показати QR контейнера"
                aria-label={`Показати QR контейнера ${item.lpn_qr}`}
              >
                <QrCode size={14} aria-hidden />
              </button>
            </>
          ) : (
            '—'
          )}
        </dd>
      </dl>
      {canSeeHistory && (
        <Link className={styles.historyLink} to={movementHistoryLink({ term: item.sku_code })}>
          <History size={14} aria-hidden /> Історія руху товару
        </Link>
      )}
    </li>
  );
}
