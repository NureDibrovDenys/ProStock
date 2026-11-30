import { QRCodeSVG } from 'qrcode.react';
import { Printer } from 'lucide-react';
import { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { Button } from '../Button';
import styles from './LabelPrint.module.css';

export type LabelData = {
  /** Значення, яке кодує QR (наприклад, LPN-0000025 або QR полиці). */
  code: string;
  /** Великий підпис під QR - код людиною. */
  title: string;
  /** Додаткові рядки: склад, стелаж, товар, кількість. */
  lines?: string[];
};

/** Друкарська етикетка: QR + код і підписи. */
export function QrLabel({ label }: { label: LabelData }) {
  return (
    <div className={styles.label}>
      <QRCodeSVG value={label.code} size={104} level="M" includeMargin={false} />
      <div className={styles.caption}>
        <span className={styles.code}>{label.title}</span>
        {label.lines?.map((line) => (
          <span key={line} className={styles.line}>
            {line}
          </span>
        ))}
      </div>
    </div>
  );
}

type PrintLabelsProps = {
  labels: LabelData[];
  buttonLabel?: string;
  disabled?: boolean;
};

/**
 * Друк етикеток: рендерить аркуш у портал `#print-root` і викликає
 * системний друк. Під час друку видно лише етикетки (див. LabelPrint.module.css).
 */
export function PrintLabelsButton({ labels, buttonLabel = 'Друкувати етикетки', disabled }: PrintLabelsProps) {
  const [printing, setPrinting] = useState(false);

  useEffect(() => {
    if (!printing) return;
    const root = document.getElementById('print-root');
    if (!root) {
      setPrinting(false);
      return;
    }
    const finish = () => setPrinting(false);
    window.addEventListener('afterprint', finish, { once: true });
    const timer = window.setTimeout(() => window.print(), 50);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener('afterprint', finish);
    };
  }, [printing]);

  return (
    <>
      <Button variant="secondary" onClick={() => setPrinting(true)} disabled={disabled || labels.length === 0}>
        <Printer size={16} aria-hidden /> {buttonLabel}
      </Button>
      {printing &&
        createPortal(
          <div className={styles.sheet}>
            {labels.map((label) => (
              <QrLabel key={label.code} label={label} />
            ))}
          </div>,
          document.getElementById('print-root') as HTMLElement,
        )}
    </>
  );
}
