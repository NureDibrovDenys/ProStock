import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { ApiError } from '../api/client';
import type { User, UserStatus } from '../api/types';
import { ROLE_LABELS, getStorekeepers, getUsers, updateUser } from '../api/users';
import { Button } from '../components/Button';
import { ConfirmDialog } from '../components/ConfirmDialog';
import { Avatar, ErrorState, LoadingState, PageHeader, UserStatusBadge } from '../components/ui';
import { useAuth } from '../auth/AuthContext';
import { Input } from '../components/Input';
import { Select } from '../components/Select';
import { useDebouncedValue } from '../hooks/useDebouncedValue';
import { selectWarehouse, useCurrentWarehouse, useWarehouses } from '../hooks/useCurrentWarehouse';

import styles from './EmployeesPage.module.css';
import { AssignWarehouseModal } from '../components/AssignWarehouseModal';


export function EmployeesPage() {
  const { session, can } = useAuth();
  const queryClient = useQueryClient();
  const [pendingUser, setPendingUser] = useState<User | null>(null);
  // Менеджер складу бачить і редагує лише комірників свого складу
  const isManagerMode = !can('users_manage') && can('storekeepers_manage');

  /**
   * Фільтр за складом іде за перемикачем поточного складу в навбарі: вибір складу тут теж
   * перемикає поточний. «Усі склади» - окремий режим, що не змінює поточний склад.
   */
  const currentWarehouseId = useCurrentWarehouse();

  // ?search=email - перехід «Відкрити обʼєкт» із журналу. Людина може бути на іншому складі,
  // тому з пошуком за посиланням одразу показуємо всі склади.
  const [searchParams] = useSearchParams();
  const initialSearch = searchParams.get('search') ?? '';
  const [search, setSearch] = useState(initialSearch);
  const debouncedSearch = useDebouncedValue(search.trim(), 350);
  const [showAllWarehouses, setShowAllWarehouses] = useState(initialSearch !== '');
  const warehouseFilter = showAllWarehouses || currentWarehouseId === null ? '' : String(currentWarehouseId);
  const warehousesQuery = useWarehouses(!isManagerMode);
  const warehouses = warehousesQuery.data ?? [];

  const [assignmentUser, setAssignmentUser] = useState<User | null>(null);

  const query = useQuery({
    queryKey: ['users', isManagerMode ? 'storekeepers' : warehouseFilter, debouncedSearch],
    queryFn: () =>
      isManagerMode
        ? getStorekeepers({ page_size: 100, search: debouncedSearch || undefined })
        : getUsers({
            page_size: 100,
            search: debouncedSearch || undefined,
            warehouse_id: warehouseFilter === '' ? undefined : Number(warehouseFilter),
          }),
    placeholderData: keepPreviousData,
  });
  const users = query.data?.items ?? [];
  const active = users.filter((u) => u.status === 'active');
  const statusMutation = useMutation({
    mutationFn: ({ userId, status }: { userId: number; status: UserStatus }) =>
      updateUser(userId, { status }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['users'] });
      setPendingUser(null);
    },
  });
  const canManageUsers = can('users_manage');

  return (
    <>
      <PageHeader
        title={isManagerMode ? 'Комірники складу' : 'Співробітники'}
        subtitle={query.data ? `Усього ${query.data.total} · активних ${active.length}` : undefined}
        actions={<Button to="/employees/new">{isManagerMode ? '+ Додати комірника' : '+ Додати співробітника'}</Button>}
      />
      
      <div className={styles.filters}>
        <Input
          type="search"
          label="Пошук"
          placeholder="Імʼя, прізвище або email"
          value={search}
          maxLength={100}
          onChange={(event) => setSearch(event.target.value)}
          className={styles.filterField}
        />
        {!isManagerMode && (
          <Select
            className={styles.filterField}
            label="Фільтр за складом"
            value={warehouseFilter}
            onChange={(event) => {
              const value = event.target.value;
              setShowAllWarehouses(value === '');
              if (value !== '') selectWarehouse(Number(value));
            }}
            disabled={!warehousesQuery.isSuccess}
          >
            <option value="">Усі склади</option>

            {warehouses.map((warehouse) => (
              <option
                key={warehouse.warehouse_id}
                value={String(warehouse.warehouse_id)}>
                {warehouse.warehouse_name}
              </option>
            ))}
          </Select>
        )}
      </div>
      {!isManagerMode && warehousesQuery.isPending && (
        <LoadingState label="Завантаження складів..." />
      )}
      {!isManagerMode && warehousesQuery.isError && (
        <ErrorState
          error={warehousesQuery.error}
          onRetry={() => void warehousesQuery.refetch()}
        />
      )}
      {query.isPending && <LoadingState />}
      {query.isError && <ErrorState error={query.error} onRetry={() => query.refetch()} />}

      {query.data && (
        <div className={styles.lists}>
          <section className={styles.onShift}>
            <h2 className={styles.onShiftTitle}>Активні облікові записи · {active.length}</h2>
            {active.length === 0 ? (
              <p className={styles.muted}>Немає активних користувачів</p>
            ) : (
              <ul className={styles.chips}>
                {active.map((u) => (
                  <li key={u.user_id} className={styles.chip}>
                    <Avatar firstName={u.first_name} lastName={u.last_name} size="sm" />
                    {u.first_name} {u.last_name}
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className={styles.all}>
            <h2 className={styles.allTitle}>Усі співробітники</h2>
            {users.length === 0 ? (
              <p className={styles.muted}>
                {debouncedSearch
                  ? `За запитом «${debouncedSearch}» нікого не знайдено${warehouseFilter === '' ? '' : ' на цьому складі'}.`
                  : warehouseFilter === ''
                    ? 'Співробітників ще немає - додайте першого.'
                    : 'На цьому складі немає співробітників.'}
              </p>
            ) : (
              <ul className={styles.rows}>
                {users.map((u) => (
                  <EmployeeRow
                    key={u.user_id}
                    user={u}
                    canManageUsers={canManageUsers}
                    canEdit={isManagerMode}
                    isCurrentUser={u.user_id === session?.user.user_id}
                    onToggleStatus={setPendingUser}
                    onAssignWarehouse={setAssignmentUser}
                    warehouseName={
                      u.warehouse_id === null
                        ? 'Без складу'
                        : warehouses.find(
                          (warehouse) => warehouse.warehouse_id === u.warehouse_id,
                        )?.warehouse_name ?? `Склад №${u.warehouse_id}`
                    }
                  />
                ))}
              </ul>
            )}
          </section>
        </div>
      )}
      {assignmentUser && (
        <AssignWarehouseModal
          key={assignmentUser.user_id}
          user={assignmentUser}
          onClose={() => setAssignmentUser(null)}
        />
      )}
      {pendingUser && (
        <ConfirmDialog
          title={pendingUser.status === 'active' ? 'Деактивувати обліковий запис?' : 'Активувати обліковий запис?'}
          message={`${pendingUser.first_name} ${pendingUser.last_name}`}
          details={
            pendingUser.status === 'active'
              ? 'Користувач не зможе увійти до системи, доки обліковий запис не буде активовано.'
              : 'Користувач знову отримає доступ до системи.'
          }
          confirmLabel={pendingUser.status === 'active' ? 'Деактивувати' : 'Активувати'}
          busyLabel="Збереження…"
          busy={statusMutation.isPending}
          error={
            statusMutation.error instanceof ApiError
              ? statusMutation.error.message
              : statusMutation.isError
                ? 'Не вдалося змінити статус облікового запису'
                : null
          }
          onClose={() => {
            if (!statusMutation.isPending) {
              statusMutation.reset();
              setPendingUser(null);
            }
          }}
          onConfirm={() =>
            statusMutation.mutate({
              userId: pendingUser.user_id,
              status: pendingUser.status === 'active' ? 'inactive' : 'active',
            })
          }
        />
      )}
    </>
  );
}

function EmployeeRow({
  user: u,
  warehouseName,
  canManageUsers,
  canEdit,
  isCurrentUser,
  onToggleStatus,
  onAssignWarehouse,
}: {
  warehouseName: string,
  user: User;
  canManageUsers: boolean;
  canEdit: boolean;
  isCurrentUser: boolean;
  onToggleStatus: (user: User) => void;
  onAssignWarehouse: (user: User) => void;
}) {
  return (
    <li className={styles.row}>
      <Avatar firstName={u.first_name} lastName={u.last_name} />
      <div className={styles.person}>
        <p className={styles.name}>
          {u.first_name} {u.last_name}
        </p>
        <p className={styles.email}>{u.user_email}</p>
      </div>
      <p className={styles.position}>{u.position ?? ROLE_LABELS[u.role] ?? u.role}</p>
      <p className={styles.warehouse}>
        <span className={styles.warehouseLabel}>Склад</span>
        {warehouseName}
      </p>
      <UserStatusBadge status={u.status} />
      {canEdit && (
        <Button variant="secondary" className={styles.statusAction} to={`/employees/${u.user_id}/edit`}>
          Редагувати
        </Button>
      )}
      {canManageUsers && u.role === 'warehouse_manager' && (
        <Button
          variant='secondary'
          onClick={() => onAssignWarehouse(u)}
        >
          Призначити на склад
        </Button>
      )}
      {canManageUsers && !isCurrentUser && (
        <Button
          variant="secondary"
          className={styles.statusAction}
          onClick={() => onToggleStatus(u)}
          aria-label={`${u.status === 'active' ? 'Деактивувати' : 'Активувати'} ${u.first_name} ${u.last_name}`}
        >
          {u.status === 'active' ? 'Вимкнути' : 'Увімкнути'}
        </Button>
      )}
    </li>
  );
}
