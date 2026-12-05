/**
 * Consistent colours for every status family (payment, risk, saga, …).
 * Tüm durum aileleri için tutarlı renkler.
 *
 * Tone → Tailwind classes. Status colour never carries meaning alone: badges always show a label
 * (and lifecycle nodes a text), which keeps them accessible for colour-blind users.
 */
export type Tone = 'neutral' | 'info' | 'progress' | 'violet' | 'indigo' | 'success' | 'warning' | 'serious' | 'danger' | 'muted' | 'teal'

export const TONE_CLASSES: Record<Tone, string> = {
  neutral: 'bg-slate-100 text-slate-700 border-slate-200 dark:bg-slate-800 dark:text-slate-200 dark:border-slate-700',
  info: 'bg-sky-50 text-sky-700 border-sky-200 dark:bg-sky-950/60 dark:text-sky-300 dark:border-sky-900',
  progress: 'bg-cyan-50 text-cyan-800 border-cyan-200 dark:bg-cyan-950/60 dark:text-cyan-300 dark:border-cyan-900',
  violet: 'bg-violet-50 text-violet-700 border-violet-200 dark:bg-violet-950/60 dark:text-violet-300 dark:border-violet-900',
  indigo: 'bg-indigo-50 text-indigo-700 border-indigo-200 dark:bg-indigo-950/60 dark:text-indigo-300 dark:border-indigo-900',
  success: 'bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-950/60 dark:text-emerald-300 dark:border-emerald-900',
  teal: 'bg-teal-50 text-teal-700 border-teal-200 dark:bg-teal-950/60 dark:text-teal-300 dark:border-teal-900',
  warning: 'bg-amber-50 text-amber-800 border-amber-200 dark:bg-amber-950/60 dark:text-amber-300 dark:border-amber-900',
  serious: 'bg-orange-50 text-orange-800 border-orange-200 dark:bg-orange-950/60 dark:text-orange-300 dark:border-orange-900',
  danger: 'bg-rose-50 text-rose-700 border-rose-200 dark:bg-rose-950/60 dark:text-rose-300 dark:border-rose-900',
  muted: 'bg-zinc-100 text-zinc-600 border-zinc-200 dark:bg-zinc-800 dark:text-zinc-300 dark:border-zinc-700',
}

/** Solid dot/fill colours for the same tones (lifecycle nodes, timelines). */
export const TONE_DOT: Record<Tone, string> = {
  neutral: 'bg-slate-400',
  info: 'bg-sky-500',
  progress: 'bg-cyan-500',
  violet: 'bg-violet-500',
  indigo: 'bg-indigo-500',
  success: 'bg-emerald-500',
  teal: 'bg-teal-500',
  warning: 'bg-amber-500',
  serious: 'bg-orange-500',
  danger: 'bg-rose-500',
  muted: 'bg-zinc-400',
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
    AWAITING_REVIEW: 'violet',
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
