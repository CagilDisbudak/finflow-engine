import { describe, expect, it } from 'vitest'
import type { StatusHistoryEntry } from '@/api/types'
import { laneFor, pathFromHistory } from './lifecycle'

const h = (from: StatusHistoryEntry['from_status'], to: StatusHistoryEntry['to_status'], at: string): StatusHistoryEntry => ({
  from_status: from,
  to_status: to,
  reason_code: null,
  reason: null,
  actor: 'system',
  saga_step: null,
  created_at: at,
})

describe('pathFromHistory', () => {
  it('orders history chronologically and marks traversed edges', () => {
    const path = pathFromHistory(
      [
        h('VALIDATING', 'FRAUD_CHECK', '2026-12-05T10:00:02Z'),
        h(null, 'CREATED', '2026-12-05T10:00:00Z'),
        h('CREATED', 'VALIDATING', '2026-12-05T10:00:01Z'),
        h('FRAUD_CHECK', 'FAILED', '2026-12-05T10:00:03Z'),
      ],
      'FAILED',
    )
    expect(path.visited).toEqual(['CREATED', 'VALIDATING', 'FRAUD_CHECK', 'FAILED'])
    expect(path.edges.has('FRAUD_CHECK->FAILED')).toBe(true)
    expect(path.edges.has('FRAUD_CHECK->FUNDS_RESERVED')).toBe(false)
    expect(path.unexpected).toEqual([])
  })

  it('flags transitions outside the documented graph', () => {
    const path = pathFromHistory([h('CREATED', 'COMPLETED', '2026-12-05T10:00:00Z')])
    expect(path.unexpected).toHaveLength(1)
  })
})

describe('laneFor', () => {
  it('maps service names and step names to swim-lanes', () => {
    expect(laneFor('account-service')).toBe('account')
    expect(laneFor('ledger')).toBe('ledger')
    expect(laneFor('fraud_service')).toBe('fraud')
    expect(laneFor('', 'POST_LEDGER')).toBe('ledger')
    expect(laneFor(null, 'COMPLETE')).toBe('payment')
    expect(laneFor('unknown-thing')).toBe('orchestrator')
  })
})
