/**
 * Consistent colours for every status family (payment, risk, saga, …).
 * Tüm durum aileleri için tutarlı renkler.
 *
 * Tone → Tailwind classes. Status colour never carries meaning alone: badges always show a label
 * (and lifecycle nodes a text), which keeps them accessible for colour-blind users.
 */
export type Tone = 'neutral' | 'info' | 'progress' | 'violet' | 'indigo' | 'success' | 'warning' | 'serious' | 'danger' | 'muted' | 'teal'

// "Ink & Mint": every in-flight state shares the teal "flow" family; mint = settled. / Akıştaki durumlar teal, tamamlanan nane yeşili.
export const TONE_CLASSES: Record<Tone, string> = {
  neutral: 'bg-stone-100 text-stone-700 border-stone-200 dark:bg-stone-800/70 dark:text-stone-200 dark:border-stone-700',
  info: 'bg-teal-50 text-teal-800 border-teal-200 dark:bg-teal-950/50 dark:text-teal-300 dark:border-teal-900',
  progress: 'bg-teal-50 text-teal-800 border-teal-200 dark:bg-teal-950/50 dark:text-teal-300 dark:border-teal-900',
  violet: 'bg-teal-50 text-teal-800 border-teal-200 dark:bg-teal-950/50 dark:text-teal-300 dark:border-teal-900',
  indigo: 'bg-teal-50 text-teal-800 border-teal-200 dark:bg-teal-950/50 dark:text-teal-300 dark:border-teal-900',
  success: 'bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-950/50 dark:text-emerald-300 dark:border-emerald-900',
  teal: 'bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-950/50 dark:text-emerald-300 dark:border-emerald-900',
  warning: 'bg-amber-50 text-amber-800 border-amber-200 dark:bg-amber-950/50 dark:text-amber-300 dark:border-amber-900',
  serious: 'bg-orange-50 text-orange-800 border-orange-200 dark:bg-orange-950/50 dark:text-orange-300 dark:border-orange-900',
  danger: 'bg-red-50 text-red-700 border-red-200 dark:bg-red-950/50 dark:text-red-300 dark:border-red-900',
  muted: 'bg-stone-100 text-stone-500 border-stone-200 dark:bg-stone-800/70 dark:text-stone-400 dark:border-stone-700',
}

/** Solid dot/fill colours for the same tones (lifecycle nodes, timelines). */
export const TONE_DOT: Record<Tone, string> = {
  neutral: 'bg-stone-400',
  info: 'bg-teal-500',
  progress: 'bg-teal-500',
  violet: 'bg-teal-500',
  indigo: 'bg-teal-500',
  success: 'bg-emerald-500',
  teal: 'bg-emerald-500',
  warning: 'bg-amber-500',
  serious: 'bg-orange-500',
  danger: 'bg-red-500',
  muted: 'bg-stone-300 dark:bg-stone-600',
}

export type StatusKind =
  | 'payment'
  | 'risk'
  | 'account'
  | 'saga'
  | 'step'
  | 'alert'
  | 'decision'
  | 'check'
  | 'discrepancy'
  | 'health'
  | 'circuit'
  | 'simulation'
  | 'outcome'
  | 'notification'

const MAP: Record<StatusKind, Record<string, Tone>> = {
  payment: {
    CREATED: 'neutral',
    VALIDATING: 'info',
    FRAUD_CHECK: 'violet',
    FUNDS_RESERVED: 'indigo',
    PROCESSING: 'progress',
    COMPLETED: 'success',
    FAILED: 'danger',
    CANCELLED: 'muted',
    REVERSING: 'warning',
    REVERSED: 'serious',
  },
  risk: { LOW: 'success', MEDIUM: 'warning', HIGH: 'serious', CRITICAL: 'danger' },
  account: { ACTIVE: 'success', FROZEN: 'info', CLOSED: 'muted' },
  saga: {
    RUNNING: 'progress',
    AWAITING_REVIEW: 'warning',
    COMPENSATING: 'warning',
    COMPLETED: 'success',
    FAILED: 'danger',
    CANCELLED: 'muted',
    STUCK: 'danger',
  },
  step: {
    STARTED: 'progress',
    SUCCEEDED: 'success',
    FAILED: 'danger',
    COMPENSATED: 'warning',
    RETRIED: 'serious',
    IGNORED: 'muted',
  },
  alert: { OPEN: 'warning', APPROVED: 'success', REJECTED: 'danger', AUTO_APPROVED: 'teal', AUTO_REJECTED: 'danger' },
  decision: { APPROVE: 'success', REVIEW: 'warning', REJECT: 'danger' },
  check: { PASS: 'success', FAIL: 'danger', ERROR: 'serious' },
  discrepancy: { OPEN: 'warning', ACKNOWLEDGED: 'info', RESOLVED: 'success' },
  health: { ok: 'success', up: 'success', degraded: 'warning', down: 'danger', error: 'danger', unavailable: 'danger' },
  circuit: { CLOSED: 'success', HALF_OPEN: 'warning', OPEN: 'danger' },
  simulation: { RUNNING: 'progress', PASSED: 'success', FAILED: 'danger' },
  outcome: { SUCCESS: 'success', FAILURE: 'danger', DENIED: 'serious' },
  notification: { SENT: 'success', PENDING: 'warning', FAILED: 'danger', READ: 'muted' },
}

export function toneFor(kind: StatusKind, value: string | null | undefined): Tone {
  if (!value) return 'neutral'
  return MAP[kind][value] ?? MAP[kind][value.toUpperCase()] ?? MAP[kind][value.toLowerCase()] ?? 'neutral'
}

export const TERMINAL_PAYMENT_STATUSES = new Set(['COMPLETED', 'FAILED', 'CANCELLED', 'REVERSED'])

export function isTerminalPaymentStatus(status: string | null | undefined): boolean {
  return !!status && TERMINAL_PAYMENT_STATUSES.has(status)
}

/** Statuses from which cancellation can be requested (ARCHITECTURE.md §5). */
export const CANCELLABLE_PAYMENT_STATUSES = new Set(['CREATED', 'VALIDATING', 'FRAUD_CHECK', 'FUNDS_RESERVED'])
