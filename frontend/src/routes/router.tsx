/**
 * Route table with lazy-loaded pages and role guards.
 * Tembel yüklenen sayfalar ve rol korumalarıyla rota tablosu.
 */
import { lazy, Suspense, type ReactNode } from 'react'
import { createBrowserRouter, Navigate } from 'react-router'
import { FullPageSpinner } from '@/components/common/full-page-spinner'
import { AppShell } from '@/components/layout/app-shell'
import type { RouteId } from '@/lib/permissions'
import { GuestOnly, RequireAuth, RequireRole } from './guards'

const LoginPage = lazy(() => import('@/pages/auth/login-page'))
const RegisterPage = lazy(() => import('@/pages/auth/register-page'))
const OidcCallbackPage = lazy(() => import('@/pages/auth/oidc-callback-page'))
const DashboardPage = lazy(() => import('@/pages/dashboard/dashboard-page'))
const AccountsPage = lazy(() => import('@/pages/accounts/accounts-page'))
const AccountDetailPage = lazy(() => import('@/pages/accounts/account-detail-page'))
const WalletsPage = lazy(() => import('@/pages/wallets/wallets-page'))
const TransferPage = lazy(() => import('@/pages/transfer/transfer-page'))
const TransactionsPage = lazy(() => import('@/pages/payments/transactions-page'))
const PaymentDetailPage = lazy(() => import('@/pages/payments/payment-detail-page'))
const LifecyclePage = lazy(() => import('@/pages/payments/lifecycle-page'))
const LedgerPage = lazy(() => import('@/pages/ledger/ledger-page'))
const FraudMonitoringPage = lazy(() => import('@/pages/fraud/fraud-monitoring-page'))
const FraudReviewPage = lazy(() => import('@/pages/fraud/fraud-review-page'))
const ReconciliationPage = lazy(() => import('@/pages/reconciliation/reconciliation-page'))
const EventsPage = lazy(() => import('@/pages/events/events-page'))
const HealthPage = lazy(() => import('@/pages/health/health-page'))
const AuditLogsPage = lazy(() => import('@/pages/audit/audit-logs-page'))
const AdminSettingsPage = lazy(() => import('@/pages/admin/admin-settings-page'))
const SimulationPage = lazy(() => import('@/pages/admin/simulation-page'))
const NotificationsPage = lazy(() => import('@/pages/notifications/notifications-page'))
const NotFoundPage = lazy(() => import('@/pages/not-found-page'))

function guarded(route: RouteId, element: ReactNode) {
  return <RequireRole route={route}>{element}</RequireRole>
}

function standalone(element: ReactNode) {
  return <Suspense fallback={<FullPageSpinner />}>{element}</Suspense>
}

export const router = createBrowserRouter([
  { path: '/login', element: <GuestOnly>{standalone(<LoginPage />)}</GuestOnly> },
  { path: '/register', element: <GuestOnly>{standalone(<RegisterPage />)}</GuestOnly> },
  { path: '/auth/callback', element: <GuestOnly>{standalone(<OidcCallbackPage />)}</GuestOnly> },
  {
    path: '/',
    element: (
      <RequireAuth>
        <AppShell />
      </RequireAuth>
    ),
    children: [
      { index: true, element: <Navigate to="/dashboard" replace /> },
      { path: 'dashboard', element: guarded('dashboard', <DashboardPage />) },
      { path: 'accounts', element: guarded('accounts', <AccountsPage />) },
      { path: 'accounts/:accountId', element: guarded('accountDetail', <AccountDetailPage />) },
      { path: 'wallets', element: guarded('wallets', <WalletsPage />) },
      { path: 'transfer', element: guarded('transfer', <TransferPage />) },
      { path: 'transactions', element: guarded('transactions', <TransactionsPage />) },
      { path: 'payments/:paymentId', element: guarded('paymentDetail', <PaymentDetailPage />) },
      { path: 'payments/:paymentId/lifecycle', element: guarded('lifecycle', <LifecyclePage />) },
      { path: 'lifecycle', element: guarded('lifecycle', <LifecyclePage />) },
      { path: 'ledger', element: guarded('ledger', <LedgerPage />) },
      { path: 'fraud', element: guarded('fraud', <FraudMonitoringPage />) },
      { path: 'fraud/alerts/:alertId', element: guarded('fraudReview', <FraudReviewPage />) },
      { path: 'reconciliation', element: guarded('reconciliation', <ReconciliationPage />) },
      { path: 'events', element: guarded('events', <EventsPage />) },
      { path: 'health', element: guarded('health', <HealthPage />) },
      { path: 'audit', element: guarded('audit', <AuditLogsPage />) },
      { path: 'admin/settings', element: guarded('adminSettings', <AdminSettingsPage />) },
      { path: 'admin/simulations', element: guarded('simulations', <SimulationPage />) },
      { path: 'notifications', element: guarded('notifications', <NotificationsPage />) },
      { path: '*', element: <NotFoundPage /> },
    ],
  },
])
