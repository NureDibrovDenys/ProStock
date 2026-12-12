import type { AuditLogRow } from '../../api/logs';
import type { RoleName } from '../../api/types';
import { ROLE_LABELS } from '../../api/users';
import { subjectEmail } from '../../lib/logs';
import { Avatar } from '../ui';
import styles from './LogUser.module.css';

type Props = {
  row: AuditLogRow;
  /** Роль за user_id зі списку користувачів: у записі журналу ролі немає. */
  roleOf: (userId: number) => RoleName | undefined;
};

/** Хто виконав дію: аватар, імʼя і роль; для невідомого облікового запису - «?» та email спроби. */
export function LogUser({ row, roleOf }: Props) {
  const user = row.user;
  if (!user) {
    return (
      <span className={styles.wrap}>
        <span className={styles.unknown} aria-hidden>
          ?
        </span>
        <span className={styles.text}>
          <span className={styles.name}>{subjectEmail(row) ?? 'невідомий'}</span>
          <span className={styles.role}>обліковий запис</span>
        </span>
      </span>
    );
  }

  const fullName = `${user.first_name} ${user.last_name}`.trim();
  const role = roleOf(user.user_id);
  return (
    <span className={styles.wrap}>
      <Avatar firstName={user.first_name} lastName={user.last_name} size="sm" />
      <span className={styles.text}>
        <span className={styles.name}>{fullName || user.user_email}</span>
        <span className={styles.role}>{role ? ROLE_LABELS[role].toLowerCase() : user.user_email}</span>
      </span>
    </span>
  );
}
