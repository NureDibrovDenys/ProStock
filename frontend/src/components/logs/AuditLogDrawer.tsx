import { Check, ChevronRight, X } from 'lucide-react';
import { useId } from 'react';
import { AUDIT_ENTITY_LABELS, type AuditLogRow } from '../../api/logs';
import type { RoleName } from '../../api/types';
import {
  describeUserAgent,
  detailChanges,
  detailsSummary,
  eventLabel,
  isFailure,
  kyivDateTime,
  objectLabel,
  objectLink,
} from '../../lib/logs';
import { Button } from '../Button';
import { Drawer } from '../Drawer';
import { EventBadge } from './LogBadge';
import { LogUser } from './LogUser';
import styles from './AuditLogDrawer.module.css';

type Props = {
  row: AuditLogRow;
  roleOf: (userId: number) => RoleName | undefined;
  onClose: () => void;
};

/** «1,2 КБ» для згорнутого JSON. */
function sizeLabel(json: string): string {
  const bytes = new Blob([json]).size;
  return bytes < 1024 ? `${bytes} Б` : `${(bytes / 1024).toLocaleString('uk-UA', { maximumFractionDigits: 1 })} КБ`;
}

/** Панель «Деталі події» з макета: хто, звідки, над чим і що саме змінилось. */
export function AuditLogDrawer({ row, roleOf, onClose }: Props) {
  const titleId = useId();
  const failed = isFailure(row.action);
  const changes = detailChanges(row);
  const link = objectLink(row);
  const device = describeUserAgent(row.user_agent);
  const json = JSON.stringify(
    {
      audit_log_id: row.audit_log_id,
      action: row.action,
      entity_type: row.entity_type,
      entity_id: row.entity_id,
      details: row.details,
      ip_address: row.ip_address,
      user_agent: row.user_agent,
      created_at: row.created_at,
    },
    null,
    2,
  );

  return (
    <Drawer
      labelledBy={titleId}
      onClose={onClose}
      footer={
        <Button className={styles.closeWide} onClick={onClose}>
          Закрити
        </Button>
      }
    >
      <header className={styles.header}>
        <div className={styles.heading}>
          <EventBadge action={row.action} />
          <h2 id={titleId} className={styles.title}>
            {eventLabel(row.action)}
          </h2>
          <p className={styles.meta}>
            {kyivDateTime(row.created_at)} · подія #{row.audit_log_id}
          </p>
        </div>
        <button type="button" className={styles.close} onClick={onClose} aria-label="Закрити панель">
          <X size={16} aria-hidden />
        </button>
      </header>

      <dl className={styles.facts}>
        <dt>Користувач</dt>
        <dd>
          <LogUser row={row} roleOf={roleOf} />
        </dd>
        <dt>IP-адреса</dt>
        <dd>{row.ip_address ?? '—'}</dd>
        <dt>Пристрій / браузер</dt>
        <dd title={row.user_agent ?? undefined}>{device ?? '—'}</dd>
        <dt>Результат</dt>
        <dd>
          {failed ? (
            <span className={styles.failure}>
              <X size={14} aria-hidden /> помилка
            </span>
          ) : (
            <span className={styles.success}>
              <Check size={14} aria-hidden /> успіх
            </span>
          )}
        </dd>
      </dl>

      <section className={styles.object}>
        <div>
          <p className={styles.objectCaption}>Обʼєкт</p>
          <p className={styles.objectTitle}>{objectLabel(row)}</p>
          <p className={styles.objectMeta}>
            {row.entity_type ? AUDIT_ENTITY_LABELS[row.entity_type] : 'без обʼєкта'}
            {row.entity_id !== null ? ` · #${row.entity_id}` : ''} · {detailsSummary(row)}
          </p>
        </div>
        {link && (
          <Button variant="secondary" to={link} className={styles.objectButton}>
            Відкрити обʼєкт
          </Button>
        )}
      </section>

      {changes.length > 0 && (
        <section className={styles.changes}>
          <h3 className={styles.sectionTitle}>Зміни</h3>
          <table className={styles.table}>
            <thead>
              <tr>
                <th scope="col">Поле</th>
                <th scope="col">Було</th>
                <th scope="col">Стало</th>
              </tr>
            </thead>
            <tbody>
              {changes.map((change) => (
                <tr key={change.field}>
                  <td>{change.label}</td>
                  <td className={styles.before}>{change.before}</td>
                  <td className={styles.after}>{change.after}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}

      <details className={styles.json}>
        <summary>
          <ChevronRight size={16} className={styles.jsonChevron} aria-hidden />
          <span className={styles.jsonTitle}>Технічні дані (JSON)</span>
          <span className={styles.jsonSize}>згорнуто · {sizeLabel(json)}</span>
        </summary>
        <pre>{json}</pre>
      </details>
    </Drawer>
  );
}
