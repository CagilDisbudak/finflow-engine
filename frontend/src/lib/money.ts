/**
 * Money helpers – amounts are decimal STRINGS end-to-end.
 * Para yardımcıları – tutarlar baştan sona ondalık METİN olarak taşınır.
 *
 * Rules / Kurallar:
 *  - never use JS floating point arithmetic on amounts (no `+`, `-`, `*` on Number(amount));
 *  - arithmetic/comparison is done on integer minor units with BigInt;
 *  - formatting passes the decimal string straight to Intl.NumberFormat (exact, no float rounding).
 */
import type { Currency, Money } from '@/api/types'

/** Accepted input format for amounts sent to the API. */
export const AMOUNT_REGEX = /^\d{1,10}(\.\d{1,2})?$/

/** Maximum single amount (ARCHITECTURE.md §3). */
export const MAX_AMOUNT = '1000000000.00'
/** Maximum simulated deposit for customers (docs/api.md). */
export const MAX_CUSTOMER_DEPOSIT = '50000.00'

export type AmountError = 'required' | 'format' | 'positive' | 'max'

/** Parses a decimal string (optionally signed, any number of decimals ≤ 2 kept) to minor units. */
export function toMinorUnits(amount: Money): bigint {
  const trimmed = amount.trim()
  const match = /^(-)?(\d+)(?:\.(\d+))?$/.exec(trimmed)
  if (!match) throw new Error(`Invalid amount: ${amount}`)
  const [, sign, whole = '0', fraction = ''] = match
  // Values with more than 2 decimals (NUMERIC(20,4) "1.2300") are truncated toward zero;
  // supported currencies have 2 minor digits so the extra digits are always zero in practice.
  const minor = BigInt(whole) * 100n + BigInt((fraction + '00').slice(0, 2))
  return sign ? -minor : minor
}

/** Converts minor units back to a canonical 2-decimal string ("1234.50"). */
export function fromMinorUnits(minor: bigint): Money {
  const negative = minor < 0n
  const abs = negative ? -minor : minor
  const whole = abs / 100n
  const fraction = (abs % 100n).toString().padStart(2, '0')
  return `${negative ? '-' : ''}${whole.toString()}.${fraction}`
}

/** Canonical 2-decimal form of a valid amount string: "12.5" → "12.50". */
export function normalizeAmount(amount: Money): Money {
  return fromMinorUnits(toMinorUnits(amount))
}

export function compareAmounts(a: Money, b: Money): -1 | 0 | 1 {
  const x = toMinorUnits(a)
  const y = toMinorUnits(b)
  return x < y ? -1 : x > y ? 1 : 0
}

export function subtractAmounts(a: Money, b: Money): Money {
  return fromMinorUnits(toMinorUnits(a) - toMinorUnits(b))
}

export function addAmounts(a: Money, b: Money): Money {
  return fromMinorUnits(toMinorUnits(a) + toMinorUnits(b))
}

export function isZeroAmount(a: Money | null | undefined): boolean {
  if (!a) return true
  try {
    return toMinorUnits(a) === 0n
  } catch {
    return false
  }
}

export function isNegativeAmount(a: Money): boolean {
  try {
    return toMinorUnits(a) < 0n
  } catch {
    return false
  }
}

/**
 * Validates a user-entered amount.
 * Returns null when valid, otherwise an error code (translated by the caller).
 */
export function validateAmount(input: string, max: Money = MAX_AMOUNT): AmountError | null {
  const value = input.trim()
  if (!value) return 'required'
  if (!AMOUNT_REGEX.test(value)) return 'format'
  const minor = toMinorUnits(value)
  if (minor <= 0n) return 'positive'
  if (minor > toMinorUnits(max)) return 'max'
  return null
}

export function intlLocale(language: string): string {
  return language.startsWith('tr') ? 'tr-TR' : 'en-US'
}

const formatterCache = new Map<string, Intl.NumberFormat>()

function currencyFormatter(locale: string, currency: string, signDisplay: 'auto' | 'exceptZero'): Intl.NumberFormat {
  const key = `${locale}|${currency}|${signDisplay}`
  let f = formatterCache.get(key)
  if (!f) {
    f = new Intl.NumberFormat(locale, {
      style: 'currency',
      currency,
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
      signDisplay,
    })
    formatterCache.set(key, f)
  }
  return f
}

/**
 * Formats a decimal string as currency for DISPLAY ONLY.
 * Intl.NumberFormat (ES2023) accepts numeric strings and formats them exactly,
 * so no float conversion/rounding happens here.
 */
export function formatMoney(
  amount: Money | null | undefined,
  currency: Currency | string,
  language = 'en',
  options: { signed?: boolean } = {},
): string {
  if (amount === null || amount === undefined || amount === '') return '—'
  const trimmed = String(amount).trim()
  if (!/^-?\d+(\.\d+)?$/.test(trimmed)) return String(amount)
  try {
    const formatter = currencyFormatter(intlLocale(language), currency, options.signed ? 'exceptZero' : 'auto')
    return formatter.format(trimmed as Intl.StringNumericLiteral)
  } catch {
    return `${trimmed} ${currency}`
  }
}

/** Display-only conversion for charts (Recharts needs numbers). Never use for arithmetic. */
export function amountToChartNumber(amount: Money | number | null | undefined): number {
  if (amount === null || amount === undefined) return 0
  if (typeof amount === 'number') return amount
  const n = Number(amount)
  return Number.isFinite(n) ? n : 0
}
