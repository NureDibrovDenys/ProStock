import {
  Boxes,
  Building2,
  BookOpen,
  ChevronDown,
  FileText,
  LayoutDashboard,
  LogOut,
  Package,
  ScrollText,
  Users,
  Warehouse,
  UserRound,
  type LucideIcon,
} from 'lucide-react';
import { useLayoutEffect, useRef, useState } from 'react';
import { NavLink, matchPath, useLocation, useNavigate } from 'react-router-dom';
import type { Permission, RoleName } from '../api/types';
import { ROLE_LABELS, STOCK_ROLES, isAdminRole } from '../api/users';
import { useAuth } from '../auth/AuthContext';
import { cx } from '../lib/cx';
import { CurrentWarehouseSelect } from './CurrentWarehouseSelect';
import { NavDropdown } from './NavDropdown';
import styles from './NavBar.module.css';

/**
 * Вкладка видима, якщо є хоча б одне з прав (null - для всіх).
 * adminOnly - лише root / administrator (окремого права на склади бекенд не віддає).
 * roles - лише перелічені ролі (для розділів без окремого права).
 */
type Tab = {
  to: string;
  label: string;
  icon: LucideIcon;
  end: boolean;
  permission: Permission[] | null;
  adminOnly?: boolean;
  roles?: RoleName[];
};

const TABS: Tab[] = [
  // Дашборд складу: бекенд віддає його адміністраторам і менеджеру складу - як і залишки
  { to: '/dashboard', label: 'Огляд', icon: LayoutDashboard, end: true, permission: null, roles: STOCK_ROLES },
  { to: '/products', label: 'Товари', icon: Package, end: false, permission: ['products_read'] },
  // Адміністратор бачить усіх співробітників, менеджер складу - комірників свого складу
  {
    to: '/employees',
    label: 'Співробітники',
    icon: Users,
    end: false,
    permission: ['users_manage', 'storekeepers_manage'],
  },
  { to: '/warehouse', label: 'Склад', icon: Warehouse, end: false, permission: null },
  { to: '/stock', label: 'Залишки', icon: Boxes, end: false, permission: null, roles: STOCK_ROLES },
  { to: '/warehouses', label: 'Склади', icon: Building2, end: true, permission: null, adminOnly: true },
  { to: '/directories', label: 'Довідники', icon: BookOpen, end: false, permission: ['directories_manage'] },
  { to: '/orders', label: 'Накладні', icon: FileText, end: false, permission: ['orders_manage'] },
  { to: '/logs', label: 'Журнали', icon: ScrollText, end: false, permission: ['audit_log_read'] },
];

function TabContent({ tab }: { tab: Tab }) {
  const Icon = tab.icon;
  return (
    <>
      <Icon size={16} aria-hidden />
      {tab.label}
    </>
  );
}

/**
 * Скільки вкладок уміщується в рядку навігації. Решта йде в меню «Ще».
 * Ширини беремо з прихованого рядка, де намальовано всі вкладки й кнопку «Ще».
 */
function useVisibleCount(
  navRef: React.RefObject<HTMLElement | null>,
  measureRef: React.RefObject<HTMLElement | null>,
  key: string,
) {
  const [count, setCount] = useState(Number.POSITIVE_INFINITY);

  useLayoutEffect(() => {
    const nav = navRef.current;
    const measure = measureRef.current;
    if (!nav || !measure) return;

    const recalc = () => {
      const widths = Array.from(measure.children).map((el) => el.getBoundingClientRect().width);
      const moreWidth = widths.pop() ?? 0;
      const gap = parseFloat(getComputedStyle(nav).columnGap) || 0;
      const available = nav.clientWidth;
      const total = widths.reduce((sum, w) => sum + w, 0) + gap * Math.max(widths.length - 1, 0);
      if (total <= available) {
        setCount(widths.length);
        return;
      }
      let used = moreWidth;
      let fit = 0;
      for (const width of widths) {
        if (used + gap + width > available) break;
        used += gap + width;
        fit += 1;
      }
      setCount(fit);
    };

    recalc();
    const observer = new ResizeObserver(recalc);
    observer.observe(nav);
    return () => observer.disconnect();
  }, [navRef, measureRef, key]);

  return count;
}

export function NavBar() {
  const { session, logout, can } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const navRef = useRef<HTMLElement>(null);
  const measureRef = useRef<HTMLDivElement>(null);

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
  const visibleCount = useVisibleCount(navRef, measureRef, visibleTabs.map((tab) => tab.to).join('|'));
  const shownTabs = visibleTabs.slice(0, visibleCount);
  const moreTabs = visibleTabs.slice(visibleCount);
  const moreActive = moreTabs.some((tab) => matchPath({ path: tab.to, end: tab.end }, location.pathname));

  return (
    <header className={styles.bar}>
      <NavLink to="/" className={styles.logo}>
        <Package size={24} aria-hidden />
        ProStock
      </NavLink>
      <nav ref={navRef} className={styles.tabs} aria-label="Головна навігація">
        {shownTabs.map((tab) => (
          <NavLink
            key={tab.to}
            to={tab.to}
            end={tab.end}
            className={({ isActive }) => cx(styles.tab, isActive && styles.active)}
          >
            <TabContent tab={tab} />
          </NavLink>
        ))}

        {moreTabs.length > 0 && (
          <NavDropdown label="Ще" triggerClassName={styles.tab} activeClassName={styles.active} active={moreActive}>
            {() =>
              moreTabs.map((tab) => (
                <NavLink
                  key={tab.to}
                  to={tab.to}
                  end={tab.end}
                  className={({ isActive }) => cx(styles.dropdownItem, isActive && styles.dropdownItemActive)}
                >
                  <TabContent tab={tab} />
                </NavLink>
              ))
            }
          </NavDropdown>
        )}

        {/* Прихований рядок для вимірювання: усі вкладки та кнопка «Ще» */}
        <div className={styles.measureClip} aria-hidden>
          <div ref={measureRef} className={styles.measure}>
            {visibleTabs.map((tab) => (
              <span key={tab.to} className={styles.tab}>
                <TabContent tab={tab} />
              </span>
            ))}
            <span className={styles.tab}>
              Ще
              <ChevronDown size={16} />
            </span>
          </div>
        </div>
      </nav>
      {isAdmin && <CurrentWarehouseSelect />}
      {user ? (
        <div className={styles.user}>
          <NavLink to="/profile" className={styles.userInfo} title="Мій профіль">
            <span className={styles.userName}>
              {user.first_name} {user.last_name}
            </span>
            <span className={styles.userRole}>{ROLE_LABELS[user.role] ?? user.role}</span>
          </NavLink>

          <NavLink
            to="/profile"
            className={({ isActive }) => cx(styles.logout, isActive && styles.profileActive)}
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
