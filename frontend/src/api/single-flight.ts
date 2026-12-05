/**
 * Single-flight helper: concurrent callers share one in-flight promise.
 * Tekil uçuş: eşzamanlı çağrılar aynı devam eden promise'i paylaşır.
 *
 * Used for the token refresh so that N requests failing with TOKEN_EXPIRED at the same time
 * trigger exactly one POST /auth/refresh (refresh tokens are single-use because of rotation).
 */
export function singleFlight<T>(fn: () => Promise<T>): () => Promise<T> {
  let inflight: Promise<T> | null = null
  return () => {
    if (!inflight) {
      inflight = fn().finally(() => {
        inflight = null
      })
    }
    return inflight
  }
}
