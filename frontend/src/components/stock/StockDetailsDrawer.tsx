import { useQuery } from '@tanstack/react-query';
import { TriangleAlert, X } from 'lucide-react';
import { QRCodeSVG } from 'qrcode.react';
import { useId } from 'react';
import { getStockItem } from '../../api/stock';
import type { StockItem, StockReservation } from '../../api/types';
import { plural } from '../../lib/format';
import { formatQuantity, isBelowMin, stockAvailability, unitLabel } from '../../lib/stock';
import { Button } from '../Button';
import { Drawer } from '../Drawer';
import { shelfLocation } from '../labels/labelData';
import { ErrorState, LoadingState } from '../ui';
import { AvailabilityBadge } from './AvailabilityBadge';
import styles from './StockDetailsDrawer.module.css';

type Props = {
  /** Рядок зі списку - шапку показуємо одразу, поки довантажуються полиці й резерви. */
  item: StockItem;
  warehouseId: number;
  onClose: () => void;
};

function reservedCaption(reservations: StockReservation[] | undefined, reserved: number): string {
  if (reserved === 0) return 'резерву немає';
  if (!reservations || reservations.length === 0) return 'під вихідні накладні';
  if (reservations.length === 1) return `під ${reservations[0].invoice_number}`;
  return `під ${reservations.length} ${plural(reservations.length, ['накладну', 'накладні', 'накладних'])}`;
}

export function StockDetailsDrawer({ item: listItem, warehouseId, onClose }: Props) {
  const titleId = useId();
  const detailsQuery = useQuery({
    queryKey: ['stock', 'item', warehouseId, listItem.product_id],
    queryFn: () => getStockItem(listItem.product_id, warehouseId),
  });

  const details = detailsQuery.data;
  // Деталі свіжіші за рядок списку - коли прийшли, беремо цифри з них
  const item = details ?? listItem;
  const unit = unitLabel(item.unit_of_measure);
  const reserved = Number(item.reserved);
  const shelvesCount = details ? new Set(details.placements.map((p) => p.shelf_id)).size : item.shelves.length;
  const belowMin = isBelowMin(item);

  const meta = [item.sku_code, item.category_name, `од. виміру: ${unit}`].filter(Boolean).join(' · ');

  return (
    <Drawer
      labelledBy={titleId}
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" to={`/products?search=${encodeURIComponent(item.sku_code)}`}>
            Відкрити картку товару
          </Button>
          <Button onClick={onClose}>Закрити</Button>
        </>
      }
    >
      <header className={styles.header}>
        <div className={styles.heading}>
          <h2 id={titleId} className={styles.title}>
            {item.product_name}
          </h2>
          <p className={styles.meta}>{meta}</p>
          <AvailabilityBadge status={stockAvailability(item)} />
        </div>
        <figure className={styles.qr}>
          <QRCodeSVG value={item.sku_code} level="M" marginSize={0} size={68} title={item.sku_code} />
          <figcaption>QR товару</figcaption>
        </figure>
        <button type="button" className={styles.close} onClick={onClose} aria-label="Закрити панель">
          <X size={16} aria-hidden />
        </button>
      </header>

      <div className={styles.stats}>
        <div className={styles.stat}>
          <span className={styles.statLabel}>Фактично</span>
          <span className={styles.statValue}>{formatQuantity(item.on_hand)}</span>
          <span className={styles.statCaption}>
            {unit} на {shelvesCount} {plural(shelvesCount, ['полиці', 'полицях', 'полицях'])}
          </span>
        </div>
        <div className={styles.stat}>
          <span className={styles.statLabel}>Резерв</span>
          <span className={styles.statValue}>{formatQuantity(item.reserved)}</span>
          <span className={styles.statCaption}>{reservedCaption(details?.reservations, reserved)}</span>
        </div>
        <div className={styles.stat}>
          <span className={styles.statLabel}>Доступно</span>
          <span className={styles.statValue}>{formatQuantity(item.available)}</span>
          <span className={styles.statCaption}>можна відвантажити</span>
        </div>
      </div>

      {belowMin && (
        <div className={styles.alert} role="status">
          <TriangleAlert size={18} aria-hidden />
          <span>
            Доступно {formatQuantity(item.available)} {unit} - нижче мінімального залишку{' '}
            {formatQuantity(item.min_stock_level)} {unit}. Варто запланувати поповнення.
          </span>
        </div>
      )}

      {details?.reservations.map((reservation) => (
        <div key={reservation.outbound_order_id} className={styles.alert} role="status">
          <TriangleAlert size={18} aria-hidden />
          <span>
            {formatQuantity(reservation.quantity)} {unit} зарезервовано вихідною накладною{' '}
            {reservation.invoice_number}
          </span>
        </div>
      ))}

      <h3 className={styles.sectionTitle}>Розміщення на полицях</h3>
      {detailsQuery.isPending && <LoadingState label="Завантаження розміщення…" />}
      {detailsQuery.isError && <ErrorState error={detailsQuery.error} onRetry={() => detailsQuery.refetch()} />}
      {details && details.placements.length === 0 && <p className={styles.muted}>Товар зараз не лежить на полицях.</p>}
      {details && details.placements.length > 0 && (
        <table className={styles.table}>
          <thead>
            <tr>
              <th scope="col">Партія</th>
              <th scope="col">Полиця</th>
              <th scope="col">LPN</th>
              <th scope="col">Факт.</th>
              <th scope="col">Резерв</th>
              <th scope="col">Дост.</th>
            </tr>
          </thead>
          <tbody>
            {details.placements.map((placement, index) => (
              <tr key={`${placement.shelf_id}-${placement.lpn ?? index}`}>
                <td>{placement.batch ?? '-'}</td>
                <td>{shelfLocation(placement.rack_code, placement.shelf_code)}</td>
                <td className={styles.lpn}>{placement.lpn ?? '-'}</td>
                <td>{formatQuantity(placement.on_hand)}</td>
                <td>{formatQuantity(placement.reserved)}</td>
                <td>{formatQuantity(placement.available)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Drawer>
  );
}
