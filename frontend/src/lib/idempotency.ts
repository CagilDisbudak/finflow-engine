/**
 * Idempotency-Key lifecycle for money-moving form submissions.
 * Para hareketi yapan form gönderimleri için Idempotency-Key yaşam döngüsü.
 *
 * Policy / Politika:
 *  1. A key is generated once per form submission (crypto.randomUUID).
 *  2. If the attempt ends with an UNKNOWN outcome (network error, timeout, 5xx, 429) and the user
 *     retries the SAME payload, the SAME key is reused – the server either replays the stored
 *     response (`Idempotent-Replayed: true`) or processes it for the first time. No duplicates.
 *  3. A success or a definitive business error (4xx) ends the submission: the next submit gets a
 *     new key.
 *  4. If the payload changes, a new key is generated (reusing it would yield
 *     409 IDEMPOTENCY_KEY_REUSED).
 */

export type AttemptOutcome = 'success' | 'retryable-failure' | 'final-failure'

export interface AcquiredKey {
  key: string
  /** True when the key is being reused for a safe retry. */
  reused: boolean
  /** 1 for the first attempt with this key, 2+ for retries. */
  attempt: number
}

/** Deterministic JSON (sorted object keys) used to compare payloads. */
export function stableStringify(value: unknown): string {
  if (value === undefined) return 'undefined'
  if (value === null || typeof value !== 'object') return JSON.stringify(value)
  if (Array.isArray(value)) return `[${value.map(stableStringify).join(',')}]`
  const entries = Object.entries(value as Record<string, unknown>)
    .filter(([, v]) => v !== undefined)
    .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))
  return `{${entries.map(([k, v]) => `${JSON.stringify(k)}:${stableStringify(v)}`).join(',')}}`
}

export class IdempotencyKeyManager {
  private current: { key: string; fingerprint: string; attempts: number; pendingRetry: boolean } | null = null
  private readonly generate: () => string

  constructor(generate: () => string = () => crypto.randomUUID()) {
    this.generate = generate
  }

  /** Returns the key to send for this payload (new or safely reused). */
  acquire(payload: unknown): AcquiredKey {
    const fingerprint = stableStringify(payload)
    if (this.current && this.current.pendingRetry && this.current.fingerprint === fingerprint) {
      this.current.attempts += 1
      this.current.pendingRetry = false
      return { key: this.current.key, reused: true, attempt: this.current.attempts }
    }
    this.current = { key: this.generate(), fingerprint, attempts: 1, pendingRetry: false }
    return { key: this.current.key, reused: false, attempt: 1 }
  }

  /** Records the outcome of the attempt that used the current key. */
  settle(outcome: AttemptOutcome): void {
    if (!this.current) return
    if (outcome === 'retryable-failure') {
      this.current.pendingRetry = true
    } else {
      // Keep the key visible (for display) but never reuse it.
      this.current.pendingRetry = false
      this.current.fingerprint = `settled:${this.current.key}`
    }
  }

  /** The key of the last/current submission (for display), if any. */
  get currentKey(): string | null {
    return this.current?.key ?? null
  }

  /** True when the next submit of the same payload will reuse the current key. */
  get hasPendingRetry(): boolean {
    return this.current?.pendingRetry ?? false
  }

  /** Whether `payload` would reuse the current key. */
  wouldReuse(payload: unknown): boolean {
    return !!this.current && this.current.pendingRetry && this.current.fingerprint === stableStringify(payload)
  }

  reset(): void {
    this.current = null
  }
}
