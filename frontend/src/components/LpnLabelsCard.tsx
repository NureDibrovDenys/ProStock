import { useQuery } from '@tanstack/react-query';
import { QrCode } from 'lucide-react';
import { getInboundOrderLpnContainers } from '../api/orders';
import { PrintLabelsButton, QrLabel, type LabelData } from './labels/LabelPrint';
import styles from './LpnLabelsCard.module.css';

/** Етикетки LPN, створені під час проведення прихідної накладної. */
export function LpnLabelsCard({ orderId }: { orderId: number }) {
  const labelsQuery = useQuery({
    queryKey: ['lpn-labels', orderId],
    queryFn: () => getInboundOrderLpnContainers(orderId),
  });

  const containers = labelsQuery.data ?? [];
  const labels: LabelData[] = containers.map((container) => ({
    code: container.qr,
    title: container.qr,
    lines: [
      container.rack_code && container.shelf_code
        ? `Полиця: ${container.rack_code} · ${container.shelf_code}`
        : 'Полицю не призначено',
      container.quantity ? `Кількість: ${container.quantity} од.` : '',
    ].filter(Boolean),
  }));

  return (
    <section className={styles.card} aria-label="Етикетки LPN">
      <div className={styles.header}>
        <h2 className={styles.title}>
          <QrCode size={16} aria-hidden /> Етикетки LPN
        </h2>
        {containers.length > 0 && (
          <PrintLabelsButton labels={labels} buttonLabel={`Друкувати ${containers.length} етикеток`} />
        )}
      </div>

      {labelsQuery.isPending && <p className={styles.muted}>Завантаження етикеток…</p>}
      {labelsQuery.isError && <p className={styles.muted}>Не вдалося завантажити етикетки.</p>}

      {labelsQuery.data && containers.length === 0 && (
        <p className={styles.muted}>
          Етикетки з'являться після проведення накладної: кожне розміщення отримує власний LPN-код.
        </p>
      )}

      {containers.length > 0 && (
        <>
          <p className={styles.muted}>
            Контейнерів: {containers.length}. Кожен QR унікальний і прив'язаний до полиці.
          </p>
          <div className={styles.preview}>
            {labels.slice(0, 4).map((label) => (
              <QrLabel key={label.code} label={label} />
            ))}
          </div>
        </>
      )}
    </section>
  );
}
