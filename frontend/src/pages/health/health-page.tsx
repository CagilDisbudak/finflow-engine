/**
 * Service health: gateway-aggregated health, circuit breakers, outbox backlog, Kafka lag and
 * saga recovery (stuck sagas), auto-refreshing.
 * Servis sağlığı: toplu sağlık, devre kesiciler, outbox birikimi, Kafka gecikmesi ve takılı sagalar.
 *
 * Data: GET /system/health, /system/outbox, /dashboard/kafka-lag, /sagas/stats, /sagas?status=STUCK;
 * POST /sagas/{id}/retry (ADMIN)
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Activity, CheckCircle2, Database, Loader2, RotateCw, Server, TriangleAlert } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { sagasApi } from '@/api/services/sagas'
import { dashboardApi } from '@/api/services/reporting'
import { systemApi } from '@/api/services/system'
import { SAGA_STATUSES } from '@/api/types'
import { AutoRefreshControl } from '@/components/common/auto-refresh'
import { JsonViewer } from '@/components/common/json-viewer'
import { KpiCard } from '@/components/common/kpi-card'
import { PageHeader } from '@/components/common/page-header'
import { CardsSkeleton, EmptyState, ErrorState, QueryState } from '@/components/common/states'
import { StatusBadge } from '@/components/common/status-badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { formatDateTime, formatDuration, formatNumber, shortId } from '@/lib/format'
import { toastSuccess } from '@/lib/toast'
import { cn } from '@/lib/utils'
import { useCan } from '@/providers/auth-context'

const INTERVAL_S = 10

function StuckSagas({ interval }: { interval: number | false }) {
  const { t, i18n } = useTranslation()
  const qc = useQueryClient()
  const canRetry = useCan('retrySaga')
  const stuck = useQuery({ queryKey: ['sagas', 'list', { status: 'STUCK' }], queryFn: () => sagasApi.list({ status: 'STUCK', page_size: 20 }), refetchInterval: interval })
  const retry = useMutation({
    mutationFn: sagasApi.retry,
    onSuccess: () => {
      toastSuccess(t('saga.retried'))
      void qc.invalidateQueries({ queryKey: ['sagas'] })
    },
  })
  return (
    <QueryState query={stuck} isEmpty={(d) => d.items.length === 0} empty={<EmptyState icon={<CheckCircle2 />} title={t('health.noStuckSagas')} />}>
      {(d) => (
        <div className="overflow-x-auto">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{t('saga.saga')}</TableHead>
                <TableHead>{t('payment.payment')}</TableHead>
                <TableHead>{t('saga.currentStep')}</TableHead>
                <TableHead className="text-right">{t('saga.attempts')}</TableHead>
                <TableHead>{t('common.updatedAt')}</TableHead>
                {canRetry ? <TableHead /> : null}
              </TableRow>
            </TableHeader>
            <TableBody>
              {d.items.map((s) => (
                <TableRow key={s.id}>
                  <TableCell className="text-xs">
                    {t(`saga.types.${s.saga_type}`, { defaultValue: s.saga_type })}
                    <span className="block font-mono text-muted-foreground">{shortId(s.id)}</span>
                  </TableCell>
                  <TableCell>
                    <Link to={`/payments/${s.payment_id}/lifecycle`} className="font-mono text-xs text-primary hover:underline">
                      {shortId(s.payment_id)}
                    </Link>
                  </TableCell>
                  <TableCell className="text-xs">{s.current_step ? t(`saga.steps.${s.current_step}`, { defaultValue: s.current_step }) : '—'}</TableCell>
                  <TableCell className="text-right tabular">{s.attempts}</TableCell>
                  <TableCell className="text-xs tabular">{formatDateTime(s.updated_at, i18n.language)}</TableCell>
                  {canRetry ? (
                    <TableCell className="text-right">
                      <Button size="sm" variant="outline" onClick={() => retry.mutate(s.id)} disabled={retry.isPending}>
                        {retry.isPending && retry.variables === s.id ? <Loader2 className="animate-spin" /> : <RotateCw />} {t('saga.retry')}
                      </Button>
                    </TableCell>
                  ) : null}
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
    </QueryState>
  )
}

export default function HealthPage() {
  const { t, i18n } = useTranslation()
  const [auto, setAuto] = useState(true)
  const interval = auto ? INTERVAL_S * 1000 : false
  const health = useQuery({ queryKey: ['system', 'health'], queryFn: systemApi.health, refetchInterval: interval })
  const outbox = useQuery({ queryKey: ['system', 'outbox'], queryFn: systemApi.outbox, refetchInterval: interval })
  const lag = useQuery({ queryKey: ['dashboard', 'kafka-lag'], queryFn: dashboardApi.kafkaLag, refetchInterval: interval })
  const sagaStats = useQuery({ queryKey: ['sagas', 'stats'], queryFn: sagasApi.stats, refetchInterval: interval })
  const refreshing = health.isFetching || outbox.isFetching || lag.isFetching
  const refreshAll = () => {
    void health.refetch()
    void outbox.refetch()
    void lag.refetch()
    void sagaStats.refetch()
  }

  return (
    <div className="space-y-6">
      <PageHeader
        icon={<Activity />}
        title={t('health.title')}
        description={health.dataUpdatedAt ? t('health.updatedAt', { time: formatDateTime(new Date(health.dataUpdatedAt).toISOString(), i18n.language, true) }) : t('health.subtitle')}
        actions={<AutoRefreshControl enabled={auto} onEnabledChange={setAuto} onRefresh={refreshAll} refreshing={refreshing} intervalSeconds={INTERVAL_S} />}
      />

      {health.isPending ? (
        <CardsSkeleton count={4} />
      ) : health.isError ? (
        <ErrorState error={health.error} onRetry={() => void health.refetch()} />
      ) : (
        <>
          <div
            className={cn(
              'flex flex-wrap items-center gap-4 rounded-xl border bg-card p-5 shadow-card',
              health.data.status === 'ok' ? 'border-emerald-200 dark:border-emerald-900' : 'border-amber-300 dark:border-amber-900',
            )}
            role="status"
          >
            <span className={cn('flex size-11 items-center justify-center rounded-full', health.data.status === 'ok' ? 'bg-emerald-50 text-emerald-600 dark:bg-emerald-500/10' : 'bg-amber-50 text-amber-600 dark:bg-amber-500/10')}>
              {health.data.status === 'ok' ? <CheckCircle2 className="size-6" aria-hidden /> : <TriangleAlert className="size-6" aria-hidden />}
            </span>
            <div>
              <p className="text-base font-semibold">{t(`health.overall.${health.data.status}`, { defaultValue: health.data.status })}</p>
              <p className="text-xs text-muted-foreground">{t('health.servicesUp', { up: health.data.services.filter((s) => s.status === 'ok' || s.status === 'up').length, total: health.data.services.length })}</p>
            </div>
            <div className="ml-auto flex flex-wrap gap-2">
              {Object.entries(health.data.infrastructure ?? {}).map(([k, v]) => (
                <span key={k} className="inline-flex items-center gap-1.5 rounded-lg border bg-background px-2.5 py-1.5 text-xs font-medium">
                  <Database className="size-3.5" aria-hidden /> {k}
                  <StatusBadge kind="health" value={v} />
                </span>
              ))}
            </div>
          </div>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
            {health.data.services.map((s) => (
              <Card key={s.name} className="gap-3 py-4">
                <CardHeader className="px-5">
                  <CardTitle className="flex items-center justify-between gap-2 text-sm">
                    <span className="flex items-center gap-2">
                      <span className="flex size-7 items-center justify-center rounded-md bg-muted text-muted-foreground"><Server className="size-3.5" aria-hidden /></span> {s.name}
                    </span>
                    <StatusBadge kind="health" value={s.status} />
                  </CardTitle>
                  <CardDescription className="truncate font-mono text-[11px]">{s.url}</CardDescription>
                </CardHeader>
                <CardContent className="space-y-2 px-5 text-sm">
                  <div className="flex items-center justify-between">
                    <span className="text-muted-foreground">{t('health.latency')}</span>
                    <span className="tabular">{formatDuration(s.latency_ms, i18n.language)}</span>
                  </div>
                  <div className="flex items-center justify-between">
                    <span className="text-muted-foreground">{t('health.circuit')}</span>
                    <StatusBadge kind="circuit" value={s.circuit} />
                  </div>
                  {s.checks && Object.keys(s.checks).length > 0 ? (
                    <Collapsible>
                      <CollapsibleTrigger className="text-xs text-primary hover:underline">{t('health.checks')}</CollapsibleTrigger>
                      <CollapsibleContent className="mt-2">
                        <JsonViewer value={s.checks} defaultOpenDepth={1} />
                      </CollapsibleContent>
                    </Collapsible>
                  ) : null}
                </CardContent>
              </Card>
            ))}
          </div>
        </>
      )}

      <div className="grid gap-6 xl:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle className="text-base">{t('health.outbox')}</CardTitle>
            <CardDescription>{t('health.outboxHint')}</CardDescription>
          </CardHeader>
          <CardContent>
            <QueryState query={outbox} isEmpty={(d) => d.items.length === 0} empty={<EmptyState title={t('health.noOutbox')} />}>
              {(d) => (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>{t('health.service')}</TableHead>
                      <TableHead className="text-right">{t('health.pending')}</TableHead>
                      <TableHead className="text-right">{t('health.failed')}</TableHead>
                      <TableHead className="text-right">{t('health.published')}</TableHead>
                      <TableHead className="text-right">{t('health.oldestPending')}</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {d.items.map((o) => (
                      <TableRow key={o.service}>
                        <TableCell className="font-medium">{o.service}</TableCell>
                        <TableCell className={cn('text-right tabular', o.pending > 0 && 'text-amber-600 dark:text-amber-400')}>{formatNumber(o.pending, i18n.language)}</TableCell>
                        <TableCell className={cn('text-right tabular', o.failed > 0 && 'font-semibold text-rose-600 dark:text-rose-400')}>{formatNumber(o.failed, i18n.language)}</TableCell>
                        <TableCell className="text-right tabular">{formatNumber(o.published, i18n.language)}</TableCell>
                        <TableCell className="text-right text-xs tabular">{o.oldest_pending_age_seconds !== null ? formatDuration(o.oldest_pending_age_seconds * 1000, i18n.language) : '—'}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
            </QueryState>
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle className="text-base">{t('health.kafkaLag')}</CardTitle>
            <CardDescription>{lag.data ? t('dashboard.totalLag', { count: lag.data.total_lag }) : t('health.kafkaLagHint')}</CardDescription>
          </CardHeader>
          <CardContent>
            <QueryState query={lag} isEmpty={(d) => d.items.length === 0} empty={<EmptyState title={t('health.noLag')} />}>
              {(d) => (
                <div className="max-h-96 overflow-auto">
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>{t('health.group')}</TableHead>
                        <TableHead>{t('health.topic')}</TableHead>
                        <TableHead className="text-right">{t('health.partitions')}</TableHead>
                        <TableHead className="text-right">{t('health.lag')}</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {[...d.items]
                        .sort((a, b) => b.lag - a.lag || a.group.localeCompare(b.group))
                        .map((i) => (
                          <TableRow key={`${i.group}-${i.topic}`}>
                            <TableCell className="font-mono text-xs">{i.group}</TableCell>
                            <TableCell className={cn('font-mono text-xs', i.topic.startsWith('dlq.') && 'text-rose-600 dark:text-rose-400')}>{i.topic}</TableCell>
                            <TableCell className="text-right tabular">{i.partitions}</TableCell>
                            <TableCell className={cn('text-right font-medium tabular', i.lag > 0 && 'text-amber-600 dark:text-amber-400')}>{formatNumber(i.lag, i18n.language)}</TableCell>
                          </TableRow>
                        ))}
                    </TableBody>
                  </Table>
                </div>
              )}
            </QueryState>
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">{t('health.sagas')}</CardTitle>
          <CardDescription>{t('health.sagasHint')}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          {sagaStats.data ? (
            <div className="grid gap-3 sm:grid-cols-4 xl:grid-cols-8">
              <KpiCard label={t('dashboard.kpi.activeSagas')} value={formatNumber(sagaStats.data.active, i18n.language)} />
              {SAGA_STATUSES.map((s) => (
                <KpiCard key={s} label={t(`status.saga.${s}`)} value={formatNumber(sagaStats.data.by_status[s] ?? 0, i18n.language)} tone={s === 'STUCK' && (sagaStats.data.by_status.STUCK ?? 0) > 0 ? 'bad' : undefined} />
              ))}
            </div>
          ) : sagaStats.isError ? (
            <ErrorState error={sagaStats.error} onRetry={() => void sagaStats.refetch()} compact />
          ) : (
            <CardsSkeleton count={4} />
          )}
          <div>
            <p className="mb-2 text-sm font-medium">{t('health.stuckSagas')}</p>
            <StuckSagas interval={interval} />
          </div>
        </CardContent>
      </Card>
    </div>
  )
}
