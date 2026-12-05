/**
 * "Money in motion" – the payment pipeline as a living map. Coins travel between services along
 * gradient paths; a branch peels failed / compensated payments off to the side.
 * Colours come only from the semantic palette (--c-brand, --c-warn, --c-flow, --c-good, --c-bad).
 *
 * "Hareketteki para" – ödeme hattı canlı bir harita olarak: paralar servisler arasında akar,
 * başarısız ödemeler bir yan kola ayrılır. Renkler yalnızca anlamsal paletten gelir.
 */
import { ArrowLeftRight, BookOpen, Hourglass, Layers, ShieldAlert, Undo2, type LucideIcon } from 'lucide-react'
import { useId } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { DashboardMetrics } from '@/api/types'
import { Card } from '@/components/ui/card'
import { useCountUp, useElementSize, useReducedMotion } from '@/hooks/use-motion'
import { formatNumber, formatPercent } from '@/lib/format'
import { cn } from '@/lib/utils'

type ColorKey = 'brand' | 'warn' | 'flow' | 'good' | 'bad'
const C: Record<ColorKey, string> = {
  brand: 'var(--c-brand)',
  warn: 'var(--c-warn)',
  flow: 'var(--c-flow)',
  good: 'var(--c-good)',
  bad: 'var(--c-bad)',
}

interface Stage {
  key: string
  service: string
  label: string
  value: number
  icon: LucideIcon
  color: ColorKey
  to?: string
}

interface Pt {
  x: number
  y: number
}

function Orb({ color, icon: Icon, size }: { color: ColorKey; icon: LucideIcon; size: number }) {
  const c = C[color]
  return (
    <span className="relative flex shrink-0 items-center justify-center" style={{ width: size, height: size }}>
      <span aria-hidden className="ff-breathe absolute -inset-3 rounded-full blur-xl" style={{ background: `color-mix(in oklch, ${c} 45%, transparent)` }} />
      <span
        aria-hidden
        className="ff-spin absolute inset-0 rounded-full"
        style={{ background: `conic-gradient(from 0deg, ${c}, color-mix(in oklch, ${c} 10%, transparent) 55%, ${c})` }}
      />
      <span
        className="relative flex items-center justify-center rounded-full bg-popover shadow-[inset_0_1px_0_rgb(255_255_255/0.6)]"
        style={{ width: size - 8, height: size - 8, color: c }}
      >
        <Icon className="size-[42%]" strokeWidth={2} aria-hidden />
      </span>
    </span>
  )
}

function CountUp({ value, lang, className }: { value: number; lang: string; className?: string }) {
  const v = useCountUp(value)
  return <span className={cn('tabular', className)}>{formatNumber(Math.round(v), lang)}</span>
}

function StageText({ s, total, lang, align }: { s: Stage; total: number; lang: string; align: 'center' | 'left' }) {
  const { t } = useTranslation()
  const pct = total > 0 ? s.value / total : 0
  return (
    <div className={cn('w-40', align === 'center' ? 'text-center' : 'text-left')}>
      <p className="text-[10.5px] font-semibold tracking-[0.14em] uppercase" style={{ color: C[s.color] }}>
        {s.service}
      </p>
      <CountUp value={s.value} lang={lang} className="block font-display text-[34px] leading-[1.05] font-semibold tracking-tight" />
      <p className="text-[13px] text-foreground/75">{s.label}</p>
      <p className="tabular mt-0.5 text-[11px] text-muted-foreground">{t('dashboard.flow.ofTotal', { pct: formatPercent(pct, lang) })}</p>
    </div>
  )
}

/** S-curve between two points (horizontal or vertical). */
function wave(a: Pt, b: Pt, vertical: boolean, amp: number) {
  if (vertical) {
    const d = b.y - a.y
    return `M ${a.x} ${a.y} C ${a.x + amp} ${a.y + d * 0.4}, ${b.x - amp} ${b.y - d * 0.4}, ${b.x} ${b.y}`
  }
  const d = b.x - a.x
  return `M ${a.x} ${a.y} C ${a.x + d * 0.4} ${a.y - amp}, ${b.x - d * 0.4} ${b.y + amp}, ${b.x} ${b.y}`
}

function Coins({ path, color, count, dur, reduced }: { path: string; color: string; count: number; dur: number; reduced: boolean }) {
  if (count <= 0) return null
  if (reduced) return null
  return (
    <>
      {Array.from({ length: count }).map((_, i) => (
        <g key={i} opacity="0">
          <circle r="7" fill={color} opacity="0.28" />
          <circle r="4.5" fill={color} />
          <circle r="1.8" fill="white" opacity="0.95" />
          <animateMotion dur={`${dur}s`} repeatCount="indefinite" path={path} begin={`${(-i * dur) / count}s`} calcMode="spline" keyTimes="0;1" keyPoints="0;1" keySplines="0.45 0 0.55 1" />
          <animate attributeName="opacity" values="0;1;1;0" keyTimes="0;0.12;0.85;1" dur={`${dur}s`} repeatCount="indefinite" begin={`${(-i * dur) / count}s`} />
        </g>
      ))}
    </>
  )
}

