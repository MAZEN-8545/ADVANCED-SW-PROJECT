import { Route, Routes } from 'react-router-dom';
import { GuestRoute } from '@/features/auth/GuestRoute';
import {
  AdminGuestRoute,
  AdminOnlyRoute,
  AdminProtectedRoute,
  SupportOnlyRoute,
} from '@/features/admin/AdminProtectedRoute';
import { ProtectedRoute } from '@/features/auth/ProtectedRoute';
import {
  AgentGuestRoute,
  AgentProtectedRoute,
} from '@/features/agent/AgentProtectedRoute';
import { AppLayout } from '@/layouts/AppLayout';
import { DashboardPage } from '@/pages/DashboardPage';
import { LoginPage } from '@/pages/LoginPage';
import { NotFoundPage } from '@/pages/NotFoundPage';
import { PayBillsPage } from '@/pages/PayBillsPage';
import { PaymentDetailsPage } from '@/pages/PaymentDetailsPage';
import { PaymentHistoryPage } from '@/pages/PaymentHistoryPage';
import { RegisterPage } from '@/pages/RegisterPage';
import { WalletPage } from '@/pages/WalletPage';
import { AdminLoginPage } from '@/pages/admin/AdminLoginPage';
import { AdminDashboardPage } from '@/pages/admin/AdminDashboardPage';
import { AdminCustomersPage } from '@/pages/admin/AdminCustomersPage';
import { AdminAgentsPage } from '@/pages/admin/AdminAgentsPage';
import { AdminPaymentsPage } from '@/pages/admin/AdminPaymentsPage';
import { AdminPaymentDetailsPage } from '@/pages/admin/AdminPaymentDetailsPage';
import { AdminRefundsPage } from '@/pages/admin/AdminRefundsPage';
import { AdminSupportRefundsPage } from '@/pages/admin/AdminSupportRefundsPage';
import { AdminCatalogPage } from '@/pages/admin/AdminCatalogPage';
import { AdminFeesPage } from '@/pages/admin/AdminFeesPage';
import { AdminLimitsPage } from '@/pages/admin/AdminLimitsPage';
import { AdminAuditPage } from '@/pages/admin/AdminAuditPage';
import { AgentLoginPage } from '@/pages/agent/AgentLoginPage';
import { AgentOverviewPage } from '@/pages/agent/AgentOverviewPage';
import { AgentWalletPage } from '@/pages/agent/AgentWalletPage';
import { AgentCashTopUpPage } from '@/pages/agent/AgentCashTopUpPage';
import { AgentPayBillsPage } from '@/pages/agent/AgentPayBillsPage';
import { AgentPaymentHistoryPage } from '@/pages/agent/AgentPaymentHistoryPage';
import { AgentPaymentDetailsPage } from '@/pages/agent/AgentPaymentDetailsPage';
import { AdminLayout } from '@/layouts/AdminLayout';
import { AgentLayout } from '@/layouts/AgentLayout';
import { adminPaths, agentPaths, paths } from '@/routes/paths';

export function App() {
  return (
    <Routes>
      <Route element={<GuestRoute />}>
        <Route path={paths.login} element={<LoginPage />} />
        <Route path={paths.register} element={<RegisterPage />} />
      </Route>

      <Route element={<ProtectedRoute />}>
        <Route element={<AppLayout />}>
          <Route index element={<DashboardPage />} />
          <Route path={paths.payBills} element={<PayBillsPage />} />
          <Route path={paths.wallet} element={<WalletPage />} />
          <Route path={paths.payments} element={<PaymentHistoryPage />} />
          <Route path={paths.paymentDetails} element={<PaymentDetailsPage />} />
        </Route>
      </Route>

      <Route element={<AgentGuestRoute />}>
        <Route path={agentPaths.login} element={<AgentLoginPage />} />
      </Route>

      <Route element={<AgentProtectedRoute />}>
        <Route element={<AgentLayout />}>
          <Route path={agentPaths.dashboard} element={<AgentOverviewPage />} />
          <Route path={agentPaths.wallet} element={<AgentWalletPage />} />
          <Route path={agentPaths.topUpCash} element={<AgentCashTopUpPage />} />
          <Route path={agentPaths.payBills} element={<AgentPayBillsPage />} />
          <Route path={agentPaths.payments} element={<AgentPaymentHistoryPage />} />
          <Route path={agentPaths.paymentDetails} element={<AgentPaymentDetailsPage />} />
        </Route>
      </Route>

      <Route element={<AdminGuestRoute />}>
        <Route path={adminPaths.login} element={<AdminLoginPage />} />
      </Route>

      <Route element={<AdminProtectedRoute />}>
        <Route element={<AdminLayout />}>
          <Route element={<AdminOnlyRoute />}>
            <Route path={adminPaths.dashboard} element={<AdminDashboardPage />} />
            <Route path={adminPaths.customers} element={<AdminCustomersPage />} />
            <Route path={adminPaths.agents} element={<AdminAgentsPage />} />
            <Route path={adminPaths.payments} element={<AdminPaymentsPage />} />
            <Route path={adminPaths.paymentDetails} element={<AdminPaymentDetailsPage />} />
            <Route path={adminPaths.refunds} element={<AdminRefundsPage />} />
            <Route path={adminPaths.catalog} element={<AdminCatalogPage />} />
            <Route path={adminPaths.fees} element={<AdminFeesPage />} />
            <Route path={adminPaths.limits} element={<AdminLimitsPage />} />
            <Route path={adminPaths.audit} element={<AdminAuditPage />} />
          </Route>
          <Route element={<SupportOnlyRoute />}>
            <Route path={adminPaths.supportRefunds} element={<AdminSupportRefundsPage />} />
          </Route>
        </Route>
      </Route>

      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  );
}
