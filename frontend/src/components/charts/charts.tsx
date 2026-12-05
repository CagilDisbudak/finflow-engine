/**
 * Recharts wrappers themed with CSS variables (light/dark aware).
 * CSS değişkenleriyle temalandırılmış Recharts bileşenleri.
 *
 * Data-viz rules applied: one y-axis per chart (counts and money are separate charts), status
 * colours only for statuses (with legend + labels), recessive grid, hover tooltips, table views.
 */
import { useTranslation } from 'react-i18next'
import { Area, AreaChart, Bar, BarChart, CartesianGrid, Cell, LabelList, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import type { RiskLevel, TimeseriesPoint } from '@/api/types'
import { RISK_LEVELS } from '@/api/types'
import { formatNumber } from '@/lib/format'
import { amountToChartNumber, intlLocale } from '@/lib/money'

const AXIS = { stroke: 'var(--chart-axis)', fontSize: 11, tickLine: false, axisLine: false } as const

const RISK_COLORS: Record<RiskLevel, string> = {
  LOW: 'var(--status-good)',
  MEDIUM: 'var(--status-warning)',
  HIGH: 'var(--status-serious)',
  CRITICAL: 'var(--status-critical)',
}

interface TooltipEntry {
  name?: string | number
  value?: number | string | Array<number | string>
  color?: string
  dataKey?: string | number
}

function ChartTooltip({ active, payload, label, formatLabel, formatValue }: { active?: boolean; payload?: TooltipEntry[]; label?: string | number; formatLabel?: (l: string | number) => string; formatValue?: (v: number) => string }) {
  if (!active || !payload?.length) return null
  return (
    <div className="rounded-lg border bg-popover px-3 py-2 text-xs text-popover-foreground shadow-pop">
      {label !== undefined ? <p className="mb-1 font-medium">{formatLabel ? formatLabel(label) : label}</p> : null}
      {payload.map((p) => (
        <p key={String(p.dataKey ?? p.name)} className="flex items-center gap-2">
          <span className="size-2 rounded-sm" style={{ background: p.color }} aria-hidden />
          <span className="text-muted-foreground">{p.name}</span>
          <span className="ml-auto font-medium tabular">{typeof p.value === 'number' && formatValue ? formatValue(p.value) : String(p.value)}</span>
        </p>
      ))}
    </div>
  )
}

function bucketLabel(iso: string | number, language: string, window: string) {
  const d = new Date(String(iso))
  if (Number.isNaN(d.getTime())) return String(iso)
  const long = window === '7d' || window === '30d'
  return new Intl.DateTimeFormat(intlLocale(language), long ? { month: 'short', day: 'numeric' } : { hour: '2-digit', minute: '2-digit' }).format(d)
}

/** Completed / failed / pending counts per bucket (stacked bars). */
export function OutcomeChart({ points, window }: { points: TimeseriesPoint[]; window: string }) {
  const { t, i18n } = useTranslation()
  const data = points.map((p) => ({ bucket: p.bucket_start, completed: p.completed, failed: p.failed, pending: p.pending }))
  return (
    <div className="h-64" role="img" aria-label={t('dashboard.charts.outcomesLabel')}>
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: -12 }} barCategoryGap="20%">
          <CartesianGrid vertical={false} stroke="var(--chart-grid)" />
          <XAxis dataKey="bucket" {...AXIS} tickFormatter={(v: string) => bucketLabel(v, i18n.language, window)} minTickGap={16} />
          <YAxis {...AXIS} allowDecimals={false} />
          <Tooltip cursor={{ fill: 'var(--muted)', opacity: 0.5 }} content={<ChartTooltip formatLabel={(l) => bucketLabel(l, i18n.language, window)} formatValue={(v) => formatNumber(v, i18n.language)} />} />
          <Legend iconType="square" iconSize={10} wrapperStyle={{ fontSize: 12 }} />
          <Bar dataKey="completed" name={t('status.payment.COMPLETED')} stackId="a" fill="var(--status-good)" stroke="var(--card)" strokeWidth={1} />
          <Bar dataKey="pending" name={t('dashboard.pending')} stackId="a" fill="var(--status-warning)" stroke="var(--card)" strokeWidth={1} />
          <Bar dataKey="failed" name={t('status.payment.FAILED')} stackId="a" fill="var(--status-critical)" stroke="var(--card)" strokeWidth={1} radius={[4, 4, 0, 0]} />
        </BarChart>
      </ResponsiveContainer>
    </div>
  )
}

