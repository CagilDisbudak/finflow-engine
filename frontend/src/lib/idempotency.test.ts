import { describe, expect, it } from 'vitest'
import { IdempotencyKeyManager, stableStringify } from './idempotency'

function sequentialIds() {
  let n = 0
  return () => `key-${++n}`
}

const payload = { source_account_id: 'a', destination_account_id: 'b', amount: '10.00', currency: 'USD', description: 'Rent', scheduled_for: null }

describe('stableStringify', () => {
  it('is independent of key order', () => {
    expect(stableStringify({ b: 1, a: { d: 2, c: [1, 2] } })).toBe(stableStringify({ a: { c: [1, 2], d: 2 }, b: 1 }))
  })
})

describe('IdempotencyKeyManager', () => {
  it('generates one key per submission', () => {
    const m = new IdempotencyKeyManager(sequentialIds())
    const first = m.acquire(payload)
    expect(first).toEqual({ key: 'key-1', reused: false, attempt: 1 })
    m.settle('success')
    expect(m.acquire(payload).key).toBe('key-2')
  })

  it('reuses the same key when retrying the same payload after an unknown outcome', () => {
    const m = new IdempotencyKeyManager(sequentialIds())
    const first = m.acquire(payload)
    m.settle('retryable-failure') // network error / timeout / 5xx
    expect(m.hasPendingRetry).toBe(true)
    expect(m.wouldReuse({ ...payload })).toBe(true)
    const retry = m.acquire({ ...payload })
    expect(retry).toEqual({ key: first.key, reused: true, attempt: 2 })
    m.settle('retryable-failure')
    expect(m.acquire(payload)).toEqual({ key: first.key, reused: true, attempt: 3 })
  })

  it('issues a new key when the payload changes (avoids 409 IDEMPOTENCY_KEY_REUSED)', () => {
    const m = new IdempotencyKeyManager(sequentialIds())
    m.acquire(payload)
    m.settle('retryable-failure')
    expect(m.wouldReuse({ ...payload, amount: '11.00' })).toBe(false)
    expect(m.acquire({ ...payload, amount: '11.00' })).toEqual({ key: 'key-2', reused: false, attempt: 1 })
  })

  it('never reuses a key after a definitive business error', () => {
    const m = new IdempotencyKeyManager(sequentialIds())
    m.acquire(payload)
    m.settle('final-failure') // e.g. 422 INSUFFICIENT_FUNDS
    expect(m.currentKey).toBe('key-1')
    expect(m.acquire(payload).key).toBe('key-2')
  })

  it('uses crypto.randomUUID by default', () => {
    const m = new IdempotencyKeyManager()
    const { key } = m.acquire(payload)
    expect(key).toMatch(/^[0-9a-f-]{36}$/)
    expect(key.length).toBeGreaterThanOrEqual(8) // contract: 8–128 chars
  })

  it('reset() forgets the pending key', () => {
    const m = new IdempotencyKeyManager(sequentialIds())
    m.acquire(payload)
    m.settle('retryable-failure')
    m.reset()
    expect(m.currentKey).toBeNull()
    expect(m.acquire(payload).reused).toBe(false)
  })
})
