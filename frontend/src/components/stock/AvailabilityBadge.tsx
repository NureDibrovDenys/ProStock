import { Check, CircleDashed, Contrast } from 'lucide-react';
import type { StockAvailability } from '../../api/types';
import { cx } from '../../lib/cx';
import { AVAILABILITY_LABELS } from '../../lib/stock';
import styles from './AvailabilityBadge.module.css';

const ICONS = {
  in_stock: Check,
  low: Contrast,
  out_of_stock: CircleDashed,
} as const;

export function AvailabilityBadge({ status }: { status: StockAvailability }) {
  const Icon = ICONS[status];
  return (
    <span className={cx(styles.badge, styles[status])}>
      <Icon size={12} aria-hidden />
      {AVAILABILITY_LABELS[status]}
    </span>
  );
}
