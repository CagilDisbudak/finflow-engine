/**
 * Event-sourced account balance with time travel (reporting read model, ADR-0010).
 * Zamanda yolculuklu, olay kaynaklı hesap bakiyesi (raporlama okuma modeli, ADR-0010).
 */
import { useQuery } from '@tanstack/react-query'
import { History, RotateCcw } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { isApiError } from '@/api/errors'
import { reportsApi } from '@/api/services/reporting'
import type { Account, AccountStreamEvent } from '@/api/types'
import { MoneyText } from '@/components/common/money'
import { EmptyState, ErrorState, TableSkeleton } from '@/components/common/states'
import { StatusBadge } from '@/components/common/status-badge'
import { Button } from '@/components/ui/button'
import { Card, CardAction, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { formatDateTime } from '@/lib/format'

/** ``datetime-local`` value (local time) → ISO instant. / Yerel saat → ISO an. */
function toIso(local: string): string | undefined {
  if (!local) return undefined
  const d = new Date(local)
  return Number.isNaN(d.getTime()) ? undefined : d.toISOString()
}

function signed(e: AccountStreamEvent): string {
  return e.kind === 'DEBITED' || e.kind === 'RESERVED' ? `-${e.amount}` : e.amount
}

export function EventSourcedCard({ account }: { account: Account }) {
  const { t, i18n } = useTranslation()
  const [at, setAt] = useState('')
  const iso = toIso(at)
  const state = useQuery({
    queryKey: ['reports', 'account-state', account.id, iso ?? 'now'],
    queryFn: () => reportsApi.accountState(account.id, iso),
    retry: false,
    refetchInterval: iso ? false : 15_000,
  })
  const events = useQuery({
    queryKey: ['reports', 'account-events', account.id],
    queryFn: () => reportsApi.accountEvents(account.id, 8),
    retry: false,
    refetchInterval: 15_000,
  })
  const notFound = isApiError(state.error) && state.error.status === 404
  const s = state.data
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base">
          <History className="size-4" aria-hidden /> {t('accounts.eventSourced.title')}
        </CardTitle>
        <CardDescription>{t('accounts.eventSourced.hint')}</CardDescription>
        <CardAction className="flex items-end gap-2">
          <div className="grid gap-1">
            <Label htmlFor="es-at" className="text-xs text-muted-foreground">{t('accounts.eventSourced.at')}</Label>
            <Input id="es-at" type="datetime-local" className="h-8 w-52" value={at} onChange={(e) => setAt(e.target.value)} />
          </div>
          <Button size="sm" variant="outline" disabled={!at} onClick={() => setAt('')}>
            <RotateCcw /> {t('accounts.eventSourced.now')}
          </Button>
        </CardAction>
      </CardHeader>
      <CardContent className="space-y-5">
        {state.isPending ? (
          <TableSkeleton rows={2} cols={3} />
        ) : notFound ? (
          <EmptyState title={t('accounts.eventSourced.empty')} />
        ) : state.isError ? (
          <ErrorState error={state.error} onRetry={() => void state.refetch()} compact />
        ) : s ? (
          <div className="space-y-3">
            <dl className="grid gap-3 sm:grid-cols-3">
              {[
                [t('accounts.total'), s.balance],
                [t('accounts.available'), s.available],
                [t('accounts.reserved'), s.reserved],
              ].map(([label, value]) => (
                <div key={label} className="rounded-lg border p-3">
                  <dt className="text-xs text-muted-foreground">{label}</dt>
                  <dd className="mt-1 text-lg font-semibold">
                    <MoneyText amount={value} currency={s.currency ?? account.currency} />
                  </dd>
                </div>
              ))}
            </dl>
            <p className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
              <span>
                {t('accounts.eventSourced.version')}: <span className="tabular font-medium text-foreground">{s.version}</span>
              </span>
              <span>
                {s.snapshot_seq > 0
                  ? t('accounts.eventSourced.replay', { seq: s.snapshot_seq, count: s.events_replayed })
                  : t('accounts.eventSourced.replayFull', { count: s.events_replayed })}
              </span>
              {s.status ? (
                <span className="flex items-center gap-1">
                  {t('accounts.eventSourced.status')}: <StatusBadge kind="account" value={s.status} />
                </span>
              ) : null}
            </p>
          </div>
        ) : null}
        <div>
          <p className="mb-2 text-sm font-medium">{t('accounts.eventSourced.recent')}</p>
          {events.isPending ? (
            <TableSkeleton rows={3} cols={5} />
          ) : events.data && events.data.items.length > 0 ? (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead className="w-12">{t('accounts.eventSourced.seq')}</TableHead>
                  <TableHead>{t('accounts.eventSourced.kind')}</TableHead>
                  <TableHead className="text-right">{t('payment.amount')}</TableHead>
                  <TableHead>{t('accounts.eventSourced.source')}</TableHead>
                  <TableHead>{t('common.createdAt')}</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {events.data.items.map((e) => (
                  <TableRow key={e.seq}>
                    <TableCell className="tabular text-xs">{e.seq}</TableCell>
                    <TableCell className="text-xs font-medium" title={e.reason ?? undefined}>{t(`accounts.eventSourced.kinds.${e.kind}`)}</TableCell>
                    <TableCell className="text-right">
                      {e.kind === 'OPENED' || e.kind === 'STATUS' ? (
                        <span className="text-xs text-muted-foreground">{e.status ?? '—'}</span>
                      ) : (
                        <MoneyText amount={signed(e)} currency={e.currency ?? account.currency} signed />
                      )}
                    </TableCell>
                    <TableCell className="font-mono text-xs">{e.source_event_type}</TableCell>
                    <TableCell className="whitespace-nowrap text-xs">{formatDateTime(e.occurred_at, i18n.language, true)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          ) : (
            <EmptyState title={t('accounts.eventSourced.empty')} />
          )}
        </div>
      </CardContent>
    </Card>
  )
}
