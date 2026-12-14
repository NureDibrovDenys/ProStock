import { useQuery } from '@tanstack/react-query';
import { Loader, Printer } from 'lucide-react';
import { QRCodeSVG } from 'qrcode.react';
import { useState } from 'react';
import { LPN_STATUS_LABELS, getInboundOrderLpnContainers, inboundNumber } from '../api/orders';
import { cx } from '../lib/cx';
import { formatNumber } from '../lib/format';
import { Button } from './Button';
import { LabelPrinter } from './labels/LabelPrinter';
import { lpnLabel, shelfLocation } from './labels/labelData';
import styles from './LpnLabelsCard.module.css';

/**
 * Блок «LPN-коди» на сторінці проведеної прихідної накладної: QR кожної коробки
 * і друк етикеток сіткою на A4.
 */
export function LpnLabelsCard({ orderId }: { orderId: number }) {
  const [printing, setPrinting] = useState(false);

  const query = useQuery({
    queryKey: ['inbound-orders', orderId, 'lpn-containers'],
    queryFn: () => getInboundOrderLpnContainers(orderId),
  });

  return (
    <section className={styles.card} aria-label="LPN-коди">
      <h2 className={styles.title}>LPN-коди</h2>
      <p className={styles.caption}>Етикетки для коробок, прийнятих на склад.</p>

      {query.isPending && (
        <p className={styles.muted}>
          <Loader size={14} className="spin" aria-hidden /> Завантаження…
        </p>
      )}

      {query.isError && (
        <p className={styles.muted}>
          Не вдалося завантажити LPN-коди.{' '}
          <button type="button" className={styles.retry} onClick={() => query.refetch()}>
            Повторити
          </button>
        </p>
      )}

      {query.isSuccess && query.data.length === 0 && (
        <p className={styles.muted}>
          Етикетки з'являться після проведення накладної: кожне розміщення отримує власний LPN-код.
        </p>
      )}

      {query.isSuccess && query.data.length > 0 && (
        <>
          <ul className={styles.grid}>
            {query.data.map((lpn) => (
              <li
                key={lpn.lpn_container_id}
                className={styles.tile}
                title={[
                  lpn.product_name,
                  lpn.quantity !== null ? formatNumber(Number(lpn.quantity)) : null,
                  lpn.shelf_code ? `полиця ${shelfLocation(lpn.rack_code, lpn.shelf_code)}` : null,
                ]
                  .filter(Boolean)
                  .join(' · ')}
              >
                <QRCodeSVG value={lpn.qr} level="M" marginSize={0} className={styles.qr} />
                <span className={styles.code}>{lpn.qr}</span>
                <span className={cx(styles.status, styles[`status_${lpn.status}`])}>
                  {LPN_STATUS_LABELS[lpn.status]}
                </span>
              </li>
            ))}
          </ul>

          <Button variant="secondary" className={styles.print} onClick={() => setPrinting(true)} disabled={printing}>
            <Printer size={16} aria-hidden /> Друкувати етикетки ({query.data.length})
          </Button>

          {printing && (
            <LabelPrinter
              labels={query.data.map((lpn) => lpnLabel(lpn, inboundNumber(orderId)))}
              layout="sheet"
              onDone={() => setPrinting(false)}
            />
          )}
        </>
      )}
    </section>
  );
}
