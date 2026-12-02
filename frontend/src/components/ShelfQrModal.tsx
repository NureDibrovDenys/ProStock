import { Printer } from 'lucide-react';
import { useState } from 'react';
import { Button } from './Button';
import { LabelPrinter } from './labels/LabelPrinter';
import { shelfLabel } from './labels/labelData';
import { QrLabel } from './labels/QrLabel';
import { Modal } from './Modal';
import styles from './ShelfQrModal.module.css';

export type ShelfQrTarget = {
  shelfId: number;
  shelfCode: string;
  rackCode: string;
  qr: string;
};

type Props = {
  shelf: ShelfQrTarget;
  onClose: () => void;
};

/** QR полиці: збільшений попередній перегляд етикетки і друк. */
export function ShelfQrModal({ shelf, onClose }: Props) {
  const [printing, setPrinting] = useState(false);
  const label = shelfLabel({ qr: shelf.qr, shelf_code: shelf.shelfCode }, shelf.rackCode);

  return (
    <Modal
      title={`QR полиці ${shelf.shelfCode}`}
      subtitle={`Стелаж ${shelf.rackCode}`}
      size="sm"
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Закрити
          </Button>
          <Button onClick={() => setPrinting(true)} disabled={printing}>
            <Printer size={18} aria-hidden /> Друкувати етикетку
          </Button>
        </>
      }
    >
      <div className={styles.preview}>
        <QrLabel label={label} className={styles.label} />
      </div>
      <p className={styles.hint}>Етикетка 58×40 мм. Комірник сканує QR, щоб підтвердити полицю під час розміщення.</p>

      {printing && <LabelPrinter labels={[label]} onDone={() => setPrinting(false)} />}
    </Modal>
  );
}
