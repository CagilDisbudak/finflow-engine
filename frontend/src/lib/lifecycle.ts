/**
 * Payment lifecycle graph (ARCHITECTURE.md §5) and path extraction from status_history.
 * Ödeme yaşam döngüsü grafiği ve status_history'den izlenen yolun çıkarılması.
 */
import type { PaymentStatus, StatusHistoryEntry } from '@/api/types'

export interface LifecycleEdge {
  from: PaymentStatus
  to: PaymentStatus
  /** i18n key suffix for an edge annotation (e.g. "depositOnly"). */
  note?: 'depositOnly' | 'reversalFailed'
}

export const LIFECYCLE_EDGES: readonly LifecycleEdge[] = [
  { from: 'CREATED', to: 'VALIDATING' },
  { from: 'CREATED', to: 'CANCELLED' },
  { from: 'VALIDATING', to: 'FRAUD_CHECK' },
  { from: 'VALIDATING', to: 'FAILED' },
  { from: 'VALIDATING', to: 'CANCELLED' },
  { from: 'FRAUD_CHECK', to: 'FUNDS_RESERVED' },
  { from: 'FRAUD_CHECK', to: 'PROCESSING', note: 'depositOnly' },
  { from: 'FRAUD_CHECK', to: 'FAILED' },
  { from: 'FRAUD_CHECK', to: 'CANCELLED' },
  { from: 'FUNDS_RESERVED', to: 'PROCESSING' },
  { from: 'FUNDS_RESERVED', to: 'FAILED' },
  { from: 'FUNDS_RESERVED', to: 'CANCELLED' },
  { from: 'PROCESSING', to: 'COMPLETED' },
  { from: 'PROCESSING', to: 'FAILED' },
  { from: 'COMPLETED', to: 'REVERSING' },
  { from: 'REVERSING', to: 'REVERSED' },
  { from: 'REVERSING', to: 'COMPLETED', note: 'reversalFailed' },
]

export function edgeId(from: string, to: string): string {
  return `${from}->${to}`
}

export interface TakenPath {
  /** Statuses visited, in order (with repeats removed when consecutive). */
  visited: PaymentStatus[]
  visitedSet: Set<PaymentStatus>
  /** Edge ids actually traversed. */
  edges: Set<string>
  /** Transitions recorded that are not in the official graph (shown as warnings). */
  unexpected: Array<{ from: PaymentStatus | null; to: PaymentStatus }>
}

const KNOWN_EDGES = new Set(LIFECYCLE_EDGES.map((e) => edgeId(e.from, e.to)))

/** Builds the path taken from the (chronological) status history. */
export function pathFromHistory(history: readonly StatusHistoryEntry[] | undefined, current?: PaymentStatus): TakenPath {
  const sorted = [...(history ?? [])].sort((a, b) => a.created_at.localeCompare(b.created_at))
  const visited: PaymentStatus[] = []
  const edges = new Set<string>()
  const unexpected: TakenPath['unexpected'] = []
  for (const h of sorted) {
    if (h.from_status && h.from_status !== h.to_status) {
      const id = edgeId(h.from_status, h.to_status)
      if (KNOWN_EDGES.has(id)) edges.add(id)
      else unexpected.push({ from: h.from_status, to: h.to_status })
    }
    if (visited[visited.length - 1] !== h.to_status) visited.push(h.to_status)
  }
  if (current && visited[visited.length - 1] !== current) visited.push(current)
  return { visited, visitedSet: new Set(visited), edges, unexpected }
}

/** Swim-lanes for saga visualisation (participating services). */
export const SWIM_LANES = ['payment', 'orchestrator', 'account', 'fraud', 'ledger', 'notification'] as const
export type SwimLane = (typeof SWIM_LANES)[number]

/** Step → lane fallback when a step's `service` is missing or unknown (ARCHITECTURE.md §6.1). */
const STEP_LANE: Record<string, SwimLane> = {
  VALIDATE_ACCOUNTS: 'account',
  FRAUD_CHECK: 'fraud',
  AWAITING_REVIEW: 'fraud',
  RESERVE_FUNDS: 'account',
  POST_LEDGER: 'ledger',
  POST_REVERSAL: 'ledger',
  CAPTURE_FUNDS: 'account',
  CREDIT_FUNDS: 'account',
  RELEASE_FUNDS: 'account',
  COMPLETE: 'payment',
  NOTIFY: 'notification',
}

/** Maps "account-service" / "ledger" / step name to a swim-lane. */
export function laneFor(service: string | null | undefined, step?: string): SwimLane {
  const s = (service ?? '').toLowerCase().replace(/[-_]?service$/, '').replace(/^finflow[-_]/, '')
  if ((SWIM_LANES as readonly string[]).includes(s)) return s as SwimLane
  if (s === 'transaction-orchestrator' || s === 'saga') return 'orchestrator'
  if (step && STEP_LANE[step]) return STEP_LANE[step]
  return 'orchestrator'
}
