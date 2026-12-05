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
  AlertTriangle,
  ArrowLeftRight,
  CheckCircle2,
  Clock,
  Gauge,
  Hourglass,
  Layers,
  LayoutDashboard,
  Percent,
  RadioTower,
  ShieldAlert,
  Wallet,
  XCircle,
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
import { DownloadButtons } from '@/components/common/download-buttons'
import { KpiCard } from '@/components/common/kpi-card'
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
import { useAuth } from '@/providers/auth-context'

const WINDOWS = ['1h', '24h', '7d', '30d'] as const
type Window = (typeof WINDOWS)[number]
const BUCKETS: Record<Window, string> = { '1h': '5m', '24h': '1h', '7d': '6h', '30d': '1d' }

function KpiGrid({ m, staff }: { m: DashboardMetrics; staff: boolean }) {
  const { t, i18n } = useTranslation()
  const lang = i18n.language
  return (
    <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
      <KpiCard
        label={t('dashboard.kpi.totalVolume')}
        icon={<Wallet />}
        value={
          m.total_volume.length === 0 ? (
            '—'
          ) : (
            <div className="space-y-0.5">
              {m.total_volume.map((v) => (
                <div key={v.currency} className={m.total_volume.length > 1 ? 'text-lg' : undefined}>
                  <MoneyText amount={v.amount} currency={v.currency} />
                </div>
              ))}
            </div>
          )
        }
        hint={t('dashboard.kpi.perCurrency')}
      />
      <KpiCard label={t('dashboard.kpi.successful')} icon={<CheckCircle2 />} tone="good" value={formatNumber(m.successful_transactions, lang)} />
      <KpiCard label={t('dashboard.kpi.failed')} icon={<XCircle />} tone="bad" value={formatNumber(m.failed_transactions, lang)} />
      <KpiCard label={t('dashboard.kpi.pending')} icon={<Hourglass />} tone="warn" value={formatNumber(m.pending_transactions, lang)} />
      <KpiCard label={t('dashboard.kpi.successRate')} icon={<Percent />} value={formatPercent(m.success_rate, lang)} />
      <KpiCard label={t('dashboard.kpi.avgLatency')} icon={<Clock />} value={formatDuration(m.avg_processing_latency_ms, lang)} hint={t('dashboard.kpi.avgLatencyHint')} />
      <KpiCard label={t('dashboard.kpi.tps')} icon={<Gauge />} value={formatNumber(m.transactions_per_second, lang, 3)} hint={t('dashboard.kpi.tpsHint')} />
      <KpiCard label={t('dashboard.kpi.flagged')} icon={<ShieldAlert />} tone={m.flagged_transactions > 0 ? 'warn' : undefined} value={formatNumber(m.flagged_transactions, lang)} />
      {staff ? (
        <>
          <KpiCard label={t('dashboard.kpi.kafkaLag')} icon={<RadioTower />} tone={(m.kafka_consumer_lag ?? 0) > 0 ? 'warn' : 'good'} value={formatNumber(m.kafka_consumer_lag, lang)} hint={t('dashboard.kpi.kafkaLagHint')} />
          <KpiCard label={t('dashboard.kpi.activeSagas')} icon={<Layers />} value={formatNumber(m.active_sagas, lang)} />
        </>
      ) : null}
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
        <CardsSkeleton count={8} />
      ) : metrics.isError ? (
        <ErrorState error={metrics.error} onRetry={() => void metrics.refetch()} />
      ) : (
        <KpiGrid m={metrics.data} staff={staff} />
      )}
      {metrics.data && metrics.data.flagged_transactions > 0 && staff ? (
        <p className="flex items-center gap-2 text-sm text-amber-700 dark:text-amber-400">
          <AlertTriangle className="size-4" aria-hidden />
          {t('dashboard.flaggedNotice', { count: metrics.data.flagged_transactions })}
          {can(user?.role, 'readFraud') ? (
            <Link to="/fraud" className="font-medium underline">
              {t('nav.fraud')}
            </Link>
          ) : null}
        </p>
      ) : null}
      <Charts window={window} metrics={metrics.data} />
      {staff ? <StaffPanels /> : <CustomerPanels />}
      <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
        <Activity className="size-3.5" aria-hidden /> {t('dashboard.eventualConsistency')}
      </p>
    </div>
  )
}

