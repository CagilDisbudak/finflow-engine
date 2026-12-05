/**
 * Role-based capabilities (ARCHITECTURE.md §10.3 authorization matrix).
 * Rol tabanlı yetkiler (ARCHITECTURE.md §10.3 yetki matrisi).
 *
 * The backend is the authority (object-level checks, 404 on foreign objects); the UI only hides
 * what a role can never do so that every visible button is actually usable.
 */
import { ROLES, type Role } from '@/api/types'

const ALL: readonly Role[] = ROLES
const STAFF: readonly Role[] = ['OPERATOR', 'FRAUD_ANALYST', 'AUDITOR', 'ADMIN']
const OPS_READERS: readonly Role[] = ['OPERATOR', 'AUDITOR', 'ADMIN']

export const CAPABILITIES = {
  /** Customer-only self-service. */
  ownBanking: ['CUSTOMER'],
  viewAnyAccount: STAFF,
  createAccount: ['CUSTOMER'],
  freezeAccount: ['OPERATOR', 'ADMIN'],
  closeAnyAccount: ['OPERATOR', 'ADMIN'],
  createTransfer: ['CUSTOMER'],
  withdraw: ['CUSTOMER'],
  deposit: ['CUSTOMER', 'OPERATOR', 'ADMIN'],
  depositToAnyAccount: ['OPERATOR', 'ADMIN'],
  cancelAnyPayment: ['OPERATOR', 'ADMIN'],
  reversePayment: ['OPERATOR', 'ADMIN'],
  /** Refund is allowed for the recipient (owner of the destination account) – a customer. */
  refundPayment: ['CUSTOMER'],
  readFraud: ['FRAUD_ANALYST', 'ADMIN', 'OPERATOR', 'AUDITOR'],
  reviewFraud: ['FRAUD_ANALYST', 'ADMIN'],
  viewFraudAssessment: STAFF,
  viewLedger: ALL,
  viewLedgerAccounts: STAFF,
  viewTrialBalance: OPS_READERS,
  readReconciliation: OPS_READERS,
  manageReconciliation: ['ADMIN'],
  viewAudit: ['AUDITOR', 'ADMIN'],
  viewEvents: OPS_READERS,
  viewHealth: OPS_READERS,
  viewSagas: OPS_READERS,
  retrySaga: ['ADMIN'],
  /** /dashboard/kafka-lag, /sagas/stats, /fraud/stats, staff reports. */
  viewStaffMetrics: STAFF,
  manageUsers: ['ADMIN'],
  manageSettings: ['ADMIN'],
  runSimulations: ['ADMIN'],
  viewNotifications: ALL,
} as const satisfies Record<string, readonly Role[]>

export type Capability = keyof typeof CAPABILITIES

export function can(role: Role | null | undefined, capability: Capability): boolean {
  if (!role) return false
  return (CAPABILITIES[capability] as readonly Role[]).includes(role)
}

export function isStaff(role: Role | null | undefined): boolean {
  return !!role && STAFF.includes(role)
}

/** Route id → roles allowed (single source of truth for router guards and the sidebar). */
export const ROUTE_ACCESS = {
  dashboard: ALL,
  accounts: ALL,
  accountDetail: ALL,
  wallets: CAPABILITIES.ownBanking,
  transfer: CAPABILITIES.deposit,
  transactions: ALL,
  paymentDetail: ALL,
  lifecycle: ALL,
  ledger: CAPABILITIES.viewLedger,
  fraud: CAPABILITIES.readFraud,
  fraudReview: CAPABILITIES.readFraud,
  reconciliation: CAPABILITIES.readReconciliation,
  events: CAPABILITIES.viewEvents,
  health: CAPABILITIES.viewHealth,
  audit: CAPABILITIES.viewAudit,
  adminSettings: CAPABILITIES.manageSettings,
  simulations: CAPABILITIES.runSimulations,
  notifications: ALL,
} as const satisfies Record<string, readonly Role[]>

export type RouteId = keyof typeof ROUTE_ACCESS

export function canAccessRoute(role: Role | null | undefined, route: RouteId): boolean {
  if (!role) return false
  return (ROUTE_ACCESS[route] as readonly Role[]).includes(role)
}
