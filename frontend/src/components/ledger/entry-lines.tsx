/** Debit/credit lines of a journal entry with balance check. / Yevmiye kaydının borç/alacak satırları. */
import { CheckCircle2, XCircle } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import type { LedgerEntry } from '@/api/types'
import { MoneyText } from '@/components/common/money'
import { Table, TableBody, TableCell, TableFooter, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { entryTotalsByCurrency } from '@/lib/ledger'

export function EntryLines({ entry }: { entry: LedgerEntry }) {
  const { t } = useTranslation()
  const totals = entryTotalsByCurrency(entry)
  const balanced = totals.every((x) => x.balanced)
  const lines = [...entry.lines].sort((a, b) => a.line_no - b.line_no)
  return (
    <div className="overflow-x-auto rounded-lg border [&_th]:rounded-none bg-card">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead className="w-12">#</TableHead>
            <TableHead>{t('ledger.accountRef')}</TableHead>
            <TableHead className="text-right">{t('ledger.directions.DEBIT')}</TableHead>
            <TableHead className="text-right">{t('ledger.directions.CREDIT')}</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {lines.map((l) => (
            <TableRow key={l.line_no}>
              <TableCell className="text-muted-foreground tabular">{l.line_no}</TableCell>
              <TableCell className="font-mono text-xs">{l.account_ref}</TableCell>
              <TableCell className="text-right">{l.direction === 'DEBIT' ? <MoneyText amount={l.amount} currency={l.currency ?? entry.currency} /> : ''}</TableCell>
              <TableCell className="text-right">{l.direction === 'CREDIT' ? <MoneyText amount={l.amount} currency={l.currency ?? entry.currency} /> : ''}</TableCell>
            </TableRow>
          ))}
        </TableBody>
        <TableFooter>
          {totals.map((tot, i) => (
            <TableRow key={tot.currency}>
              <TableCell colSpan={2} className="text-xs">
                {i === 0 ? (
                  <span className={`inline-flex items-center gap-1 ${balanced ? 'text-emerald-700 dark:text-emerald-400' : 'text-red-600'}`}>
                    {balanced ? <CheckCircle2 className="size-3.5" /> : <XCircle className="size-3.5" />}
                    {balanced ? t('ledger.balanced') : t('ledger.unbalanced')}
                  </span>
                ) : null}
              </TableCell>
              <TableCell className="text-right font-semibold">
                <MoneyText amount={tot.debits} currency={tot.currency} />
              </TableCell>
              <TableCell className="text-right font-semibold">
                <MoneyText amount={tot.credits} currency={tot.currency} />
              </TableCell>
            </TableRow>
          ))}
        </TableFooter>
      </Table>
    </div>
  )
}
