/** Payments table (history, dashboard, account detail). / Ödeme tablosu. */
import { ArrowDownLeft, ArrowLeftRight, ArrowUpRight } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import type { Payment } from '@/api/types'
import { MoneyText } from '@/components/common/money'
import { StatusBadge } from '@/components/common/status-badge'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { formatDateTime, shortId } from '@/lib/format'

type Direction = 'in' | 'out' | 'internal' | null

function paymentDirection(p: Payment, own?: Set<string>): Direction {
  if (!own) return null
  const src = !!p.source_account_id && own.has(p.source_account_id)
  const dst = !!p.destination_account_id && own.has(p.destination_account_id)
  if (src && dst) return 'internal'
  if (src) return 'out'
  if (dst) return 'in'
  return null
}

export function PaymentsTable({ payments, ownAccountIds, compact }: { payments: Payment[]; ownAccountIds?: Set<string>; compact?: boolean }) {
  const { t, i18n } = useTranslation()
  const navigate = useNavigate()
  return (
    <div className="overflow-x-auto">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>{t('payment.createdAt')}</TableHead>
            <TableHead>{t('payment.type')}</TableHead>
            {!compact ? <TableHead>{t('payment.id')}</TableHead> : null}
            <TableHead>{t('payment.description')}</TableHead>
            <TableHead className="text-right">{t('payment.amount')}</TableHead>
            <TableHead>{t('common.status')}</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {payments.map((p) => {
            const dir = paymentDirection(p, ownAccountIds)
            return (
              <TableRow
                key={p.id}
                className="cursor-pointer"
                onClick={(e) => {
                  if ((e.target as HTMLElement).closest('a')) return
                  void navigate(`/payments/${p.id}`)
                }}
              >
                <TableCell className="text-xs whitespace-nowrap tabular">{formatDateTime(p.created_at, i18n.language)}</TableCell>
                <TableCell>
                  <span className="inline-flex items-center gap-2 text-sm font-medium">
                    {dir === 'in' ? (
                      <span className="flex size-6 items-center justify-center rounded-full bg-emerald-50 text-emerald-600 dark:bg-emerald-500/10 dark:text-emerald-400">
                        <ArrowDownLeft className="size-3.5" aria-label={t('payment.incoming')} />
                      </span>
                    ) : null}
                    {dir === 'out' ? (
                      <span className="flex size-6 items-center justify-center rounded-full bg-rose-50 text-rose-600 dark:bg-rose-500/10 dark:text-rose-400">
                        <ArrowUpRight className="size-3.5" aria-label={t('payment.outgoing')} />
                      </span>
                    ) : null}
                    {dir === 'internal' ? (
                      <span className="flex size-6 items-center justify-center rounded-full bg-muted text-muted-foreground">
                        <ArrowLeftRight className="size-3.5" aria-label={t('payment.internal')} />
                      </span>
                    ) : null}
                    {t(`paymentType.${p.payment_type}`)}
                  </span>
                </TableCell>
                {!compact ? (
                  <TableCell>
                    <Link to={`/payments/${p.id}`} className="font-mono text-xs text-primary hover:underline">
                      {shortId(p.id)}
                    </Link>
                  </TableCell>
                ) : null}
                <TableCell className="max-w-[260px] truncate text-sm">
                  {compact ? (
                    <Link to={`/payments/${p.id}`} className="hover:underline">
                      {p.description || t('payment.noDescription')}
                    </Link>
                  ) : (
                    p.description || <span className="text-muted-foreground">{t('payment.noDescription')}</span>
                  )}
                </TableCell>
                <TableCell className="text-right font-medium">
                  <MoneyText amount={dir === 'out' ? `-${p.amount}` : p.amount} currency={p.currency} signed={dir === 'in' || dir === 'out'} />
                </TableCell>
                <TableCell>
                  <StatusBadge kind="payment" value={p.status} />
                </TableCell>
              </TableRow>
            )
          })}
        </TableBody>
      </Table>
    </div>
  )
}
