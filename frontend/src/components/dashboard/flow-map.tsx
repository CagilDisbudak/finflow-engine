/**
 * "Money in motion" – the payment pipeline drawn as a flow between services, fed by dashboard metrics.
 * "Hareketteki para" – ödeme hattının servisler arası akış olarak çizimi (dashboard metriklerinden).
 */
import { ArrowLeftRight, BookOpen, Hourglass, Layers, ShieldAlert, XCircle, type LucideIcon } from 'lucide-react'
import { Fragment } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { DashboardMetrics } from '@/api/types'
import { Card } from '@/components/ui/card'
import { formatNumber, formatPercent } from '@/lib/format'
import { cn } from '@/lib/utils'

type Tone = 'brand' | 'warn' | 'flow' | 'good' | 'bad'

const TONES: Record<Tone, { orb: string; ring: string; bar: string }> = {
  brand: { orb: 'from-[oklch(0.62_0.22_290)] to-[oklch(0.5_0.24_280)]', ring: 'ring-primary/20', bar: 'bg-primary' },
  warn: { orb: 'from-[oklch(0.82_0.15_75)] to-[oklch(0.7_0.17_55)]', ring: 'ring-amber-400/25', bar: 'bg-amber-500' },
  flow: { orb: 'from-[oklch(0.78_0.13_200)] to-[oklch(0.62_0.14_230)]', ring: 'ring-sky-400/25', bar: 'bg-sky-500' },
  good: { orb: 'from-[oklch(0.78_0.15_165)] to-[oklch(0.62_0.15_160)]', ring: 'ring-emerald-400/25', bar: 'bg-emerald-500' },
  bad: { orb: 'from-[oklch(0.72_0.18_20)] to-[oklch(0.6_0.21_15)]', ring: 'ring-rose-400/25', bar: 'bg-rose-500' },
}

interface Stage {
  service: string
  label: string
  value: number
  icon: LucideIcon
  tone: Tone
  to?: string
}

function Node({ s, total, lang }: { s: Stage; total: number; lang: string }) {
  const { t } = useTranslation()
  const tone = TONES[s.tone]
  const pct = total > 0 ? s.value / total : 0
  const body = (
    <div className="flex items-center gap-4 md:flex-col md:items-center md:gap-3 md:text-center">
      <span className={cn('ff-float relative flex size-14 shrink-0 items-center justify-center rounded-full bg-gradient-to-br text-white shadow-[0_10px_24px_-10px_currentColor] ring-8', tone.orb, tone.ring)}>
        <s.icon className="size-6" strokeWidth={1.9} aria-hidden />
      </span>
      <div className="min-w-0 flex-1 md:w-full">
        <p className="text-[11px] font-semibold tracking-[0.1em] text-muted-foreground uppercase">{s.service}</p>
        <p className="tabular font-display text-3xl leading-tight font-semibold tracking-tight">{formatNumber(s.value, lang)}</p>
        <p className="text-sm text-foreground/80">{s.label}</p>
        <div className="mt-2 h-1 w-full overflow-hidden rounded-full bg-muted md:mx-auto md:w-24" aria-hidden>
          <div className={cn('h-full rounded-full', tone.bar)} style={{ width: `${Math.max(pct * 100, s.value > 0 ? 4 : 0)}%` }} />
        </div>
        <p className="tabular mt-1 text-[11px] text-muted-foreground">{t('dashboard.flow.ofTotal', { pct: formatPercent(pct, lang) })}</p>
      </div>
    </div>
  )
  return s.to ? (
    <Link to={s.to} className="block rounded-2xl p-2 transition-colors hover:bg-white/50 focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none dark:hover:bg-white/5">
      {body}
    </Link>
  ) : (
    <div className="p-2">{body}</div>
  )
}

