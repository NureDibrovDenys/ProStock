import { Boxes, Building2, BookOpen, FileText, LogOut, Package, Users, Warehouse, UserRound } from 'lucide-react';
import { NavLink, useNavigate } from 'react-router-dom';
import type { Permission, RoleName } from '../api/types';
import { ROLE_LABELS, STOCK_ROLES, isAdminRole } from '../api/users';
import { useAuth } from '../auth/AuthContext';
import { cx } from '../lib/cx';
import { CurrentWarehouseSelect } from './CurrentWarehouseSelect';
import styles from './NavBar.module.css';

/**
 * Вкладка видима, якщо є хоча б одне з прав (null - для всіх).
 * adminOnly - лише root / administrator (окремого права на склади бекенд не віддає).
 * roles - лише перелічені ролі (для розділів без окремого права).
 */
type Tab = {
  to: string;
  label: string;
  end: boolean;
  permission: Permission[] | null;
  adminOnly?: boolean;
  roles?: RoleName[];
};

const TABS: Tab[] = [
  { to: '/products', label: 'Товари', end: false, permission: ['products_read'] },
  // Адміністратор бачить усіх співробітників, менеджер складу - комірників свого складу
  { to: '/employees', label: 'Співробітники', end: false, permission: ['users_manage', 'storekeepers_manage'] },
  { to: '/warehouse', label: 'Склад', end: false, permission: null },
  { to: '/stock', label: 'Залишки', end: false, permission: null, roles: STOCK_ROLES },
  { to: '/warehouses', label: 'Склади', end: true, permission: null, adminOnly: true },
  { to: '/directories', label: 'Довідники', end: false, permission: ['directories_manage'] },
  { to: '/orders', label: 'Накладні', end: false, permission: ['orders_manage'] },
  { to: '/logs', label: 'Журнали', end: false, permission: ['audit_log_read'] },
];

export function NavBar() {
  const { session, logout, can } = useAuth();
  const navigate = useNavigate();

  const handleLogout = async () => {
    await logout();
    navigate('/login', { replace: true });
  };

  const user = session?.user;
  const isAdmin = isAdminRole(user?.role);
  const visibleTabs = TABS.filter(
    (tab) =>
      (!tab.adminOnly || isAdmin) &&
      (!tab.roles || (user !== undefined && tab.roles.some((role) => role === user.role))) &&
      (!tab.permission || tab.permission.some(can)),
  );

  return (
    <header className={styles.bar}>
      <NavLink to="/" className={styles.logo}>
        <Package size={24} aria-hidden />
        ProStock
      </NavLink>
      <nav className={styles.tabs} aria-label="Головна навігація">
        {visibleTabs.map((tab) => (
          <NavLink
            key={tab.to}
            to={tab.to}
            end={tab.end}
            className={({ isActive }) => cx(styles.tab, isActive && styles.active)}
          >
            {tab.to === '/employees' && <Users size={16} aria-hidden />}
            {tab.to === '/warehouse' && <Warehouse size={16} aria-hidden />}
            {tab.to === '/stock' && <Boxes size={16} aria-hidden />}
            {tab.to === '/products' && <Package size={16} aria-hidden />}
            {tab.to === '/warehouses' && <Building2 size={16} aria-hidden />}
            {tab.to === '/directories' && <BookOpen size={16} aria-hidden />}
            {tab.to === '/orders' && <FileText size={16} aria-hidden />}
            {tab.label}
          </NavLink>
        ))}
      </nav>
      <div className={styles.spacer} />
      {isAdmin && <CurrentWarehouseSelect />}
      {user ? (
        <div className={styles.user}>
          <NavLink
            to="/profile"
            className={styles.userInfo}
            title="Мій профіль"
          >
            <span className={styles.userName}>
              {user.first_name} {user.last_name}
            </span>
            <span className={styles.userRole}>
              {ROLE_LABELS[user.role] ?? user.role}
            </span>
          </NavLink>

          <NavLink
            to="/profile"
            className={({ isActive }) =>
              cx(styles.logout, isActive && styles.profileActive)
            }
            title="Мій профіль"
            aria-label="Мій профіль"
          >
            <UserRound size={18} aria-hidden />
          </NavLink>
          <button
            type="button"
            className={styles.logout}
            onClick={handleLogout}
            title="Вийти з облікового запису"
            aria-label="Вийти з облікового запису"
          >
            <LogOut size={18} aria-hidden />
          </button>
        </div>
      ) : (
        <NavLink to="/login" className={styles.tab}>
          Увійти
        </NavLink>
      )}
    </header>
  );
}
