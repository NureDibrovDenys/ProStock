import { Check, Warehouse } from 'lucide-react';
import { selectWarehouse, useCurrentWarehouse, useWarehouses } from '../hooks/useCurrentWarehouse';
import { cx } from '../lib/cx';
import { NavDropdown } from './NavDropdown';
import styles from './NavBar.module.css';

/** Перемикач поточного складу в навбарі адміністратора: від нього залежать мапа, співробітники й дашборд. */
export function CurrentWarehouseSelect() {
  const warehouses = useWarehouses();
  const currentId = useCurrentWarehouse();
  const list = warehouses.data ?? [];
  const current = list.find((warehouse) => warehouse.warehouse_id === currentId);
  const placeholder = warehouses.isPending
    ? 'Завантаження…'
    : warehouses.isError
      ? 'Склади недоступні'
      : 'Складів немає';

  return (
    <NavDropdown
      triggerClassName={styles.switcher}
      activeClassName={styles.switcherOpen}
      title="Поточний склад"
      ariaLabel={`Поточний склад: ${current?.warehouse_name ?? placeholder}`}
      disabled={list.length === 0}
      label={
        <>
          <Warehouse size={16} aria-hidden />
          <span className={styles.switcherName}>{current?.warehouse_name ?? placeholder}</span>
        </>
      }
    >
      {(close) => (
        <>
          <span className={styles.dropdownCaption}>Поточний склад</span>
          {list.map((warehouse) => {
            const selected = warehouse.warehouse_id === currentId;
            return (
              <button
                key={warehouse.warehouse_id}
                type="button"
                className={cx(styles.dropdownItem, selected && styles.dropdownItemActive)}
                aria-current={selected ? 'true' : undefined}
                onClick={() => {
                  if (!selected) selectWarehouse(warehouse.warehouse_id);
                  close();
                }}
              >
                <Warehouse size={16} aria-hidden />
                <span className={styles.dropdownItemText}>{warehouse.warehouse_name}</span>
                {selected && <Check size={16} className={styles.dropdownCheck} aria-hidden />}
              </button>
            );
          })}
        </>
      )}
    </NavDropdown>
  );
}
