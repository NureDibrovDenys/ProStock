import { ChevronDown } from 'lucide-react';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { useLocation } from 'react-router-dom';
import { cx } from '../lib/cx';
import styles from './NavBar.module.css';

type Props = {
  /** Вміст кнопки перед стрілкою. */
  label: ReactNode;
  /** Клас кнопки: вкладка навбару чи перемикач складу. */
  triggerClassName: string;
  /** Клас кнопки, коли меню відкрите або всередині активна сторінка. */
  activeClassName?: string;
  active?: boolean;
  title?: string;
  ariaLabel?: string;
  disabled?: boolean;
  /** Вміст меню; close - закрити меню після вибору. */
  children: (close: () => void) => ReactNode;
};

/**
 * Випадне меню навбару («Ще», перемикач складу). Закривається після переходу на іншу сторінку,
 * кліком поза меню і клавішею Escape (тоді фокус повертається на кнопку).
 */
export function NavDropdown({
  label,
  triggerClassName,
  activeClassName,
  active = false,
  title,
  ariaLabel,
  disabled = false,
  children,
}: Props) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const location = useLocation();

  useEffect(() => setOpen(false), [location.pathname]);

  useEffect(() => {
    if (!open) return;
    const onPointer = (event: PointerEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      setOpen(false);
      buttonRef.current?.focus();
    };
    document.addEventListener('pointerdown', onPointer);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('pointerdown', onPointer);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  return (
    <div ref={rootRef} className={styles.dropdown}>
      <button
        ref={buttonRef}
        type="button"
        className={cx(triggerClassName, (active || open) && activeClassName)}
        title={title}
        aria-label={ariaLabel}
        aria-haspopup="true"
        aria-expanded={open}
        disabled={disabled}
        onClick={() => setOpen((value) => !value)}
      >
        {label}
        <ChevronDown size={16} className={cx(styles.dropdownChevron, open && styles.dropdownChevronOpen)} aria-hidden />
      </button>
      {open && <div className={styles.dropdownMenu}>{children(() => setOpen(false))}</div>}
    </div>
  );
}
