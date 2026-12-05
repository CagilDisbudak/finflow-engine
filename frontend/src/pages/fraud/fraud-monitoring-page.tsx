/**
 * Fraud monitoring: stats, risk distribution, decisions, model info and the alerts table.
 * Dolandırıcılık izleme: istatistikler, risk dağılımı, kararlar, model bilgisi ve uyarılar.
 *
 * Data: GET /fraud/stats, /fraud/alerts, /reports/fraud-alerts (export)
 */
import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, Brain, ShieldAlert } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { fraudApi } from '@/api/services/fraud'
import { reportsApi } from '@/api/services/reporting'
import { ALERT_STATUSES, RISK_LEVELS, type FraudAlertFilters } from '@/api/types'
import { CategoryBarChart, RiskDistributionChart } from '@/components/charts/charts'
import { ChartCard } from '@/components/charts/chart-card'
import { DownloadButtons } from '@/components/common/download-buttons'
import { DateRangeFilter, FilterBar, SearchInput, SelectFilter } from '@/components/common/filters'
import { KpiCard } from '@/components/common/kpi-card'
import { MoneyText } from '@/components/common/money'
import { PageHeader } from '@/components/common/page-header'
import { Pagination } from '@/components/common/pagination'
import { CardsSkeleton, EmptyState, ErrorState, QueryState, TableSkeleton } from '@/components/common/states'
import { StatusBadge } from '@/components/common/status-badge'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { useListParams } from '@/hooks/use-list-params'
import { dayEndIso, dayStartIso, formatDateTime, formatNumber, shortId } from '@/lib/format'
import { useCan } from '@/providers/auth-context'

const KEYS = ['search', 'status', 'risk_level', 'from', 'to'] as const