/** Volume per bucket (single series → no legend; title names it). */
export function VolumeChart({ points, window }: { points: TimeseriesPoint[]; window: string }) {
  const { t, i18n } = useTranslation()
  const data = points.map((p) => ({ bucket: p.bucket_start, volume: amountToChartNumber(p.volume) }))
  return (
    <div className="h-64" role="img" aria-label={t('dashboard.charts.volumeLabel')}>
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: 0 }}>
          <defs>
            <linearGradient id="ff-volume" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="var(--series-1)" stopOpacity={0.35} />
              <stop offset="100%" stopColor="var(--series-1)" stopOpacity={0.02} />
            </linearGradient>
          </defs>
          <CartesianGrid vertical={false} stroke="var(--chart-grid)" />
          <XAxis dataKey="bucket" {...AXIS} tickFormatter={(v: string) => bucketLabel(v, i18n.language, window)} minTickGap={16} />
          <YAxis {...AXIS} tickFormatter={(v: number) => formatNumber(v, i18n.language, 0)} width={56} />
          <Tooltip cursor={{ stroke: 'var(--chart-axis)', strokeDasharray: '3 3' }} content={<ChartTooltip formatLabel={(l) => bucketLabel(l, i18n.language, window)} formatValue={(v) => formatNumber(v, i18n.language)} />} />
          <Area type="monotone" dataKey="volume" name={t('dashboard.volume')} stroke="var(--series-1)" strokeWidth={2} fill="url(#ff-volume)" activeDot={{ r: 4, strokeWidth: 2, stroke: 'var(--card)' }} />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  )
}

/** Risk distribution: horizontal bars with status colours, category labels on the axis and values on bars. */
export function RiskDistributionChart({ distribution }: { distribution: Partial<Record<RiskLevel, number>> }) {
  const { t, i18n } = useTranslation()
  const data = RISK_LEVELS.map((level) => ({ level, label: t(`status.risk.${level}`), count: distribution[level] ?? 0 }))
  return (
    <div className="h-52" role="img" aria-label={t('fraud.riskDistributionLabel', { values: data.map((d) => `${d.label}: ${d.count}`).join(', ') })}>
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} layout="vertical" margin={{ top: 4, right: 40, bottom: 4, left: 8 }} barCategoryGap="25%">
          <CartesianGrid horizontal={false} stroke="var(--chart-grid)" />
          <XAxis type="number" {...AXIS} allowDecimals={false} />
          <YAxis type="category" dataKey="label" {...AXIS} width={90} />
          <Tooltip cursor={{ fill: 'var(--muted)', opacity: 0.5 }} content={<ChartTooltip formatValue={(v) => formatNumber(v, i18n.language)} />} />
          <Bar dataKey="count" name={t('fraud.count')} radius={[0, 4, 4, 0]}>
            {data.map((d) => (
              <Cell key={d.level} fill={RISK_COLORS[d.level]} />
            ))}
            <LabelList dataKey="count" position="right" className="fill-foreground text-xs" formatter={(v: unknown) => formatNumber(Number(v), i18n.language)} />
          </Bar>
        </BarChart>
      </ResponsiveContainer>
    </div>
  )
}

/** Generic single-series horizontal bar chart for categorical counts. */
export function CategoryBarChart({ data, label, color = 'var(--series-1)' }: { data: Array<{ name: string; value: number }>; label: string; color?: string }) {
  const { i18n } = useTranslation()
  return (
    <div style={{ height: Math.max(120, data.length * 34 + 20) }} role="img" aria-label={`${label}: ${data.map((d) => `${d.name} ${d.value}`).join(', ')}`}>
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} layout="vertical" margin={{ top: 4, right: 40, bottom: 4, left: 8 }} barCategoryGap="25%">
          <CartesianGrid horizontal={false} stroke="var(--chart-grid)" />
          <XAxis type="number" {...AXIS} allowDecimals={false} />
          <YAxis type="category" dataKey="name" {...AXIS} width={120} />
          <Tooltip cursor={{ fill: 'var(--muted)', opacity: 0.5 }} content={<ChartTooltip formatValue={(v) => formatNumber(v, i18n.language)} />} />
          <Bar dataKey="value" name={label} fill={color} radius={[0, 4, 4, 0]}>
            <LabelList dataKey="value" position="right" className="fill-foreground text-xs" />
          </Bar>
        </BarChart>
      </ResponsiveContainer>
    </div>
  )
}