export function FlowMap({ m, staff, canFraud }: { m: DashboardMetrics; staff: boolean; canFraud: boolean }) {
  const { t, i18n } = useTranslation()
  const lang = i18n.language
  const uid = useId().replace(/:/g, '')
  const reduced = useReducedMotion()
  const [ref, { width }] = useElementSize<HTMLDivElement>()

  const total = m.successful_transactions + m.failed_transactions + m.pending_transactions
  const stages: Stage[] = [
    { key: 'payment', service: 'Payment', label: t('dashboard.flow.initiated'), value: total, icon: ArrowLeftRight, color: 'brand', to: '/transactions' },
    { key: 'fraud', service: 'Fraud', label: t('dashboard.flow.flagged'), value: m.flagged_transactions, icon: ShieldAlert, color: 'warn', to: canFraud ? '/fraud' : undefined },
    { key: 'account', service: 'Account', label: t('dashboard.flow.inFlight'), value: m.pending_transactions, icon: Hourglass, color: 'flow', to: '/lifecycle' },
    { key: 'ledger', service: 'Ledger', label: t('dashboard.flow.settled'), value: m.successful_transactions, icon: BookOpen, color: 'good', to: staff ? '/ledger' : '/transactions' },
  ]
  const failed: Stage = { key: 'failed', service: 'Saga', label: t('dashboard.flow.failed'), value: m.failed_transactions, icon: Undo2, color: 'bad', to: '/transactions?status=FAILED' }

  const vertical = width > 0 && width < 720
  const ORB = vertical ? 60 : 76
  const R = ORB / 2
  // geometry
  let pts: Pt[]
  let fp: Pt
  let height: number
  if (vertical) {
    const step = 150
    pts = stages.map((_, i) => ({ x: 72, y: 48 + i * step }))
    fp = { x: 72, y: pts[3]!.y + step }
    height = fp.y + 70
  } else {
    const pad = Math.max(90, width * 0.08)
    const gap = (width - pad * 2) / 3
    pts = stages.map((_, i) => ({ x: pad + i * gap, y: 92 }))
    fp = { x: pts[2]!.x + gap * 0.5, y: 340 }
    height = 410
  }
  const segs = pts.slice(0, -1).map((a, i) => {
    const b = pts[i + 1]!
    const from = vertical ? { x: a.x, y: a.y + R + 6 } : { x: a.x + R + 10, y: a.y }
    const to = vertical ? { x: b.x, y: b.y - R - 6 } : { x: b.x - R - 10, y: b.y }
    return { d: wave(from, to, vertical, vertical ? 26 : 30), from, to, c1: C[stages[i]!.color], c2: C[stages[i + 1]!.color] }
  })
  const p1 = pts[1]!
  const gutter = 18
  const branchFrom = vertical ? { x: p1.x - R - 4, y: p1.y } : { x: p1.x, y: p1.y + R + 122 }
  const branchTo = vertical ? { x: fp.x - 28 - 6, y: fp.y } : { x: fp.x - 28 - 8, y: fp.y }
  const branch = vertical
    ? `M ${branchFrom.x} ${branchFrom.y} C ${gutter} ${branchFrom.y}, ${gutter} ${branchFrom.y + 30}, ${gutter} ${branchFrom.y + 80} L ${gutter} ${branchTo.y - 80} C ${gutter} ${branchTo.y - 30}, ${gutter} ${branchTo.y}, ${branchTo.x} ${branchTo.y}`
    : `M ${branchFrom.x} ${branchFrom.y} C ${branchFrom.x} ${branchFrom.y + 70}, ${branchTo.x - 180} ${branchTo.y}, ${branchTo.x} ${branchTo.y}`
  const coinCount = (v: number) => (v <= 0 ? 0 : Math.min(4, 1 + Math.round(Math.log2(1 + v))))

  return (
    <Card className="relative gap-0 overflow-hidden px-5 pt-6 pb-4 sm:px-7">
      <div aria-hidden className="pointer-events-none absolute inset-0 opacity-60 [background-image:radial-gradient(color-mix(in_oklch,var(--c-brand)_22%,transparent)_1px,transparent_1px)] [background-size:22px_22px] [mask-image:radial-gradient(ellipse_70%_60%_at_50%_45%,black,transparent)]" />
      <div className="relative flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-xl font-semibold">{t('dashboard.flow.title')}</h2>
          <p className="mt-0.5 text-sm text-muted-foreground">{t('dashboard.flow.subtitle')}</p>
        </div>
        {staff && m.active_sagas !== null && m.active_sagas !== undefined ? (
          <span className="inline-flex items-center gap-2 rounded-full border border-brand/25 bg-brand/10 px-3 py-1 text-xs font-semibold text-brand">
            <span className="relative flex size-2">
              <span className="absolute inline-flex size-full animate-ping rounded-full bg-brand opacity-60 motion-reduce:animate-none" />
              <span className="relative inline-flex size-2 rounded-full bg-brand" />
            </span>
            <Layers className="size-3.5" aria-hidden />
            {t('dashboard.flow.activeSagas', { count: m.active_sagas })}
          </span>
        ) : null}
      </div>

      <div ref={ref} className="relative mt-2 w-full" style={{ height: width ? height : 410 }}>
        {width > 0 ? (
          <>
            <svg className="absolute inset-0 overflow-visible" width={width} height={height} aria-hidden>
              <defs>
                {segs.map((s, i) => (
                  <linearGradient key={i} id={`${uid}-g${i}`} gradientUnits="userSpaceOnUse" x1={s.from.x} y1={s.from.y} x2={s.to.x} y2={s.to.y}>
                    <stop offset="0" stopColor={s.c1} />
                    <stop offset="1" stopColor={s.c2} />
                  </linearGradient>
                ))}
                <linearGradient id={`${uid}-gb`} gradientUnits="userSpaceOnUse" x1={branchFrom.x} y1={branchFrom.y} x2={branchTo.x} y2={branchTo.y}>
                  <stop offset="0" stopColor={C.warn} />
                  <stop offset="1" stopColor={C.bad} />
                </linearGradient>
              </defs>
              {segs.map((s, i) => (
                <g key={i}>
                  <path d={s.d} fill="none" stroke={`url(#${uid}-g${i})`} strokeOpacity="0.16" strokeWidth="14" strokeLinecap="round" />
                  <path d={s.d} fill="none" stroke={`url(#${uid}-g${i})`} strokeWidth="2.5" strokeLinecap="round" />
                  <path d={s.d} fill="none" stroke={`url(#${uid}-g${i})`} strokeWidth="2.5" strokeLinecap="round" strokeDasharray="2 10" className="ff-flow-line" strokeOpacity="0.9" />
                  <Coins path={s.d} color={s.c2} count={coinCount(stages[i + 1]!.value || stages[i]!.value)} dur={2.8} reduced={reduced} />
                </g>
              ))}
              <path d={branch} fill="none" stroke={`url(#${uid}-gb)`} strokeOpacity="0.14" strokeWidth="12" strokeLinecap="round" />
              <path d={branch} fill="none" stroke={`url(#${uid}-gb)`} strokeWidth="2" strokeLinecap="round" strokeDasharray="5 7" className="ff-flow-line" />
              <circle cx={branchFrom.x} cy={branchFrom.y} r="4" fill={C.warn} />
              <circle cx={branchFrom.x} cy={branchFrom.y} r="8" fill={C.warn} opacity="0.2" />
              <Coins path={branch} color={C.bad} count={Math.min(3, coinCount(failed.value))} dur={3.6} reduced={reduced} />
            </svg>

            {stages.map((s, i) => {
              const p = pts[i]!
              const inner = (
                <>
                  <Orb color={s.color} icon={s.icon} size={ORB} />
                  <StageText s={s} total={total} lang={lang} align={vertical ? 'left' : 'center'} />
                </>
              )
              const cls = cn(
                'absolute flex rounded-3xl p-1.5 transition-transform duration-300 focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none',
                vertical ? 'flex-row items-center gap-4' : 'flex-col items-center gap-3',
                s.to && 'hover:-translate-y-0.5',
              )
              const style = vertical ? { left: p.x - R - 6, top: p.y - R - 6 } : { left: p.x - 80 - 6, top: p.y - R - 6, width: 172 }
              return s.to ? (
                <Link key={s.key} to={s.to} className={cls} style={style} aria-label={`${s.service}: ${s.value} ${s.label}`}>
                  {inner}
                </Link>
              ) : (
                <div key={s.key} className={cls} style={style}>
                  {inner}
                </div>
              )
            })}

            <Link
              to={failed.to!}
              className={cn('absolute flex flex-row items-center rounded-3xl p-1.5 transition-transform duration-300 hover:-translate-y-0.5 focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none', vertical ? 'gap-4' : 'gap-3')}
              style={{ left: fp.x - 34, top: fp.y - 34 }}
              aria-label={`${failed.value} ${failed.label}`}
            >
              <Orb color="bad" icon={Undo2} size={56} />
              <div className="text-left">
                <CountUp value={failed.value} lang={lang} className="block font-display text-2xl leading-none font-semibold tracking-tight" />
                <p className="mt-1 text-xs leading-snug text-foreground/75">{failed.label}</p>
                <p className="tabular text-[11px] text-muted-foreground">{t('dashboard.flow.ofTotal', { pct: formatPercent(total > 0 ? failed.value / total : 0, lang) })}</p>
              </div>
            </Link>
          </>
        ) : null}
      </div>
    </Card>
  )
}
