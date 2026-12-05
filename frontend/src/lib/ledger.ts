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
