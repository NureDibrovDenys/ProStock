import { Printer } from 'lucide-react';
import { useState } from 'react';
import { Button } from './Button';
import { LabelPrinter } from './labels/LabelPrinter';
import type { LabelData } from './labels/labelData';
import { QrLabel } from './labels/QrLabel';
import { Modal } from './Modal';
import styles from './ShelfQrModal.module.css';

export type LpnQrTarget = {
  qr: string;
  productName: string;
  skuCode: string;
  /** Кількість у коробці, вже відформатована. */
  quantity: string | null;
  /** Розташування полиці для підпису, напр. «R-1 · 2». */
  location: string;
  /** Наш номер прихідної накладної (ПН-…), якщо відомий. */
  orderNumber: string | null;
};

type Props = {
  lpn: LpnQrTarget;
  onClose: () => void;
};

/**
 * QR коробки з панелі полиці: щоб комірник міг відсканувати LPN прямо з монітора
 * або передрукувати пошкоджену етикетку, не шукаючи прихідну накладну.
 * Етикетка така сама, як у блоці «LPN-коди» накладної.
 */
export function LpnQrModal({ lpn, onClose }: Props) {
  const [printing, setPrinting] = useState(false);
  const lines = [lpn.skuCode];
  if (lpn.quantity !== null) lines.push(`К-сть: ${lpn.quantity}`);
  lines.push(`Полиця ${lpn.location}`);
  if (lpn.orderNumber) lines.push(lpn.orderNumber);
  const label: LabelData = { qr: lpn.qr, kind: 'LPN', title: lpn.productName, lines };

  return (
    <Modal
      title={`QR контейнера ${lpn.qr}`}
      subtitle={lpn.productName}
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
      <p className={styles.hint}>
        Етикетка 58×40 мм. Комірник сканує цей QR на кроці відбору або розміщення, щоб підтвердити коробку.
      </p>

      {printing && <LabelPrinter labels={[label]} onDone={() => setPrinting(false)} />}
    </Modal>
  );
}
