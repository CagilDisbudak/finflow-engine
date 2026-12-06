/**
 * Account detail: balances (operational vs ledger), movements, statement, lifecycle actions.
 * Hesap detayı: bakiyeler (operasyonel ve defter), hareketler, ekstre, yaşam döngüsü işlemleri.
 *
 * Data: GET /accounts/{id}, /accounts/{id}/balance, /accounts/{id}/transactions,
 * /ledger/accounts/{id}/balance, /reports/statements; POST freeze/unfreeze/close.
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, ArrowLeftRight, Ban, BookOpen, History, Landmark, Lock, PiggyBank, Unlock } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { accountsApi } from '@/api/services/accounts'
import { ledgerApi } from '@/api/services/ledger'
import { reportsApi } from '@/api/services/reporting'
import type { Account } from '@/api/types'
import { EventSourcedCard } from '@/components/accounts/event-sourced-card'
import { CopyButton, IdText } from '@/components/common/copy-button'
import { DetailList } from '@/components/common/detail-list'
import { DownloadButtons } from '@/components/common/download-buttons'
import { DateRangeFilter } from '@/components/common/filters'
import { KpiCard } from '@/components/common/kpi-card'
import { MoneyText } from '@/components/common/money'
import { PageHeader } from '@/components/common/page-header'
import { Pagination } from '@/components/common/pagination'
import { ReasonDialog } from '@/components/common/reason-dialog'
import { CardsSkeleton, EmptyState, ErrorState, QueryState } from '@/components/common/states'
import { StatusBadge } from '@/components/common/status-badge'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardAction, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { dayEndIso, dayStartIso, formatDateTime, shortId } from '@/lib/format'
import { compareAmounts, isZeroAmount } from '@/lib/money'
import { can } from '@/lib/permissions'
import { toastSuccess } from '@/lib/toast'
import { useAuth } from '@/providers/auth-context'

type ActionKind = 'freeze' | 'unfreeze' | 'close'

function isoDay(offsetDays: number): string {
  const d = new Date()
  d.setDate(d.getDate() + offsetDays)
  return d.toISOString().slice(0, 10)
}

function Balances({ account }: { account: Account }) {
  const { t, i18n } = useTranslation()
  const balance = useQuery({ queryKey: ['accounts', account.id, 'balance'], queryFn: () => accountsApi.balance(account.id), refetchInterval: 15_000 })
  const ledger = useQuery({ queryKey: ['ledger', 'balance', account.id], queryFn: () => ledgerApi.accountBalance(account.id), retry: false })
  if (balance.isPending) return <CardsSkeleton count={4} />
  if (balance.isError) return <ErrorState error={balance.error} onRetry={() => void balance.refetch()} compact />
  const b = balance.data
  const inSync = ledger.data ? compareAmounts(ledger.data.balance, b.total_balance) === 0 : null
  return (
    <div className="space-y-3">
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <KpiCard label={t('accounts.available')} value={<MoneyText amount={b.available_balance} currency={b.currency} />} hint={t('accounts.asOf', { time: formatDateTime(b.as_of, i18n.language, true) })} />
        <KpiCard label={t('accounts.reserved')} value={<MoneyText amount={b.reserved_balance} currency={b.currency} />} hint={t('accounts.reservedHint')} />
        <KpiCard label={t('accounts.total')} value={<MoneyText amount={b.total_balance} currency={b.currency} />} hint={t('accounts.totalHint')} />
        <KpiCard
          label={t('accounts.ledgerBalance')}
          icon={<BookOpen />}
          tone={inSync === null ? undefined : inSync ? 'good' : 'warn'}
          value={ledger.data ? <MoneyText amount={ledger.data.balance} currency={ledger.data.currency} /> : ledger.isPending ? '…' : '—'}
          hint={
            ledger.data
              ? inSync
                ? t('accounts.ledgerInSync', { count: ledger.data.entry_count })
                : t('accounts.ledgerDiffers')
              : ledger.isError
                ? t('accounts.ledgerUnavailable')
                : t('accounts.ledgerHint')
          }
        />
      </div>
      {account.overdraft_limit && !isZeroAmount(account.overdraft_limit) ? (
        <p className="text-xs text-muted-foreground">
          {t('accounts.overdraft')}: <MoneyText amount={account.overdraft_limit} currency={account.currency} />
        </p>
      ) : null}
    </div>
  )
}

function Movements({ account }: { account: Account }) {
  const { t, i18n } = useTranslation()
  const [page, setPage] = useState(1)
  const [range, setRange] = useState({ from: '', to: '' })
  const filters = { page, page_size: 15, date_from: dayStartIso(range.from), date_to: dayEndIso(range.to) }
  const query = useQuery({ queryKey: ['accounts', account.id, 'movements', filters], queryFn: () => accountsApi.transactions(account.id, filters), placeholderData: (p) => p })
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">{t('accounts.movements')}</CardTitle>
        <CardDescription>{t('accounts.movementsHint')}</CardDescription>
      </CardHeader>
      <CardContent>
        <div className="mb-3 flex flex-wrap items-end gap-3">
          <DateRangeFilter
            from={range.from}
            to={range.to}
            onChange={(r) => {
              setRange(r)
              setPage(1)
            }}
          />
        </div>
        <QueryState query={query} isEmpty={(d) => d.items.length === 0} empty={<EmptyState title={t('accounts.noMovements')} />}>
          {(d) => (
            <>
              <div className="overflow-x-auto">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>{t('common.time')}</TableHead>
                      <TableHead>{t('accounts.movementType')}</TableHead>
                      <TableHead className="text-right">{t('accounts.availableDelta')}</TableHead>
                      <TableHead className="text-right">{t('accounts.reservedDelta')}</TableHead>
                      <TableHead className="text-right">{t('accounts.availableAfter')}</TableHead>
                      <TableHead className="text-right">{t('accounts.reservedAfter')}</TableHead>
                      <TableHead>{t('payment.payment')}</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {d.items.map((m) => (
                      <TableRow key={String(m.id)}>
                        <TableCell className="text-xs whitespace-nowrap tabular">{formatDateTime(m.created_at, i18n.language, true)}</TableCell>
                        <TableCell className="text-xs font-medium">{t(`movementType.${m.movement_type}`, { defaultValue: m.movement_type })}</TableCell>
                        <TableCell className="text-right">
                          <MoneyText amount={m.available_delta} currency={account.currency} signed />
                        </TableCell>
                        <TableCell className="text-right">
                          <MoneyText amount={m.reserved_delta} currency={account.currency} signed />
                        </TableCell>
                        <TableCell className="text-right">
                          <MoneyText amount={m.available_after} currency={account.currency} />
                        </TableCell>
                        <TableCell className="text-right text-muted-foreground">
                          <MoneyText amount={m.reserved_after} currency={account.currency} />
                        </TableCell>
                        <TableCell>
                          {m.payment_id ? (
                            <Link to={`/payments/${m.payment_id}`} className="font-mono text-xs text-primary hover:underline">
                              {shortId(m.payment_id)}
                            </Link>
                          ) : (
                            '—'
                          )}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
              <Pagination page={d.page} pageSize={d.page_size} total={d.total} totalPages={d.total_pages} onPageChange={setPage} />
            </>
          )}
        </QueryState>
      </CardContent>
    </Card>
  )
}

function StatementCard({ account }: { account: Account }) {
  const { t, i18n } = useTranslation()
  const [range, setRange] = useState({ from: isoDay(-30), to: isoDay(0) })
  const params = { account_id: account.id, date_from: dayStartIso(range.from), date_to: dayEndIso(range.to) }
  const statement = useQuery({ queryKey: ['reports', 'statement', params], queryFn: () => reportsApi.statement(params) })
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">{t('accounts.statement')}</CardTitle>
        <CardDescription>{t('accounts.statementHint')}</CardDescription>
        <CardAction>
          <DownloadButtons fetcher={(f) => reportsApi.exportStatement(params, f)} />
        </CardAction>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-wrap items-end gap-3">
          <DateRangeFilter from={range.from} to={range.to} onChange={setRange} />
        </div>
        <QueryState query={statement}>
          {(s) => (
            <>
              <DetailList
                columns={3}
                items={[
                  { label: t('accounts.openingBalance'), value: <MoneyText amount={s.opening_balance} currency={s.currency} /> },
                  { label: t('accounts.closingBalance'), value: <MoneyText amount={s.closing_balance} currency={s.currency} /> },
                  { label: t('accounts.totalDebits'), value: <MoneyText amount={s.total_debits} currency={s.currency} /> },
                  { label: t('accounts.totalCredits'), value: <MoneyText amount={s.total_credits} currency={s.currency} /> },
                  { label: t('accounts.lines'), value: s.lines.length },
                ]}
              />
              {s.lines.length === 0 ? (
                <EmptyState title={t('accounts.noStatementLines')} />
              ) : (
                <div className="max-h-80 overflow-auto rounded-lg border [&_th]:rounded-none">
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>{t('common.time')}</TableHead>
                        <TableHead>{t('ledger.reference')}</TableHead>
                        <TableHead>{t('payment.description')}</TableHead>
                        <TableHead>{t('ledger.direction')}</TableHead>
                        <TableHead className="text-right">{t('payment.amount')}</TableHead>
                        <TableHead className="text-right">{t('accounts.balanceAfter')}</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {s.lines.map((l, i) => (
                        <TableRow key={`${l.reference}-${i}`}>
                          <TableCell className="text-xs whitespace-nowrap tabular">{formatDateTime(l.posted_at, i18n.language)}</TableCell>
                          <TableCell className="font-mono text-xs">{l.reference}</TableCell>
                          <TableCell className="text-sm">{l.description ?? '—'}</TableCell>
                          <TableCell className="text-xs">{t(`ledger.directions.${l.direction}`)}</TableCell>
                          <TableCell className="text-right">
                            <MoneyText amount={l.amount} currency={s.currency} />
                          </TableCell>
                          <TableCell className="text-right">
                            <MoneyText amount={l.balance_after} currency={s.currency} />
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </div>
              )}
            </>
          )}
        </QueryState>
      </CardContent>
    </Card>
  )
}

export default function AccountDetailPage() {
  const { accountId = '' } = useParams()
  const { t, i18n } = useTranslation()
  const { user } = useAuth()
  const qc = useQueryClient()
  const [action, setAction] = useState<ActionKind | null>(null)
  const query = useQuery({ queryKey: ['accounts', accountId], queryFn: () => accountsApi.get(accountId), enabled: !!accountId })

  const mutation = useMutation({
    mutationFn: ({ kind, reason }: { kind: ActionKind; reason: string }) => accountsApi[kind](accountId, reason),
    onSuccess: (_acc, vars) => {
      toastSuccess(t(`accounts.actions.${vars.kind}Done`))
      setAction(null)
      void qc.invalidateQueries({ queryKey: ['accounts'] })
    },
  })

  if (query.isPending) return <CardsSkeleton count={4} />
  if (query.isError) return <ErrorState error={query.error} onRetry={() => void query.refetch()} />
  const account = query.data
  const role = user?.role
  const isOwner = user?.id === account.customer_id
  const canFreeze = can(role, 'freezeAccount')
  const canClose = (isOwner || can(role, 'closeAnyAccount')) && account.status !== 'CLOSED'
  const canTransfer = can(role, 'createTransfer') && isOwner && account.status === 'ACTIVE'
  const canDeposit = (can(role, 'depositToAnyAccount') || (isOwner && can(role, 'deposit'))) && account.status === 'ACTIVE'

  return (
    <div className="space-y-6">
      <Button asChild variant="ghost" size="sm" className="-ml-2">
        <Link to="/accounts">
          <ArrowLeft /> {t('accounts.backToList')}
        </Link>
      </Button>
      <PageHeader
        icon={<Landmark />}
        title={
          <span className="flex flex-wrap items-center gap-3">
            {account.nickname || t(`accountType.${account.account_type}`)}
            <StatusBadge kind="account" value={account.status} />
          </span>
        }
        description={
          <span className="inline-flex items-center gap-1 font-mono">
            {account.account_number}
            <CopyButton value={account.account_number} />
          </span>
        }
        actions={
          <>
            {canTransfer ? (
              <Button asChild size="sm">
                <Link to={`/transfer?source=${account.id}`}>
                  <ArrowLeftRight /> {t('nav.transfer')}
                </Link>
              </Button>
            ) : null}
            {canDeposit ? (
              <Button asChild size="sm" variant="outline">
                <Link to={`/transfer?tab=deposit&account=${account.id}`}>
                  <PiggyBank /> {t('transfer.tabs.deposit')}
                </Link>
              </Button>
            ) : null}
            <Button asChild size="sm" variant="outline">
              <Link to={`/transactions?account_id=${account.id}`}>
                <History /> {t('accounts.viewPayments')}
              </Link>
            </Button>
            {canFreeze && account.status === 'ACTIVE' ? (
              <Button size="sm" variant="outline" onClick={() => setAction('freeze')}>
                <Lock /> {t('accounts.actions.freeze')}
              </Button>
            ) : null}
            {canFreeze && account.status === 'FROZEN' ? (
              <Button size="sm" variant="outline" onClick={() => setAction('unfreeze')}>
                <Unlock /> {t('accounts.actions.unfreeze')}
              </Button>
            ) : null}
            {canClose ? (
              <Button size="sm" variant="destructive" onClick={() => setAction('close')}>
                <Ban /> {t('accounts.actions.close')}
              </Button>
            ) : null}
          </>
        }
      />
      {account.status === 'FROZEN' ? (
        <Alert>
          <Lock />
          <AlertTitle>{t('accounts.frozenTitle')}</AlertTitle>
          <AlertDescription>{t('accounts.frozenBody')}</AlertDescription>
        </Alert>
      ) : null}
      <Balances account={account} />
      <Card>
        <CardHeader>
          <CardTitle className="text-base">{t('accounts.details')}</CardTitle>
        </CardHeader>
        <CardContent>
          <DetailList
            columns={3}
            items={[
              { label: t('accounts.id'), value: <IdText value={account.id} short={false} /> },
              { label: t('accounts.type'), value: t(`accountType.${account.account_type}`) },
              { label: t('common.currency'), value: `${account.currency} – ${t(`currencies.${account.currency}`)}` },
              { label: t('accounts.tenant'), value: account.tenant, hidden: !account.tenant },
              { label: t('accounts.customer'), value: <IdText value={account.customer_id} />, hidden: isOwner },
              { label: t('common.createdAt'), value: formatDateTime(account.created_at, i18n.language) },
              { label: t('common.updatedAt'), value: formatDateTime(account.updated_at, i18n.language) },
              { label: t('accounts.closedAt'), value: formatDateTime(account.closed_at, i18n.language), hidden: !account.closed_at },
            ]}
          />
        </CardContent>
      </Card>
      <Movements account={account} />
      <EventSourcedCard account={account} />
      <StatementCard account={account} />

      <ReasonDialog
        open={action !== null}
        onOpenChange={(o) => !o && setAction(null)}
        title={action ? t(`accounts.actions.${action}Title`) : ''}
        description={action ? t(`accounts.actions.${action}Body`) : undefined}
        confirmLabel={action ? t(`accounts.actions.${action}`) : ''}
        destructive={action === 'close' || action === 'freeze'}
        pending={mutation.isPending}
        onConfirm={(reason) => action && mutation.mutate({ kind: action, reason })}
      />
    </div>
  )
}
