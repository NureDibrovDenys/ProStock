import { Modal } from './Modal';
import { PrintLabelsButton, QrLabel } from './labels/LabelPrint';
import styles from './ShelfQrModal.module.css';

export type ShelfQrTarget = {
  shelfId: number;
  shelfCode: string;
  rackCode: string;
  qr: string;
};

type Props = {
  shelf: ShelfQrTarget;
  warehouseName?: string;
  onClose: () => void;
};

/** QR полиці як зображення + друк етикетки. */
export function ShelfQrModal({ shelf, warehouseName, onClose }: Props) {
  const label = {
    code: shelf.qr,
    title: shelf.rackCode ? `${shelf.rackCode} · ${shelf.shelfCode}` : shelf.shelfCode,
    lines: [warehouseName ? `Склад: ${warehouseName}` : 'Полиця складу', `QR: ${shelf.qr}`].filter(Boolean),
  };

  return (
    <Modal
      title={`QR полиці ${shelf.shelfCode}`}
      subtitle="Етикетку можна надрукувати та наклеїти на полицю"
      size="sm"
      onClose={onClose}
      footer={
        <>
          <button type="button" className={styles.cancel} onClick={onClose}>
            Закрити
          </button>
          <PrintLabelsButton labels={[label]} buttonLabel="Друкувати етикетку" />
        </>
      }
    >
      <div className={styles.preview}>
        <QrLabel label={label} />
      </div>
    </Modal>
  );
}