export default function FraudMonitoringPage() {
  const { t, i18n } = useTranslation()
  const navigate = useNavigate()
  const canReview = useCan('reviewFraud')
  const { values, page, pageSize, set, setPage, setPageSize, reset } = useListParams(KEYS)
  const stats = useQuery({ queryKey: ['fraud', 'stats'], queryFn: fraudApi.stats, refetchInterval: 30_000 })
  const filters: FraudAlertFilters = {
    page,
    page_size: pageSize,
    search: values.search,
    status: values.status as FraudAlertFilters['status'],
    risk_level: values.risk_level as FraudAlertFilters['risk_level'],
    date_from: dayStartIso(values.from),
    date_to: dayEndIso(values.to),
  }
  const alerts = useQuery({ queryKey: ['fraud', 'alerts', filters], queryFn: () => fraudApi.alerts(filters), placeholderData: (p) => p, refetchInterval: 20_000 })

  return (
    <div className="space-y-6">
      <PageHeader
        icon={<ShieldAlert />}
        title={t('fraud.title')}
        description={canReview ? t('fraud.subtitleReviewer') : t('fraud.subtitleReadOnly')}
        actions={<DownloadButtons fetcher={(f) => reportsApi.exportFraudAlerts(f, { status: values.status, risk_level: values.risk_level, date_from: filters.date_from, date_to: filters.date_to })} />}
      />
      {stats.isPending ? (
        <CardsSkeleton count={4} />
      ) : stats.isError ? (
        <ErrorState error={stats.error} onRetry={() => void stats.refetch()} compact />
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <KpiCard label={t('fraud.openAlerts')} icon={<AlertTriangle />} tone={stats.data.open_alerts > 0 ? 'warn' : 'good'} value={formatNumber(stats.data.open_alerts, i18n.language)} />
          <KpiCard
            label={t('fraud.assessed')}
            value={formatNumber(
              Object.values(stats.data.risk_distribution).reduce((a, b) => a + (b ?? 0), 0),
              i18n.language,
            )}
            hint={t('fraud.assessedHint')}
          />
          <KpiCard label={t('fraud.highRisk')} tone="bad" value={formatNumber((stats.data.risk_distribution.HIGH ?? 0) + (stats.data.risk_distribution.CRITICAL ?? 0), i18n.language)} hint={t('fraud.highRiskHint')} />
          <KpiCard
            label={t('fraud.model')}
            icon={<Brain />}
            value={<span className="text-lg">{stats.data.model.version}</span>}
            hint={
              <>
                {stats.data.model.trained_at ? t('fraud.trainedAt', { time: formatDateTime(stats.data.model.trained_at, i18n.language) }) : null}
                {stats.data.model.educational ? <span className="ml-1 rounded bg-amber-500/15 px-1 text-amber-700 dark:text-amber-400">{t('fraud.educationalModel')}</span> : null}
              </>
            }
          />
        </div>
      )}
      <div className="grid gap-4 xl:grid-cols-2">
        <ChartCard
          title={t('fraud.riskDistribution')}
          chart={stats.data ? <RiskDistributionChart distribution={stats.data.risk_distribution} /> : <TableSkeleton rows={4} cols={1} />}
          table={
            <Table>
              <TableBody>
                {RISK_LEVELS.map((r) => (
                  <TableRow key={r}>
                    <TableCell>
                      <StatusBadge kind="risk" value={r} />
                    </TableCell>
                    <TableCell className="text-right tabular">{stats.data?.risk_distribution[r] ?? 0}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          }
        />
        <ChartCard
          title={t('fraud.decisions')}
          chart={
            stats.data ? (
              Object.keys(stats.data.decisions).length === 0 ? (
                <EmptyState title={t('dashboard.noData')} />
              ) : (
                <CategoryBarChart label={t('fraud.decisions')} color="var(--series-7)" data={Object.entries(stats.data.decisions).map(([k, v]) => ({ name: t(`status.decision.${k}`, { defaultValue: t(`status.alert.${k}`, { defaultValue: k }) }), value: v }))} />
              )
            ) : (
              <TableSkeleton rows={3} cols={1} />
            )
          }
          table={
            <Table>
              <TableBody>
                {Object.entries(stats.data?.decisions ?? {}).map(([k, v]) => (
                  <TableRow key={k}>
                    <TableCell>{t(`status.decision.${k}`, { defaultValue: k })}</TableCell>
                    <TableCell className="text-right tabular">{v}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          }
        />
      </div>
      <Card>
        <CardHeader>
          <CardTitle className="text-base">{t('fraud.alerts')}</CardTitle>
        </CardHeader>
        <CardContent>
          <FilterBar onReset={reset}>
            <SearchInput value={values.search} onChange={(v) => set({ search: v })} />
            <SelectFilter label={t('common.status')} value={values.status} onChange={(v) => set({ status: v })} options={ALERT_STATUSES.map((s) => ({ value: s, label: t(`status.alert.${s}`) }))} />
            <SelectFilter label={t('fraud.riskLevel')} value={values.risk_level} onChange={(v) => set({ risk_level: v })} options={RISK_LEVELS.map((s) => ({ value: s, label: t(`status.risk.${s}`) }))} />
            <DateRangeFilter from={values.from} to={values.to} onChange={(r) => set({ from: r.from, to: r.to })} />
          </FilterBar>
          <QueryState query={alerts} isEmpty={(d) => d.items.length === 0} empty={<EmptyState title={t('fraud.noAlerts')} />}>
            {(d) => (
              <>
                <div className="overflow-x-auto">
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>{t('common.createdAt')}</TableHead>
                        <TableHead>{t('fraud.riskLevel')}</TableHead>
                        <TableHead className="text-right">{t('fraud.riskScore')}</TableHead>
                        <TableHead>{t('fraud.decision')}</TableHead>
                        <TableHead>{t('common.status')}</TableHead>
                        <TableHead className="text-right">{t('payment.amount')}</TableHead>
                        <TableHead>{t('fraud.topRule')}</TableHead>
                        <TableHead>{t('payment.payment')}</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {d.items.map((a) => {
                        const top = [...a.rule_hits].sort((x, y) => y.score - x.score)[0]
                        return (
                          <TableRow key={a.id} className="cursor-pointer" onClick={(e) => !(e.target as HTMLElement).closest('a') && void navigate(`/fraud/alerts/${a.id}`)}>
                            <TableCell className="text-xs whitespace-nowrap tabular">{formatDateTime(a.created_at, i18n.language)}</TableCell>
                            <TableCell>
                              <StatusBadge kind="risk" value={a.risk_level} />
                            </TableCell>
                            <TableCell className="text-right font-semibold tabular">{a.risk_score}</TableCell>
                            <TableCell>
                              <StatusBadge kind="decision" value={a.decision} dot={false} />
                            </TableCell>
                            <TableCell>
                              <StatusBadge kind="alert" value={a.status} />
                            </TableCell>
                            <TableCell className="text-right">
                              <MoneyText amount={a.amount} currency={a.currency} />
                            </TableCell>
                            <TableCell className="text-xs">{top ? t(`fraud.rules.${top.rule}`, { defaultValue: top.rule }) : '—'}</TableCell>
                            <TableCell>
                              <Link to={`/payments/${a.payment_id}`} className="font-mono text-xs text-primary hover:underline">
                                {shortId(a.payment_id)}
                              </Link>
                            </TableCell>
                          </TableRow>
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
    </div>
  )
}
