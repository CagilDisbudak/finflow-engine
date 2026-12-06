/** Ledger helpers (BigInt minor units, never floats). / Defter yardımcıları. */
import type { LedgerEntry } from '@/api/types'
import { addAmounts, compareAmounts } from './money'

/** Sums debit and credit lines of an entry and checks INV-1 (Σ debits = Σ credits). */
export function entryTotals(entry: LedgerEntry): { debits: string; credits: string; balanced: boolean } {
  let debits = '0.00'
  let credits = '0.00'
  for (const l of entry.lines) {
    if (l.direction === 'DEBIT') debits = addAmounts(debits, l.amount)
    else credits = addAmounts(credits, l.amount)
  }
  return { debits, credits, balanced: compareAmounts(debits, credits) === 0 }
}

export interface CurrencyTotals {
  currency: string
  debits: string
  credits: string
  balanced: boolean
}

/** Totals per currency – a cross-currency entry must balance in each one (INV-1). / Para birimi bazında toplamlar. */
export function entryTotalsByCurrency(entry: LedgerEntry): CurrencyTotals[] {
  const map = new Map<string, { debits: string; credits: string }>()
  for (const l of entry.lines) {
    const ccy = l.currency ?? entry.currency
    const t = map.get(ccy) ?? { debits: '0.00', credits: '0.00' }
    if (l.direction === 'DEBIT') t.debits = addAmounts(t.debits, l.amount)
    else t.credits = addAmounts(t.credits, l.amount)
    map.set(ccy, t)
  }
  return [...map.entries()].map(([currency, t]) => ({ currency, ...t, balanced: compareAmounts(t.debits, t.credits) === 0 }))
}

