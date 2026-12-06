/**
 * Financial Ledger Explorer: journal entries with expandable debit/credit lines, filters,
 * ledger accounts (staff) and the trial balance panel.
 * Finansal Defter Gezgini: açılabilir borç/alacak satırlı yevmiye kayıtları, filtreler,
 * defter hesapları (personel) ve mizan paneli.
 *
 * Data: GET /ledger/entries, /ledger/accounts, /ledger/trial-balance
 */
import { useQuery } from '@tanstack/react-query'
import { BookOpen, CheckCircle2, ChevronRight, RefreshCw, Scale, XCircle } from 'lucide-react'
import { Fragment, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { ledgerApi } from '@/api/services/ledger'
import { CURRENCIES, ENTRY_TYPES, type LedgerEntryFilters } from '@/api/types'
import { DateRangeFilter, FilterBar, SelectFilter, TextFilter } from '@/components/common/filters'
import { MoneyText } from '@/components/common/money'
import { PageHeader } from '@/components/common/page-header'
import { Pagination } from '@/components/common/pagination'
import { EmptyState, QueryState, TableSkeleton } from '@/components/common/states'
import { EntryLines } from '@/components/ledger/entry-lines'
import { Button } from '@/components/ui/button'
import { Card, CardAction, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useListParams } from '@/hooks/use-list-params'
import { dayEndIso, dayStartIso, formatDateTime, shortId } from '@/lib/format'
import { entryTotalsByCurrency } from '@/lib/ledger'
import { cn } from '@/lib/utils'
import { useCan } from '@/providers/auth-context'

const KEYS = ['reference', 'payment_id', 'account_id', 'entry_type', 'currency', 'from', 'to', 'tab'] as const

function TrialBalancePanel() {
  const { t, i18n } = useTranslation()
  const query = useQuery({ queryKey: ['ledger', 'trial-balance'], queryFn: ledgerApi.trialBalance, refetchInterval: 30_000 })
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base">
          <Scale className="size-4" /> {t('ledger.trialBalance')}
        </CardTitle>
        <CardDescription>{t('ledger.trialBalanceHint')}</CardDescription>
        <CardAction>
          <Button variant="ghost" size="icon-sm" onClick={() => void query.refetch()} aria-label={t('common.refresh')} disabled={query.isFetching}>
            <RefreshCw className={query.isFetching ? 'animate-spin' : undefined} />
          </Button>
        </CardAction>
      </CardHeader>
      <CardContent>
        <QueryState query={query} loading={<TableSkeleton rows={3} cols={2} />}>
          {(tb) => (
            <div className="space-y-3">
              <div className={cn('flex items-center gap-2 rounded-md p-3 text-sm font-medium', tb.all_balanced ? 'bg-emerald-500/10 text-emerald-700 dark:text-emerald-400' : 'bg-red-500/10 text-red-700 dark:text-red-400')}>
                {tb.all_balanced ? <CheckCircle2 className="size-4" /> : <XCircle className="size-4" />}
                {tb.all_balanced ? t('ledger.allBalanced') : t('ledger.notBalanced')}
              </div>
              {tb.currencies.length === 0 ? (
                <p className="text-sm text-muted-foreground">{t('ledger.noEntries')}</p>
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>{t('common.currency')}</TableHead>
                      <TableHead className="text-right">{t('ledger.totalDebits')}</TableHead>
                      <TableHead className="text-right">{t('ledger.totalCredits')}</TableHead>
                      <TableHead className="text-right">{t('ledger.difference')}</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {tb.currencies.map((c) => (
                      <TableRow key={c.currency}>
                        <TableCell className="font-medium">
                          <span className="inline-flex items-center gap-1.5">
                            {c.balanced ? <CheckCircle2 className="size-3.5 text-emerald-600" aria-label={t('ledger.balanced')} /> : <XCircle className="size-3.5 text-red-600" aria-label={t('ledger.unbalanced')} />}
                            {c.currency}
                          </span>
                        </TableCell>
                        <TableCell className="text-right">
                          <MoneyText amount={c.total_debits} currency={c.currency} />
                        </TableCell>
                        <TableCell className="text-right">
                          <MoneyText amount={c.total_credits} currency={c.currency} />
                        </TableCell>
                        <TableCell className="text-right">
                          <MoneyText amount={c.difference} currency={c.currency} />
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
              {tb.shards && tb.shards.length > 1 ? (
                <div className="space-y-2 rounded-md border p-3" data-testid="ledger-shards">
                  <p className="text-sm font-medium">{t('ledger.shards')}</p>
                  <ul className="flex flex-wrap gap-2 text-xs">
                    {tb.shards.map((s) => (
                      <li key={s.shard} className="inline-flex items-center gap-1 rounded-full border px-2 py-0.5">
                        {s.balanced ? <CheckCircle2 className="size-3 text-emerald-600" aria-hidden /> : <XCircle className="size-3 text-red-600" aria-hidden />}
                        {t('ledger.shard', { shard: s.shard })} · {t('ledger.entryCount', { count: s.entry_count })}
                      </li>
                    ))}
                  </ul>
                  {(tb.intershard ?? []).map((p) => (
                    <p key={`${p.shard}-${p.peer}-${p.currency}`} className="flex items-center gap-1.5 text-xs text-muted-foreground">
                      {p.mirrored ? <CheckCircle2 className="size-3 text-emerald-600" aria-hidden /> : <XCircle className="size-3 text-red-600" aria-hidden />}
                      {t('ledger.clearing', { a: p.shard, b: p.peer, currency: p.currency })}: <MoneyText amount={p.balance} currency={p.currency} signed /> / <MoneyText amount={p.peer_balance} currency={p.currency} signed />
                    </p>
                  ))}
                </div>
              ) : null}
              <p className="text-xs text-muted-foreground">
                {t('ledger.entryCount', { count: tb.entry_count })} · {formatDateTime(tb.generated_at, i18n.language, true)}
              </p>
            </div>
          )}
        </QueryState>
      </CardContent>
    </Card>
  )
}

function LedgerAccountsTab({ onPick }: { onPick: (ref: string) => void }) {
  const { t } = useTranslation()
  const [page, setPage] = useState(1)
  const query = useQuery({ queryKey: ['ledger', 'accounts', page], queryFn: () => ledgerApi.accounts({ page, page_size: 25 }), placeholderData: (p) => p })
  return (
    <QueryState query={query} isEmpty={(d) => d.items.length === 0} empty={<EmptyState title={t('ledger.noAccounts')} />}>
      {(d) => (
        <>
          <div className="overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>{t('ledger.accountRef')}</TableHead>
                  <TableHead>{t('ledger.accountClass')}</TableHead>
                  <TableHead>{t('ledger.normalSide')}</TableHead>
                  <TableHead>{t('common.currency')}</TableHead>
                  <TableHead className="text-right">{t('ledger.balance')}</TableHead>
                  <TableHead>{t('ledger.allowNegative')}</TableHead>
                  <TableHead />
                </TableRow>
              </TableHeader>
              <TableBody>
                {d.items.map((a) => (
                  <TableRow key={a.account_ref}>
                    <TableCell className="font-mono text-xs">{a.account_ref}</TableCell>
                    <TableCell className="text-xs">{t(`ledger.classes.${a.account_class}`, { defaultValue: a.account_class })}</TableCell>
                    <TableCell className="text-xs">{t(`ledger.directions.${a.normal_side}`)}</TableCell>
                    <TableCell>{a.currency}</TableCell>
                    <TableCell className="text-right font-medium">
                      <MoneyText amount={a.balance} currency={a.currency} />
                    </TableCell>
                    <TableCell className="text-xs">{a.allow_negative ? t('common.yes') : t('common.no')}</TableCell>
                    <TableCell>
                      <Button variant="ghost" size="sm" onClick={() => onPick(a.account_ref)}>
                        {t('ledger.viewEntries')}
                      </Button>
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
  )
}

export default function LedgerPage() {
  const { t, i18n } = useTranslation()
  const canTrial = useCan('viewTrialBalance')
  const canAccounts = useCan('viewLedgerAccounts')
  const { values, page, pageSize, set, setPage, setPageSize, reset } = useListParams(KEYS)
  const [expanded, setExpanded] = useState<Set<string>>(new Set())
  const filters: LedgerEntryFilters = {
    page,
    page_size: pageSize,
    reference: values.reference,
    payment_id: values.payment_id,
    account_id: values.account_id,
    entry_type: values.entry_type as LedgerEntryFilters['entry_type'],
    currency: values.currency as LedgerEntryFilters['currency'],
    date_from: dayStartIso(values.from),
    date_to: dayEndIso(values.to),
  }
  const entries = useQuery({ queryKey: ['ledger', 'entries', filters], queryFn: () => ledgerApi.entries(filters), placeholderData: (p) => p })
  const toggle = (id: string) =>
    setExpanded((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  const tab = values.tab === 'accounts' && canAccounts ? 'accounts' : 'entries'

  const entriesView = (
    <>
      <FilterBar onReset={reset}>
        <TextFilter label={t('ledger.reference')} value={values.reference} onChange={(v) => set({ reference: v })} placeholder="PAY-…" />
        <TextFilter label={t('payment.id')} value={values.payment_id} onChange={(v) => set({ payment_id: v })} placeholder="UUID" className="w-72" />
        <TextFilter label={t('ledger.accountId')} value={values.account_id} onChange={(v) => set({ account_id: v })} placeholder="UUID / SYSTEM:CASH:USD" className="w-72" />
        <SelectFilter label={t('ledger.entryType')} value={values.entry_type} onChange={(v) => set({ entry_type: v })} options={ENTRY_TYPES.map((e) => ({ value: e, label: t(`entryType.${e}`) }))} />
        <SelectFilter label={t('common.currency')} value={values.currency} onChange={(v) => set({ currency: v })} options={CURRENCIES.map((c) => ({ value: c, label: c }))} className="w-28" />
        <DateRangeFilter from={values.from} to={values.to} onChange={(r) => set({ from: r.from, to: r.to })} />
      </FilterBar>
      <Card>
        <CardContent>
          <QueryState query={entries} isEmpty={(d) => d.items.length === 0} empty={<EmptyState title={t('ledger.noEntries')} />}>
            {(d) => (
              <>
                <div className="overflow-x-auto">
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead className="w-8">
                          <span className="sr-only">{t('common.expand')}</span>
                        </TableHead>
                        <TableHead>{t('ledger.postedAt')}</TableHead>
                        <TableHead>{t('ledger.reference')}</TableHead>
                        <TableHead>{t('ledger.entryType')}</TableHead>
                        <TableHead>{t('payment.description')}</TableHead>
                        <TableHead className="text-right">{t('payment.amount')}</TableHead>
                        <TableHead>{t('payment.payment')}</TableHead>
                        <TableHead>{t('ledger.lines')}</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {d.items.map((e) => {
                        const open = expanded.has(e.id)
                        const byCcy = entryTotalsByCurrency(e)
                        const primary = byCcy.find((x) => x.currency === e.currency) ?? byCcy[0]
                        const totals = { debits: primary?.debits ?? '0.00', balanced: byCcy.every((x) => x.balanced), fx: byCcy.length > 1 }
                        return (
                          <Fragment key={e.id}>
                            <TableRow className="cursor-pointer" onClick={() => toggle(e.id)} data-state={open ? 'selected' : undefined}>
                              <TableCell>
                                <Button
                                  variant="ghost"
                                  size="icon-xs"
                                  aria-expanded={open}
                                  aria-label={open ? t('common.collapse') : t('common.expand')}
                                  onClick={(ev) => {
                                    ev.stopPropagation()
                                    toggle(e.id)
                                  }}
                                >
                                  <ChevronRight className={cn('transition-transform', open && 'rotate-90')} />
                                </Button>
                              </TableCell>
                              <TableCell className="text-xs whitespace-nowrap tabular">{formatDateTime(e.posted_at, i18n.language, true)}</TableCell>
                              <TableCell className="font-mono text-xs">
                                {e.reference}
                                {e.reverses_entry_id ? <span className="ml-1.5 rounded bg-amber-500/15 px-1 text-[10px] text-amber-700 dark:text-amber-400">{t('ledger.reversal')}</span> : null}
                                {e.reversed_by_entry_id ? <span className="ml-1.5 rounded bg-muted px-1 text-[10px]">{t('ledger.reversed')}</span> : null}
                                {e.shard ? <span className="ml-1.5 rounded bg-sky-500/15 px-1 text-[10px] text-sky-700 dark:text-sky-400" title={t('ledger.shardHint')}>{t('ledger.shard', { shard: e.shard })}</span> : null}
                              </TableCell>
                              <TableCell className="text-xs">{t(`entryType.${e.entry_type}`, { defaultValue: e.entry_type })}</TableCell>
                              <TableCell className="max-w-[240px] truncate text-sm">{e.description || '—'}</TableCell>
                              <TableCell className="text-right font-medium">
                                <MoneyText amount={totals.debits} currency={e.currency} />
                                {totals.fx ? <span className="ml-1 rounded bg-teal-50 px-1 text-[10px] font-semibold text-teal-700 dark:bg-teal-950 dark:text-teal-300">FX</span> : null}
                              </TableCell>
                              <TableCell>
                                {e.payment_id ? (
                                  <Link to={`/payments/${e.payment_id}`} onClick={(ev) => ev.stopPropagation()} className="font-mono text-xs text-primary hover:underline">
                                    {shortId(e.payment_id)}
                                  </Link>
                                ) : (
                                  '—'
                                )}
                              </TableCell>
                              <TableCell className="text-xs">
                                <span className={totals.balanced ? 'text-emerald-700 dark:text-emerald-400' : 'text-red-600'}>{e.lines.length}</span>
                              </TableCell>
                            </TableRow>
                            {open ? (
                              <TableRow className="hover:bg-transparent">
                                <TableCell colSpan={8} className="bg-muted/30 p-3">
                                  <EntryLines entry={e} />
                                  {e.correlation_id ? (
                                    <p className="mt-2 text-xs text-muted-foreground">
                                      {t('events.correlationId')}: <span className="font-mono">{e.correlation_id}</span>
                                    </p>
                                  ) : null}
                                </TableCell>
                              </TableRow>
                            ) : null}
                          </Fragment>
                        )
                      })}
                    </TableBody>
                  </Table>
                </div>
                <Pagination page={d.page} pageSize={d.page_size} total={d.total} totalPages={d.total_pages} onPageChange={setPage} onPageSizeChange={setPageSize} />
              </>
            )}
          </QueryState>
        </CardContent>
      </Card>
    </>
  )

  return (
    <div>
      <PageHeader icon={<BookOpen />} title={t('ledger.title')} description={t('ledger.subtitle')} />
      <div className={cn('grid gap-6', canTrial && 'xl:grid-cols-[1fr_380px]')}>
        <div className="min-w-0">
          {canAccounts ? (
            <Tabs value={tab} onValueChange={(v) => set({ tab: v === 'entries' ? '' : v })}>
              <TabsList className="mb-3">
                <TabsTrigger value="entries">{t('ledger.entries')}</TabsTrigger>
                <TabsTrigger value="accounts">{t('ledger.accounts')}</TabsTrigger>
              </TabsList>
              <TabsContent value="entries">{entriesView}</TabsContent>
              <TabsContent value="accounts">
                <Card>
                  <CardContent>
                    <LedgerAccountsTab onPick={(ref) => set({ account_id: ref, tab: '' })} />
                  </CardContent>
                </Card>
              </TabsContent>
            </Tabs>
          ) : (
            entriesView
          )}
        </div>
        {canTrial ? (
          <div className="space-y-4">
            <TrialBalancePanel />
            <Card>
              <CardContent className="text-xs text-muted-foreground">{t('ledger.explainer')}</CardContent>
            </Card>
          </div>
        ) : null}
      </div>
    </div>
  )
}
