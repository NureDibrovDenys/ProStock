import { ShieldAlert } from 'lucide-react';
import type { ReactNode } from 'react';
import { useAuth } from './AuthContext';
import type { Permission, RoleName } from '../api/types';
import { isAdminRole } from '../api/users';
import { Button } from '../components/Button';
import styles from './RequirePermission.module.css';

const DEFAULT_MESSAGE =
  'Ваша роль не має доступу до цього розділу. Зверніться до адміністратора, якщо потрібні додаткові права.';

/**
 * Обмежує доступ до сторінки за правом ролі.
 * Ховає навігацію окремо (NavBar), а тут - захищає прямий перехід за URL.
 * Якщо передано кілька прав, достатньо будь-якого з них.
 * `fallback` - власний екран відмови (за замовчуванням - загальний).
 */
export function RequirePermission({
  permission,
  fallback,
  children,
}: {
  permission: Permission | Permission[];
  fallback?: ReactNode;
  children: ReactNode;
}) {
  const { can } = useAuth();
  const allowed = (Array.isArray(permission) ? permission : [permission]).some(can);

  if (allowed) return <>{children}</>;
  return fallback === undefined ? <AccessDenied /> : <>{fallback}</>;
}

/** Сторінки лише для root / administrator (окремого права для них бекенд не віддає). */
export function RequireAdmin({ children }: { children: ReactNode }) {
  const { session } = useAuth();
  return isAdminRole(session?.user.role) ? <>{children}</> : <AccessDenied />;
}

/**
 * Доступ за переліком ролей - для розділів, на які бекенд не віддає окремого права.
 * `fallback` - власний екран відмови (за замовчуванням - загальний).
 */
export function RequireRole({
  roles,
  fallback,
  children,
}: {
  roles: RoleName[];
  fallback?: ReactNode;
  children: ReactNode;
}) {
  const { session } = useAuth();
  const role = session?.user.role;
  const allowed = role !== undefined && role !== 'guest' && roles.includes(role);

  if (allowed) return <>{children}</>;
  return fallback === undefined ? <AccessDenied /> : <>{fallback}</>;
}

export function AccessDenied({ message = DEFAULT_MESSAGE }: { message?: string }) {
  return (
    <div className={styles.wrap}>
      <div className={styles.card} role="alert">
        <span className={styles.icon} aria-hidden>
          <ShieldAlert size={28} />
        </span>
        <h1 className={styles.title}>Недостатньо прав</h1>
        <p className={styles.text}>{message}</p>
        <Button to="/">Повернутися на головну</Button>
      </div>
    </div>
  );
}
