/**
 * Dashboard – customer scope (own figures) or staff scope (global platform metrics).
 * Gösterge paneli – müşteri kapsamı (kendi verileri) veya personel kapsamı (genel metrikler).
 *
 * Data: GET /dashboard/metrics, /dashboard/timeseries, /accounts, /payments, /notifications,
 * staff: /sagas/stats, /dashboard/kafka-lag, /reports/* exports.
 */
import { useQuery } from '@tanstack/react-query'
import {
  Activity,
  ArrowLeftRight,
  Clock,
  Gauge,
  LayoutDashboard,
  Percent,
  RadioTower,
  Wallet,
} from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { accountsApi } from '@/api/services/accounts'
import { notificationsApi } from '@/api/services/notifications'
import { paymentsApi } from '@/api/services/payments'
import { dashboardApi, reportsApi } from '@/api/services/reporting'
import { sagasApi } from '@/api/services/sagas'
import type { DashboardMetrics, TimeseriesPoint } from '@/api/types'
import { RISK_LEVELS, SAGA_STATUSES } from '@/api/types'
import { CategoryBarChart, OutcomeChart, RiskDistributionChart, VolumeChart } from '@/components/charts/charts'
import { ChartCard } from '@/components/charts/chart-card'
import { FlowMap } from '@/components/dashboard/flow-map'
import { PaymentTicker } from '@/components/dashboard/payment-ticker'
import { useCountUp } from '@/hooks/use-motion'
import { amountToChartNumber, formatMoney } from '@/lib/money'
import { DownloadButtons } from '@/components/common/download-buttons'
import { MoneyText } from '@/components/common/money'
import { PageHeader } from '@/components/common/page-header'
import { CardsSkeleton, EmptyState, ErrorState, QueryState, TableSkeleton } from '@/components/common/states'
import { StatusBadge } from '@/components/common/status-badge'
import { notificationText } from '@/lib/notifications'
import { PaymentsTable } from '@/components/payments/payments-table'
import { Button } from '@/components/ui/button'
import { Card, CardAction, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { formatDateTime, formatDuration, formatNumber, formatPercent, formatRelative, maskAccountNumber } from '@/lib/format'
import { can, isStaff } from '@/lib/permissions'
import { cn } from '@/lib/utils'
import { useAuth } from '@/providers/auth-context'

const WINDOWS = ['1h', '24h', '7d', '30d'] as const
type Window = (typeof WINDOWS)[number]
const BUCKETS: Record<Window, string> = { '1h': '5m', '24h': '1h', '7d': '6h', '30d': '1d' }

function CountMoney({ amount, currency, className }: { amount: string; currency: string; className?: string }) {
  const { i18n } = useTranslation()
  const v = useCountUp(amountToChartNumber(amount))
  return <span className={cn('tabular whitespace-nowrap', className)}>{formatMoney(v.toFixed(2), currency, i18n.language)}</span>
}

function CountPercent({ ratio, className }: { ratio: number | null; className?: string }) {
  const { i18n } = useTranslation()
  const v = useCountUp(ratio ?? 0)
  return <span className={className}>{ratio === null ? '—' : formatPercent(v, i18n.language)}</span>
}

function KpiGrid({ m, staff }: { m: DashboardMetrics; staff: boolean }) {
  const { t, i18n } = useTranslation()
  const lang = i18n.language
  const total = m.successful_transactions + m.failed_transactions + m.pending_transactions
  const rate = m.success_rate ?? 0
  return (
    <div className="space-y-4">
      <div className="grid gap-4 lg:grid-cols-4">
        <Card className="gap-0 px-6 py-5 lg:col-span-2">
          <div className="flex items-center justify-between gap-2">
            <p className="text-[13px] font-medium text-muted-foreground">{t('dashboard.kpi.totalVolume')}</p>
            <span className="flex size-8 items-center justify-center rounded-lg bg-brand/12 text-brand [&_svg]:size-4" aria-hidden>
              <Wallet />
            </span>
          </div>
          {m.total_volume.length === 0 ? (
            <p className="tabular mt-3 text-3xl font-semibold tracking-tight">—</p>
          ) : (
            <div className="mt-3 flex flex-wrap gap-x-8 gap-y-3">
              {m.total_volume.map((v) => (
                <div key={v.currency} className="min-w-0">
                  <p className="text-[11px] font-semibold tracking-[0.08em] text-muted-foreground uppercase">{v.currency}</p>
                  <CountMoney amount={v.amount} currency={v.currency} className={cn('block font-display font-semibold tracking-tight', m.total_volume.length > 2 ? 'text-xl' : m.total_volume.length > 1 ? 'text-2xl' : 'text-3xl')} />
                </div>
              ))}
            </div>
          )}
          <p className="mt-3 text-xs text-muted-foreground">{t('dashboard.kpi.perCurrency')}</p>
        </Card>
        <Card className="gap-0 px-6 py-5">
          <div className="flex items-center justify-between gap-2">
            <p className="text-[13px] font-medium text-muted-foreground">{t('dashboard.kpi.successRate')}</p>
            <span className="flex size-8 items-center justify-center rounded-lg bg-good/12 text-good [&_svg]:size-4" aria-hidden>
              <Percent />
            </span>
          </div>
          <CountPercent ratio={m.success_rate} className="tabular mt-3 block font-display text-3xl font-semibold tracking-tight" />
          <div className="mt-4 flex h-2 w-full overflow-hidden rounded-full bg-muted" aria-hidden>
            {total > 0 ? (
              <>
                <span className="h-full bg-[var(--status-good)]" style={{ width: `${(m.successful_transactions / total) * 100}%` }} />
                <span className="h-full bg-[var(--status-warning)]" style={{ width: `${(m.pending_transactions / total) * 100}%` }} />
                <span className="h-full bg-[var(--status-critical)]" style={{ width: `${(m.failed_transactions / total) * 100}%` }} />
              </>
            ) : (
              <span className="h-full bg-[var(--status-good)]" style={{ width: `${rate * 100}%` }} />
            )}
          </div>
          <p className="tabular mt-2 text-xs text-muted-foreground">
            {formatNumber(m.successful_transactions, lang)} / {formatNumber(total, lang)}
          </p>
        </Card>
        <Card className="gap-0 px-6 py-5">
          <div className="flex items-center justify-between gap-2">
            <p className="text-[13px] font-medium text-muted-foreground">{t('dashboard.flow.speed')}</p>
            <span className="flex size-8 items-center justify-center rounded-lg bg-flow/12 text-flow [&_svg]:size-4" aria-hidden>
              <Gauge />
            </span>
          </div>
          <p className="tabular font-display mt-3 text-3xl font-semibold tracking-tight">{formatDuration(m.avg_processing_latency_ms, lang)}</p>
          <p className="mt-1 text-xs text-muted-foreground">
            {t('dashboard.kpi.avgLatency')} · {t('dashboard.kpi.avgLatencyHint')}
          </p>
          <div className="mt-auto flex flex-wrap gap-x-4 gap-y-1 pt-4 text-xs">
            <span className="inline-flex items-center gap-1.5">
              <Clock className="size-3.5 text-muted-foreground" aria-hidden />
              <span className="tabular font-semibold">{formatNumber(m.transactions_per_second, lang, 3)}</span> TPS
            </span>
            {staff ? (
              <span className={cn('inline-flex items-center gap-1.5', (m.kafka_consumer_lag ?? 0) > 0 && 'text-warn')}>
                <RadioTower className="size-3.5" aria-hidden />
                {t('dashboard.flow.lag', { count: m.kafka_consumer_lag ?? 0 })}
              </span>
            ) : null}
          </div>
        </Card>
      </div>
    </div>
  )
}

function SeriesTable({ points }: { points: TimeseriesPoint[] }) {
  const { t, i18n } = useTranslation()
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>{t('dashboard.bucket')}</TableHead>
          <TableHead className="text-right">{t('dashboard.volume')}</TableHead>
          <TableHead className="text-right">{t('status.payment.COMPLETED')}</TableHead>
          <TableHead className="text-right">{t('status.payment.FAILED')}</TableHead>
          <TableHead className="text-right">{t('dashboard.pending')}</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {points.map((p) => (
          <TableRow key={p.bucket_start}>
            <TableCell className="text-xs tabular">{formatDateTime(p.bucket_start, i18n.language)}</TableCell>
            <TableCell className="text-right tabular">{typeof p.volume === 'string' ? p.volume : formatNumber(p.volume, i18n.language)}</TableCell>
            <TableCell className="text-right tabular">{p.completed}</TableCell>
            <TableCell className="text-right tabular">{p.failed}</TableCell>
            <TableCell className="text-right tabular">{p.pending}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}

function Charts({ window, metrics }: { window: Window; metrics?: DashboardMetrics }) {
  const { t } = useTranslation()
  const series = useQuery({
    queryKey: ['dashboard', 'timeseries', window],
    queryFn: () => dashboardApi.timeseries(window, BUCKETS[window]),
    refetchInterval: 30_000,
  })
  const points = series.data?.items ?? []
  const body = (chart: ReactNode) =>
    series.isPending ? <TableSkeleton rows={5} cols={1} /> : series.isError ? <ErrorState error={series.error} onRetry={() => void series.refetch()} compact /> : points.length === 0 ? <EmptyState title={t('dashboard.noData')} /> : chart

  return (
    <div className="grid gap-4 xl:grid-cols-3">
      <div className="xl:col-span-2">
        <ChartCard title={t('dashboard.charts.outcomes')} description={t('dashboard.charts.outcomesHint')} chart={body(<OutcomeChart points={points} window={window} />)} table={<SeriesTable points={points} />} />
      </div>
      <ChartCard
        title={t('dashboard.charts.risk')}
        description={t('dashboard.charts.riskHint')}
        chart={metrics ? <RiskDistributionChart distribution={metrics.risk_distribution} /> : <TableSkeleton rows={4} cols={1} />}
        table={
          <Table>
            <TableBody>
              {RISK_LEVELS.map((r) => (
                <TableRow key={r}>
                  <TableCell>
                    <StatusBadge kind="risk" value={r} />
                  </TableCell>
                  <TableCell className="text-right tabular">{metrics?.risk_distribution[r] ?? 0}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        }
      />
      <div className="xl:col-span-3">
        <ChartCard
          title={t('dashboard.charts.volume')}
          description={t('dashboard.charts.volumeHint')}
          chart={body(<VolumeChart points={points} window={window} />)}
          table={<SeriesTable points={points} />}
        />
      </div>
    </div>
  )
}

function CustomerPanels() {
  const { t, i18n } = useTranslation()
  const accounts = useQuery({ queryKey: ['accounts', 'list', { page_size: 6 }], queryFn: () => accountsApi.list({ page_size: 6 }) })
  const payments = useQuery({ queryKey: ['payments', 'list', { page_size: 6 }], queryFn: () => paymentsApi.list({ page_size: 6 }), refetchInterval: 15_000 })
  const notifications = useQuery({ queryKey: ['notifications', 'list', { page: 1, page_size: 5 }], queryFn: () => notificationsApi.list({ page: 1, page_size: 5 }) })
  const own = new Set((accounts.data?.items ?? []).map((a) => a.id))

  return (
    <div className="grid gap-4 xl:grid-cols-3">
      <Card className="xl:col-span-1">
        <CardHeader>
          <CardTitle className="text-base">{t('dashboard.accountsSummary')}</CardTitle>
          <CardAction>
            <Button asChild variant="ghost" size="sm">
              <Link to="/accounts">{t('common.viewAll')}</Link>
            </Button>
          </CardAction>
        </CardHeader>
        <CardContent>
          <QueryState
            query={accounts}
            isEmpty={(d) => d.items.length === 0}
            empty={
              <EmptyState
                title={t('accounts.empty')}
                action={
                  <Button asChild size="sm">
                    <Link to="/accounts">{t('accounts.create')}</Link>
                  </Button>
                }
              />
            }
          >
            {(d) => (
              <ul className="divide-y">
                {d.items.map((a) => (
                  <li key={a.id}>
                    <Link to={`/accounts/${a.id}`} className="flex items-center justify-between gap-2 rounded px-1 py-2.5 hover:bg-muted/50">
                      <div className="min-w-0">
                        <p className="truncate text-sm font-medium">{a.nickname || t(`accountType.${a.account_type}`)}</p>
                        <p className="font-mono text-xs text-muted-foreground">
                          {t(`accountType.${a.account_type}`)} · {maskAccountNumber(a.account_number)}
                        </p>
                      </div>
                      <div className="text-right">
                        <MoneyText amount={a.available_balance} currency={a.currency} className="text-sm font-semibold" />
                        <div>
                          <StatusBadge kind="account" value={a.status} dot={false} />
                        </div>
                      </div>
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </QueryState>
        </CardContent>
      </Card>
      <Card className="xl:col-span-2">
        <CardHeader>
          <CardTitle className="text-base">{t('dashboard.recentPayments')}</CardTitle>
          <CardAction className="flex gap-1">
            <Button asChild variant="outline" size="sm">
              <Link to="/transfer">
                <ArrowLeftRight /> {t('nav.transfer')}
              </Link>
            </Button>
            <Button asChild variant="ghost" size="sm">
              <Link to="/transactions">{t('common.viewAll')}</Link>
            </Button>
          </CardAction>
        </CardHeader>
        <CardContent>
          <QueryState query={payments} isEmpty={(d) => d.items.length === 0} empty={<EmptyState title={t('payments.empty')} />}>
            {(d) => <PaymentsTable payments={d.items} ownAccountIds={own} compact />}
          </QueryState>
        </CardContent>
      </Card>
      <Card className="xl:col-span-3">
        <CardHeader>
          <CardTitle className="text-base">{t('notifications.title')}</CardTitle>
          <CardAction>
            <Button asChild variant="ghost" size="sm">
              <Link to="/notifications">{t('common.viewAll')}</Link>
            </Button>
          </CardAction>
        </CardHeader>
        <CardContent>
          <QueryState query={notifications} isEmpty={(d) => d.items.length === 0} empty={<EmptyState title={t('notifications.empty')} />}>
            {(d) => (
              <ul className="divide-y">
                {d.items.map((n) => {
                  const txt = notificationText(n, i18n.language)
                  return (
                    <li key={n.id} className="flex items-start justify-between gap-3 py-2.5">
                      <div className="min-w-0">
                        <p className="text-sm font-medium">
                          {!n.read_at ? <span className="mr-1.5 inline-block size-2 rounded-full bg-primary" aria-label={t('notifications.unread')} /> : null}
                          {txt.subject}
                        </p>
                        <p className="line-clamp-1 text-xs text-muted-foreground">{txt.body}</p>
                      </div>
                      <span className="shrink-0 text-xs text-muted-foreground">{formatRelative(n.created_at, i18n.language)}</span>
                    </li>
                  )
                })}
              </ul>
            )}
          </QueryState>
        </CardContent>
      </Card>
    </div>
  )
}

function StaffPanels() {
  const { t, i18n } = useTranslation()
  const { user } = useAuth()
  const staffMetrics = can(user?.role, 'viewStaffMetrics')
  const payments = useQuery({ queryKey: ['payments', 'list', { page_size: 8 }], queryFn: () => paymentsApi.list({ page_size: 8 }), refetchInterval: 15_000 })
  const sagaStats = useQuery({ queryKey: ['sagas', 'stats'], queryFn: sagasApi.stats, enabled: staffMetrics, refetchInterval: 15_000 })
  const lag = useQuery({ queryKey: ['dashboard', 'kafka-lag'], queryFn: dashboardApi.kafkaLag, enabled: staffMetrics, refetchInterval: 15_000 })

  return (
    <div className="grid gap-4 xl:grid-cols-3">
      <Card className="xl:col-span-2">
        <CardHeader>
          <CardTitle className="text-base">{t('dashboard.recentPaymentsGlobal')}</CardTitle>
          <CardAction>
            <Button asChild variant="ghost" size="sm">
              <Link to="/transactions">{t('common.viewAll')}</Link>
            </Button>
          </CardAction>
        </CardHeader>
        <CardContent>
          <QueryState query={payments} isEmpty={(d) => d.items.length === 0} empty={<EmptyState title={t('payments.empty')} />}>
            {(d) => <PaymentsTable payments={d.items} compact />}
          </QueryState>
        </CardContent>
      </Card>
      <ChartCard
        title={t('dashboard.sagaStatus')}
        description={sagaStats.data ? t('dashboard.activeSagasCount', { count: sagaStats.data.active }) : undefined}
        chart={
          <QueryState query={sagaStats} loading={<TableSkeleton rows={4} cols={1} />}>
            {(s) => <CategoryBarChart label={t('dashboard.sagaStatus')} data={SAGA_STATUSES.map((st) => ({ name: t(`status.saga.${st}`), value: s.by_status[st] ?? 0 }))} />}
          </QueryState>
        }
        table={
          <Table>
            <TableBody>
              {SAGA_STATUSES.map((st) => (
                <TableRow key={st}>
                  <TableCell>
                    <StatusBadge kind="saga" value={st} />
                  </TableCell>
                  <TableCell className="text-right tabular">{sagaStats.data?.by_status[st] ?? 0}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        }
      />
      <Card className="xl:col-span-2">
        <CardHeader>
          <CardTitle className="text-base">{t('dashboard.kafkaLag')}</CardTitle>
          <CardDescription>{lag.data ? t('dashboard.totalLag', { count: lag.data.total_lag }) : null}</CardDescription>
          <CardAction>
            <Button asChild variant="ghost" size="sm">
              <Link to="/health">{t('nav.health')}</Link>
            </Button>
          </CardAction>
        </CardHeader>
        <CardContent>
          <QueryState query={lag} isEmpty={(d) => d.items.length === 0} empty={<EmptyState title={t('health.noLag')} />}>
            {(d) => (
              <div className="max-h-72 overflow-auto">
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
                      .sort((a, b) => b.lag - a.lag)
                      .slice(0, 10)
                      .map((i) => (
                        <TableRow key={`${i.group}-${i.topic}`}>
                          <TableCell className="font-mono text-xs">{i.group}</TableCell>
                          <TableCell className="font-mono text-xs">{i.topic}</TableCell>
                          <TableCell className="text-right tabular">{i.partitions}</TableCell>
                          <TableCell className={`text-right font-medium tabular ${i.lag > 0 ? 'text-amber-600 dark:text-amber-400' : ''}`}>{formatNumber(i.lag, i18n.language)}</TableCell>
                        </TableRow>
                      ))}
                  </TableBody>
                </Table>
              </div>
            )}
          </QueryState>
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle className="text-base">{t('reports.title')}</CardTitle>
          <CardDescription>{t('reports.subtitle')}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="space-y-1.5">
            <p className="text-sm font-medium">{t('reports.dailySummary')}</p>
            <DownloadButtons fetcher={(f) => reportsApi.exportDailySummary({}, f)} />
          </div>
          <div className="space-y-1.5">
            <p className="text-sm font-medium">{t('reports.failedPayments')}</p>
            <DownloadButtons fetcher={(f) => reportsApi.exportFailedPayments(f)} />
          </div>
          <div className="space-y-1.5">
            <p className="text-sm font-medium">{t('reports.fraudAlerts')}</p>
            <DownloadButtons fetcher={(f) => reportsApi.exportFraudAlerts(f)} />
          </div>
        </CardContent>
      </Card>
    </div>
  )
}

export default function DashboardPage() {
  const { t, i18n } = useTranslation()
  const { user } = useAuth()
  const staff = isStaff(user?.role)
  const [window, setWindow] = useState<Window>('24h')
  const metrics = useQuery({ queryKey: ['dashboard', 'metrics', window], queryFn: () => dashboardApi.metrics(window), refetchInterval: 30_000 })

  return (
    <div className="space-y-6">
      <PageHeader
        icon={<LayoutDashboard />}
        title={staff ? t('dashboard.staffTitle') : t('dashboard.title', { name: user?.first_name ?? '' })}
        description={
          metrics.data
            ? t('dashboard.generatedAt', { time: formatDateTime(metrics.data.generated_at, i18n.language), scope: t(`dashboard.scope.${metrics.data.scope}`) })
            : t('dashboard.subtitle')
        }
        actions={
          <Tabs value={window} onValueChange={(v) => setWindow(v as Window)}>
            <TabsList aria-label={t('dashboard.window')}>
              {WINDOWS.map((w) => (
                <TabsTrigger key={w} value={w}>
                  {t(`dashboard.windows.${w}`)}
                </TabsTrigger>
              ))}
            </TabsList>
          </Tabs>
        }
      />
      {metrics.isPending ? (
        <CardsSkeleton count={4} />
      ) : metrics.isError ? (
        <ErrorState error={metrics.error} onRetry={() => void metrics.refetch()} />
      ) : (
        <div className="space-y-4">
          <FlowMap m={metrics.data} staff={staff} canFraud={can(user?.role, 'readFraud')} />
          <PaymentTicker />
          <KpiGrid m={metrics.data} staff={staff} />
        </div>
      )}
      <Charts window={window} metrics={metrics.data} />
      {staff ? <StaffPanels /> : <CustomerPanels />}
      <p className="flex items-center justify-center gap-1.5 pt-2 text-xs text-muted-foreground">
        <Activity className="size-3.5" aria-hidden /> {t('dashboard.eventualConsistency')}
      </p>
    </div>
  )
}

