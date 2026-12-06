/** FX display helpers. / Döviz gösterim yardımcıları. */
import type { FxQuote } from '@/api/types'

/** Trim trailing zeros of a rate for display (0.91540000 → 0.9154). / Kuru sade gösterir. */
export function displayRate(rate: string): string {
  return rate.includes('.') ? rate.replace(/0+$/, '').replace(/\.$/, '') : rate
}

/** True when there is no quote or its price guarantee has run out. / Teklif yoksa veya süresi dolduysa. */
export function isQuoteExpired(quote?: FxQuote): boolean {
  return !quote || new Date(quote.expires_at).getTime() <= Date.now()
}
