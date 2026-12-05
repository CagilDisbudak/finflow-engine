/**
 * Reconciliation dashboard: reports, run now (ADMIN), check results, discrepancies review.
 * Mutabakat paneli: raporlar, şimdi çalıştır (ADMIN), kontrol sonuçları, uyumsuzluk incelemesi.
 *
 * Data: GET /reconciliation/reports, /reconciliation/reports/{id}, /reconciliation/discrepancies;
 * POST /reconciliation/run, /reconciliation/discrepancies/{id}/review
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, Eye, Loader2, Play, Scale, XCircle } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { reconciliationApi } from '@/api/services/reporting'
import { RECON_CHECKS, type Discrepancy, type ReconciliationReport } from '@/api/types'
import { JsonViewer } from '@/components/common/json-viewer'
import { IdText } from '@/components/common/copy-button'
import { SelectFilter } from '@/components/common/filters'
import { PageHeader } from '@/components/common/page-header'
import { Pagination } from '@/components/common/pagination'
import { ReasonDialog } from '@/components/common/reason-dialog'
import { EmptyState, QueryState, TableSkeleton } from '@/components/common/states'
import { StatusBadge } from '@/components/common/status-badge'
import { Button } from '@/components/ui/button'
import { Card, CardAction, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useListParams } from '@/hooks/use-list-params'
import { durationBetween, formatDateTime, formatDuration } from '@/lib/format'
import { toastSuccess } from '@/lib/toast'
import { cn } from '@/lib/utils'
import { useCan } from '@/providers/auth-context'

const KEYS = ['tab', 'report', 'dstatus'] as const

function renderValue(v: unknown): string {
  if (v === null || v === undefined) return '—'
  if (typeof v === 'string' || typeof v === 'number' || typeof v === 'boolean') return String(v)
  return JSON.stringify(v)
}

function DiscrepancyTable({ items }: { items: Discrepancy[] }) {
  const { t, i18n } = useTranslation()
  const qc = useQueryClient()
  const canManage = useCan('manageReconciliation')
  const [target, setTarget] = useState<{ d: Discrepancy; status: 'ACKNOWLEDGED' | 'RESOLVED' } | null>(null)
  const review = useMutation({
    mutationFn: ({ id, status, notes }: { id: string; status: 'ACKNOWLEDGED' | 'RESOLVED'; notes: string }) => reconciliationApi.review(id, { status, notes }),
    onSuccess: (_d, v) => {
      toastSuccess(t(`reconciliation.${v.status === 'RESOLVED' ? 'resolved' : 'acknowledged'}`))
      setTarget(null)
      void qc.invalidateQueries({ queryKey: ['reconciliation'] })
    },
  })
  if (items.length === 0) return <EmptyState icon={<CheckCircle2 />} title={t('reconciliation.noDiscrepancies')} />
  return (
    <>
      <div className="overflow-x-auto">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>{t('common.createdAt')}</TableHead>
              <TableHead>{t('reconciliation.check')}</TableHead>
              <TableHead>{t('reconciliation.severity')}</TableHead>
              <TableHead>{t('reconciliation.resource')}</TableHead>
              <TableHead>{t('reconciliation.expected')}</TableHead>
              <TableHead>{t('reconciliation.actual')}</TableHead>
              <TableHead>{t('reconciliation.message')}</TableHead>
              <TableHead>{t('common.status')}</TableHead>
              {canManage ? <TableHead className="text-right">{t('common.actions')}</TableHead> : null}
            </TableRow>
          </TableHeader>
          <TableBody>
            {items.map((d) => (
              <TableRow key={d.id}>
                <TableCell className="text-xs whitespace-nowrap tabular">{formatDateTime(d.created_at, i18n.language)}</TableCell>
                <TableCell className="text-xs">{t(`reconciliation.checks.${d.check}`, { defaultValue: d.check })}</TableCell>
                <TableCell>
                  <StatusBadge kind="risk" value={d.severity} />
                </TableCell>
                <TableCell className="text-xs">
                  {d.resource_type ?? '—'}
                  {d.resource_id ? (
                    <span className="block">
                      <IdText value={d.resource_id} />
                    </span>
                  ) : null}
                </TableCell>
                <TableCell className="max-w-[140px] truncate font-mono text-xs" title={renderValue(d.expected)}>
                  {renderValue(d.expected)}
                </TableCell>
                <TableCell className="max-w-[140px] truncate font-mono text-xs" title={renderValue(d.actual)}>
                  {renderValue(d.actual)}
                </TableCell>
                <TableCell className="max-w-xs text-xs">
                  {d.message}
                  {d.notes ? <span className="block text-muted-foreground">{t('reconciliation.notes')}: {d.notes}</span> : null}
                </TableCell>
                <TableCell>
                  <StatusBadge kind="discrepancy" value={d.status} />
                </TableCell>
                {canManage ? (
                  <TableCell className="text-right whitespace-nowrap">
                    {d.status === 'OPEN' ? (
                      <Button variant="ghost" size="sm" onClick={() => setTarget({ d, status: 'ACKNOWLEDGED' })}>
                        {t('reconciliation.acknowledge')}
                      </Button>
                    ) : null}
                    {d.status !== 'RESOLVED' ? (
                      <Button variant="outline" size="sm" onClick={() => setTarget({ d, status: 'RESOLVED' })}>
                        {t('reconciliation.resolve')}
                      </Button>
                    ) : null}
                  </TableCell>
                ) : null}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      <ReasonDialog
        open={!!target}
        onOpenChange={(o) => !o && setTarget(null)}
        title={target ? t(target.status === 'RESOLVED' ? 'reconciliation.resolveTitle' : 'reconciliation.acknowledgeTitle') : ''}
        description={target?.d.message}
        label={t('reconciliation.notes')}
        confirmLabel={target ? t(target.status === 'RESOLVED' ? 'reconciliation.resolve' : 'reconciliation.acknowledge') : ''}
        pending={review.isPending}
        onConfirm={(notes) => target && review.mutate({ id: target.d.id, status: target.status, notes })}
      />
    </>
  )
}

function ChecksGrid({ report }: { report: ReconciliationReport }) {
  const { t } = useTranslation()
  const keys = Array.from(new Set([...RECON_CHECKS, ...Object.keys(report.checks ?? {})]))
  return (
    <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
      {keys.map((k) => {
        const c = report.checks?.[k]
        return (
          <div key={k} className={cn('rounded-lg border p-3', c?.status === 'FAIL' && 'border-rose-300 dark:border-rose-900', c?.status === 'ERROR' && 'border-orange-300 dark:border-orange-900')}>
            <div className="flex items-center justify-between gap-2">
              <span className="text-sm font-medium">{t(`reconciliation.checks.${k}`, { defaultValue: k })}</span>
              {c ? <StatusBadge kind="check" value={c.status} /> : <span className="text-xs text-muted-foreground">—</span>}
            </div>
            <p className="mt-1 text-xs text-muted-foreground">{t(`reconciliation.checkHints.${k}`, { defaultValue: '' })}</p>
            {c && Object.keys(c.details ?? {}).length > 0 ? (
              <Collapsible>
                <CollapsibleTrigger className="mt-2 text-xs text-primary hover:underline">{t('common.details')}</CollapsibleTrigger>
                <CollapsibleContent className="mt-2">
                  <JsonViewer value={c.details} defaultOpenDepth={1} />
                </CollapsibleContent>
              </Collapsible>
            ) : null}
          </div>
        )
      })}
    </div>
  )
}

function ReportDetail({ id }: { id: string }) {
  const { t, i18n } = useTranslation()
  const query = useQuery({ queryKey: ['reconciliation', 'report', id], queryFn: () => reconciliationApi.report(id) })
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">{t('reconciliation.reportDetail')}</CardTitle>
        <CardDescription>{query.data ? `${formatDateTime(query.data.started_at, i18n.language, true)} · ${query.data.id}` : null}</CardDescription>
        {query.data ? (
          <CardAction>
            <StatusBadge kind="check" value={query.data.discrepancy_count > 0 ? 'FAIL' : 'PASS'} />
          </CardAction>
        ) : null}
      </CardHeader>
      <CardContent className="space-y-6">
        <QueryState query={query}>
          {(r) => (
            <>
              <ChecksGrid report={r} />
              <div>
                <p className="mb-2 text-sm font-medium">{t('reconciliation.discrepanciesCount', { count: r.discrepancies?.length ?? r.discrepancy_count })}</p>
                <DiscrepancyTable items={r.discrepancies ?? []} />
              </div>
            </>
          )}
        </QueryState>
      </CardContent>
    </Card>
  )
}

function ReportsList({ selected, onSelect }: { selected: string; onSelect: (id: string) => void }) {
  const { t, i18n } = useTranslation()
  const [page, setPage] = useState(1)
  const query = useQuery({ queryKey: ['reconciliation', 'reports', page], queryFn: () => reconciliationApi.reports({ page, page_size: 10 }), placeholderData: (p) => p, refetchInterval: 30_000 })
  return (
    <QueryState query={query} isEmpty={(d) => d.items.length === 0} empty={<EmptyState title={t('reconciliation.noReports')} />}>
      {(d) => (
        <>
          <div className="overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>{t('reconciliation.startedAt')}</TableHead>
                  <TableHead>{t('reconciliation.duration')}</TableHead>
                  <TableHead>{t('common.status')}</TableHead>
                  <TableHead>{t('reconciliation.checksTitle')}</TableHead>
                  <TableHead className="text-right">{t('reconciliation.discrepancies')}</TableHead>
                  <TableHead />
                </TableRow>
              </TableHeader>
              <TableBody>
                {d.items.map((r) => {
                  const checks = Object.entries(r.checks ?? {})
                  const failed = checks.filter(([, c]) => c.status !== 'PASS').length
                  return (
                    <TableRow key={r.id} data-state={selected === r.id ? 'selected' : undefined}>
                      <TableCell className="text-xs whitespace-nowrap tabular">{formatDateTime(r.started_at, i18n.language, true)}</TableCell>
                      <TableCell className="text-xs tabular">{formatDuration(durationBetween(r.started_at, r.finished_at), i18n.language)}</TableCell>
                      <TableCell className="text-xs">{t(`reconciliation.reportStatus.${r.status}`, { defaultValue: r.status })}</TableCell>
                      <TableCell>
                        <span className="inline-flex items-center gap-1.5 text-xs">
                          {failed === 0 ? <CheckCircle2 className="size-3.5 text-emerald-600" /> : <XCircle className="size-3.5 text-rose-600" />}
                          {t('reconciliation.checksSummary', { passed: checks.length - failed, total: checks.length })}
                        </span>
                      </TableCell>
                      <TableCell className={cn('text-right font-semibold tabular', r.discrepancy_count > 0 && 'text-rose-600 dark:text-rose-400')}>{r.discrepancy_count}</TableCell>
                      <TableCell className="text-right">
                        <Button variant="ghost" size="sm" onClick={() => onSelect(r.id)} aria-pressed={selected === r.id}>
                          <Eye /> {t('common.view')}
                        </Button>
                      </TableCell>
                    </TableRow>
                  )
                })}
              </TableBody>
            </Table>
          </div>
          {d.total_pages ? <Pagination page={d.page ?? page} pageSize={d.page_size ?? 10} total={d.total ?? d.items.length} totalPages={d.total_pages} onPageChange={setPage} /> : null}
        </>
      )}
    </QueryState>
  )
}

function DiscrepanciesTab({ status, onStatus }: { status: string; onStatus: (s: string) => void }) {
  const { t } = useTranslation()
  const [page, setPage] = useState(1)
  const query = useQuery({ queryKey: ['reconciliation', 'discrepancies', status, page], queryFn: () => reconciliationApi.discrepancies({ status: status || undefined, page, page_size: 20 }), placeholderData: (p) => p })
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-end gap-3">
        <SelectFilter
          label={t('common.status')}
          value={status}
          onChange={(v) => {
            setPage(1)
            onStatus(v)
          }}
          options={['OPEN', 'ACKNOWLEDGED', 'RESOLVED'].map((s) => ({ value: s, label: t(`status.discrepancy.${s}`) }))}
        />
      </div>
      <QueryState query={query} loading={<TableSkeleton rows={4} cols={6} />}>
        {(d) => (
          <>
            <DiscrepancyTable items={d.items} />
            {d.total_pages ? <Pagination page={d.page ?? page} pageSize={d.page_size ?? 20} total={d.total ?? d.items.length} totalPages={d.total_pages} onPageChange={setPage} /> : null}
          </>
        )}
      </QueryState>
    </div>
  )
}

export default function ReconciliationPage() {
  const { t } = useTranslation()
  const qc = useQueryClient()
  const canManage = useCan('manageReconciliation')
  const { values, set } = useListParams(KEYS)
  const tab = values.tab === 'discrepancies' ? 'discrepancies' : 'reports'
  const dstatus = values.dstatus === 'ALL' ? '' : values.dstatus || 'OPEN'
  const run = useMutation({
    mutationFn: reconciliationApi.run,
    onSuccess: (report) => {
      toastSuccess(t('reconciliation.runDone', { count: report.discrepancy_count }))
      void qc.invalidateQueries({ queryKey: ['reconciliation'] })
      set({ report: report.id, tab: '' })
    },
  })
  return (
    <div className="space-y-6">
      <PageHeader
        icon={<Scale />}
        title={t('reconciliation.title')}
        description={t('reconciliation.subtitle')}
        actions={
          canManage ? (
            <Button onClick={() => run.mutate()} disabled={run.isPending}>
              {run.isPending ? <Loader2 className="animate-spin" /> : <Play />} {run.isPending ? t('reconciliation.running') : t('reconciliation.runNow')}
            </Button>
          ) : null
        }
      />
      <Tabs value={tab} onValueChange={(v) => set({ tab: v === 'reports' ? '' : v })}>
        <TabsList>
          <TabsTrigger value="reports">{t('reconciliation.reports')}</TabsTrigger>
          <TabsTrigger value="discrepancies">{t('reconciliation.discrepancies')}</TabsTrigger>
        </TabsList>
        <TabsContent value="reports" className="space-y-6">
          <Card>
            <CardContent>
              <ReportsList selected={values.report} onSelect={(id) => set({ report: id })} />
            </CardContent>
          </Card>
          {values.report ? <ReportDetail id={values.report} /> : null}
        </TabsContent>
        <TabsContent value="discrepancies">
          <Card>
            <CardContent>
              <DiscrepanciesTab status={dstatus} onStatus={(s) => set({ dstatus: s || 'ALL' })} />
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>
    </div>
  )
}
