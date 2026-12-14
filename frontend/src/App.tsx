import { Navigate, Route, Routes } from 'react-router-dom';
import { RequireAuth } from './auth/RequireAuth';
import { RequireAdmin, RequirePermission, RequireRole } from './auth/RequirePermission';
import { AppLayout } from './components/AppLayout';
import { CounterpartyFormPage } from './pages/CounterpartyFormPage';
import { AbcReportPage } from './pages/AbcReportPage';
import { DashboardPage } from './pages/DashboardPage';
import { LogsAccessDenied, LogsPage } from './pages/LogsPage';
import { DirectoriesPage } from './pages/DirectoriesPage';
import { EmployeesPage } from './pages/EmployeesPage';
import { InboundOrderFormPage } from './pages/InboundOrderFormPage';
import { LoginPage } from './pages/LoginPage';
import { MapEditorPage } from './pages/MapEditorPage';
import { NewEmployeePage } from './pages/NewEmployeePage';
import { OrdersPage } from './pages/OrdersPage';
import { OutboundOrderFormPage } from './pages/OutboundOrderFormPage';
import { ProductsPage } from './pages/ProductsPage';
import { RackPage } from './pages/RackPage';
import { StockAccessDenied, StockPage } from './pages/StockPage';
import { WarehousePage } from './pages/WarehousePage';
import { WarehousesPage } from './pages/WarehousesPage';
import { AUTH_ENABLED } from './config';
import { STOCK_ROLES } from './api/users';
import { ProfilePage } from './pages/ProfilePage';

export function App() {
  return (
    <Routes>
      <Route path="/login" element={AUTH_ENABLED ? <LoginPage /> : <Navigate to="/" replace />} />
      <Route element={<RequireAuth />}>
        {/* Редактор мапи - повноекранний, без навбару (як у макеті) */}
        <Route
          path="/warehouse/edit"
          element={
            <RequirePermission permission="warehouse_map_write">
              <MapEditorPage />
            </RequirePermission>
          }
        />
        <Route element={<AppLayout />}>
          <Route index element={<Navigate to="/products" replace />} />
          <Route path="/products" element={<ProductsPage />} />
          <Route path="/profile" element={<ProfilePage />} />
          <Route
            path="/employees"
            element={
              <RequirePermission permission={['users_manage', 'storekeepers_manage']}>
                <EmployeesPage />
              </RequirePermission>
            }
          />
          <Route
            path="/employees/:userId/edit"
            element={
              <RequirePermission permission="storekeepers_manage">
                <NewEmployeePage />
              </RequirePermission>
            }
          />
          <Route
            path="/employees/new"
            element={
              <RequirePermission permission={['users_manage', 'storekeepers_manage']}>
                <NewEmployeePage />
              </RequirePermission>
            }
          />
          {/* Supplier and recipient directories */}
          <Route path="/directories" element={<Navigate to="/directories/suppliers" replace />} />
          <Route
            path="/directories/:kind"
            element={
              <RequirePermission permission="directories_manage">
                <DirectoriesPage />
              </RequirePermission>
            }
          />
          <Route
            path="/directories/:kind/new"
            element={
              <RequirePermission permission="directories_manage">
                <CounterpartyFormPage />
              </RequirePermission>
            }
          />
          <Route
            path="/directories/:kind/:id/edit"
            element={
              <RequirePermission permission="directories_manage">
                <CounterpartyFormPage />
              </RequirePermission>
            }
          />
          {/* Накладні */}
          <Route
            path="/orders"
            element={
              <RequirePermission permission="orders_manage">
                <OrdersPage />
              </RequirePermission>
            }
          />
          <Route
            path="/orders/inbound/new"
            element={
              <RequirePermission permission="orders_manage">
                <InboundOrderFormPage />
              </RequirePermission>
            }
          />
          <Route
            path="/orders/inbound/:id/edit"
            element={
              <RequirePermission permission="orders_manage">
                <InboundOrderFormPage />
              </RequirePermission>
            }
          />
          <Route
            path="/orders/outbound/new"
            element={
              <RequirePermission permission="orders_manage">
                <OutboundOrderFormPage />
              </RequirePermission>
            }
          />
          <Route
            path="/orders/outbound/:id/edit"
            element={
              <RequirePermission permission="orders_manage">
                <OutboundOrderFormPage />
              </RequirePermission>
            }
          />
          <Route path="/dashboard" element={<DashboardPage />} />
          <Route
            path="/reports/abc"
            element={
              <RequireRole roles={STOCK_ROLES} fallback={<StockAccessDenied />}>
                <AbcReportPage />
              </RequireRole>
            }
          />
          <Route
            path="/logs"
            element={
              <RequirePermission permission="audit_log_read" fallback={<LogsAccessDenied />}>
                <LogsPage />
              </RequirePermission>
            }
          />
          <Route path="/warehouse" element={<WarehousePage />} />
          <Route path="/warehouse/racks/:rackCode" element={<RackPage />} />
          <Route
            path="/stock"
            element={
              <RequireRole roles={STOCK_ROLES} fallback={<StockAccessDenied />}>
                <StockPage />
              </RequireRole>
            }
          />
          <Route
            path="/warehouses"
            element={
              <RequireAdmin>
                <WarehousesPage />
              </RequireAdmin>
            }
          />
        </Route>
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
