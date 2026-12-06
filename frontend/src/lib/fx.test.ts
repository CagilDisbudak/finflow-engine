import { describe, expect, it } from 'vitest'
import type { FxQuote } from '@/api/types'
import { displayRate, isQuoteExpired } from './fx'

const quote = (secondsFromNow: number): FxQuote => ({
  id: 'q1', source_currency: 'USD', destination_currency: 'EUR', source_amount: '100.00', destination_amount: '91.54',
  rate: '0.91540000', mid_rate: '0.92000000', spread_bps: 50, fx_revenue: '0.46',
  expires_at: new Date(Date.now() + secondsFromNow * 1000).toISOString(), created_at: new Date().toISOString(),
})

describe('fx helpers / döviz yardımcıları', () => {
  it('trims trailing zeros of rates without touching integers', () => {
    expect(displayRate('0.91540000')).toBe('0.9154')
    expect(displayRate('34.50000000')).toBe('34.5')
    expect(displayRate('1.00000000')).toBe('1')
    expect(displayRate('12')).toBe('12')
  })

  it('treats a missing or past quote as expired', () => {
    expect(isQuoteExpired(undefined)).toBe(true)
    expect(isQuoteExpired(quote(-1))).toBe(true)
    expect(isQuoteExpired(quote(30))).toBe(false)
  })
})