/** Animated connector: horizontal on desktop, vertical on phones. */
function Connector() {
  return (
    <div className="flex items-center justify-center md:mt-6 md:min-w-10 md:flex-1 md:self-start" aria-hidden>
      <div className="relative hidden h-6 w-full items-center md:flex">
        <svg className="h-6 w-full overflow-visible text-flow" preserveAspectRatio="none" viewBox="0 0 100 24">
          <line x1="2" y1="12" x2="96" y2="12" stroke="currentColor" strokeOpacity="0.18" strokeWidth="6" strokeLinecap="round" vectorEffect="non-scaling-stroke" />
          <line x1="2" y1="12" x2="96" y2="12" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" className="ff-flow-line" vectorEffect="non-scaling-stroke" />
        </svg>
        <svg className="absolute -right-1 size-3 text-flow" viewBox="0 0 12 12">
          <path d="M3 1.5 9 6l-6 4.5" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </div>
      <svg className="h-8 w-6 text-flow md:hidden" viewBox="0 0 24 32">
        <line x1="12" y1="0" x2="12" y2="32" stroke="currentColor" strokeOpacity="0.18" strokeWidth="6" strokeLinecap="round" />
        <line x1="12" y1="0" x2="12" y2="32" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" className="ff-flow-line" />
      </svg>
    </div>
  )
}

export function FlowMap({ m, staff, canFraud }: { m: DashboardMetrics; staff: boolean; canFraud: boolean }) {
  const { t, i18n } = useTranslation()
  const lang = i18n.language
  const total = m.successful_transactions + m.failed_transactions + m.pending_transactions
  const stages: Stage[] = [
    { service: 'Payment', label: t('dashboard.flow.initiated'), value: total, icon: ArrowLeftRight, tone: 'brand', to: '/transactions' },
    { service: 'Fraud', label: t('dashboard.flow.flagged'), value: m.flagged_transactions, icon: ShieldAlert, tone: 'warn', to: canFraud ? '/fraud' : undefined },
    { service: 'Account', label: t('dashboard.flow.inFlight'), value: m.pending_transactions, icon: Hourglass, tone: 'flow', to: '/lifecycle' },
    { service: 'Ledger', label: t('dashboard.flow.settled'), value: m.successful_transactions, icon: BookOpen, tone: 'good', to: staff ? '/ledger' : '/transactions' },
  ]
  return (
    <Card className="relative gap-0 overflow-hidden px-5 py-6 sm:px-7">
      <div aria-hidden className="pointer-events-none absolute -top-24 -right-24 size-72 rounded-full bg-flow/15 blur-3xl" />
      <div className="relative flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-xl font-semibold">{t('dashboard.flow.title')}</h2>
          <p className="mt-0.5 text-sm text-muted-foreground">{t('dashboard.flow.subtitle')}</p>
        </div>
        {staff && m.active_sagas !== null && m.active_sagas !== undefined ? (
          <span className="inline-flex items-center gap-2 rounded-full border border-primary/20 bg-primary/10 px-3 py-1 text-xs font-semibold text-primary">
            <span className="relative flex size-2">
              <span className="absolute inline-flex size-full animate-ping rounded-full bg-primary opacity-60 motion-reduce:animate-none" />
              <span className="relative inline-flex size-2 rounded-full bg-primary" />
            </span>
            <Layers className="size-3.5" aria-hidden />
            {t('dashboard.flow.activeSagas', { count: m.active_sagas })}
          </span>
        ) : null}
      </div>
      <div className="relative mt-6 flex flex-col md:flex-row md:items-center">
        {stages.map((s, i) => (
          <Fragment key={s.service}>
            {i > 0 ? <Connector /> : null}
            <div className="md:w-[17%] md:shrink-0">
              <Node s={s} total={total} lang={lang} />
            </div>
          </Fragment>
        ))}
      </div>
      <div className="relative mt-5 flex items-center gap-3 rounded-2xl border border-rose-200/70 bg-rose-50/60 px-4 py-3 dark:border-rose-500/20 dark:bg-rose-500/10">
        <span className="flex size-9 shrink-0 items-center justify-center rounded-full bg-gradient-to-br from-[oklch(0.72_0.18_20)] to-[oklch(0.6_0.21_15)] text-white">
          <XCircle className="size-4.5" aria-hidden />
        </span>
        <p className="text-sm">
          <span className="tabular font-display text-lg font-semibold">{formatNumber(m.failed_transactions, lang)}</span> <span className="text-foreground/80">{t('dashboard.flow.failed')}</span>
        </p>
        <span className="tabular ml-auto text-xs text-muted-foreground">{t('dashboard.flow.ofTotal', { pct: formatPercent(total > 0 ? m.failed_transactions / total : 0, lang) })}</span>
      </div>
    </Card>
  )
}
