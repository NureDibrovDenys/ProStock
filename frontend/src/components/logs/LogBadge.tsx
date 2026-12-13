import {
  ArrowDown,
  ArrowUp,
  Check,
  ClipboardList,
  KeyRound,
  ListChecks,
  Lock,
  LogIn,
  Map as MapIcon,
  Pencil,
  Plus,
  Scale,
  Trash2,
  TriangleAlert,
  Upload,
  X,
  type LucideIcon,
} from 'lucide-react';
import type { AuditEventType, MovementKind, StockMovementType } from '../../api/logs';
import { cx } from '../../lib/cx';
import {
  EVENT_TONES,
  MOVEMENT_KIND_TONES,
  eventLabel,
  movementKind,
  movementLabel,
  type EventTone,
} from '../../lib/logs';
import styles from './LogBadge.module.css';

const EVENT_ICONS: Record<AuditEventType, LucideIcon> = {
  login_success: LogIn,
  login_failed: TriangleAlert,
  account_blocked: Lock,
  password_changed: KeyRound,
  user_created: Plus,
  user_updated: Pencil,
  user_deleted: Trash2,
  product_created: Plus,
  product_updated: Pencil,
  product_deleted: Trash2,
  products_imported: Upload,
  order_posted: Check,
  order_cancelled: X,
  task_step_completed: ListChecks,
  warehouse_created: Plus,
  warehouse_updated: Pencil,
  warehouse_deleted: Trash2,
  topology_updated: MapIcon,
  task_created: ClipboardList,
  stock_adjusted: Scale,
};

const MOVEMENT_ICONS: Record<MovementKind, LucideIcon> = {
  putaway: ArrowDown,
  picking: ArrowUp,
  correction: Pencil,
};

function Badge({ tone, icon: Icon, label }: { tone: EventTone; icon?: LucideIcon; label: string }) {
  return (
    <span className={cx(styles.badge, styles[tone])}>
      {Icon && <Icon size={12} aria-hidden />}
      {label}
    </span>
  );
}

export function EventBadge({ action }: { action: AuditEventType }) {
  return <Badge tone={EVENT_TONES[action] ?? 'neutral'} icon={EVENT_ICONS[action]} label={eventLabel(action)} />;
}

export function MovementBadge({ type }: { type: StockMovementType }) {
  const kind = movementKind(type);
  return (
    <Badge
      tone={kind ? MOVEMENT_KIND_TONES[kind] : 'neutral'}
      icon={kind ? MOVEMENT_ICONS[kind] : undefined}
      label={movementLabel(type)}
    />
  );
}
