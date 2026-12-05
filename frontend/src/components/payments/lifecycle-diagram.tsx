/**
 * Payment lifecycle state diagram (ARCHITECTURE.md §5) highlighting the path taken.
 * Ödeme yaşam döngüsü durum diyagramı; izlenen yol vurgulanır.
 */
import { useTranslation } from 'react-i18next'
import type { PaymentStatus, StatusHistoryEntry } from '@/api/types'
import { edgeId, LIFECYCLE_EDGES, pathFromHistory } from '@/lib/lifecycle'
import { isTerminalPaymentStatus, toneFor, type Tone } from '@/lib/status'
import { cn } from '@/lib/utils'

const W = 132
const H = 40

const POS: Record<PaymentStatus, { x: number; y: number }> = {
  CREATED: { x: 10, y: 50 },
  VALIDATING: { x: 175, y: 50 },
  FRAUD_CHECK: { x: 340, y: 50 },
  FUNDS_RESERVED: { x: 505, y: 50 },
  PROCESSING: { x: 670, y: 50 },
  COMPLETED: { x: 838, y: 50 },
  REVERSING: { x: 838, y: 150 },
  REVERSED: { x: 838, y: 250 },
  CANCELLED: { x: 257, y: 235 },
  FAILED: { x: 587, y: 235 },
}

const SVG_TONE: Record<Tone, { fill: string; stroke: string; text: string }> = {
  neutral: { fill: 'fill-slate-100 dark:fill-slate-800', stroke: 'stroke-slate-500', text: 'fill-slate-800 dark:fill-slate-100' },
  info: { fill: 'fill-sky-50 dark:fill-sky-950', stroke: 'stroke-sky-500', text: 'fill-sky-800 dark:fill-sky-200' },
  progress: { fill: 'fill-cyan-50 dark:fill-cyan-950', stroke: 'stroke-cyan-500', text: 'fill-cyan-800 dark:fill-cyan-200' },
  violet: { fill: 'fill-violet-50 dark:fill-violet-950', stroke: 'stroke-violet-500', text: 'fill-violet-800 dark:fill-violet-200' },
  indigo: { fill: 'fill-indigo-50 dark:fill-indigo-950', stroke: 'stroke-indigo-500', text: 'fill-indigo-800 dark:fill-indigo-200' },
  success: { fill: 'fill-emerald-50 dark:fill-emerald-950', stroke: 'stroke-emerald-500', text: 'fill-emerald-800 dark:fill-emerald-200' },
  teal: { fill: 'fill-teal-50 dark:fill-teal-950', stroke: 'stroke-teal-500', text: 'fill-teal-800 dark:fill-teal-200' },
  warning: { fill: 'fill-amber-50 dark:fill-amber-950', stroke: 'stroke-amber-500', text: 'fill-amber-800 dark:fill-amber-200' },
  serious: { fill: 'fill-orange-50 dark:fill-orange-950', stroke: 'stroke-orange-500', text: 'fill-orange-800 dark:fill-orange-200' },
  danger: { fill: 'fill-rose-50 dark:fill-rose-950', stroke: 'stroke-rose-500', text: 'fill-rose-800 dark:fill-rose-200' },
  muted: { fill: 'fill-zinc-100 dark:fill-zinc-800', stroke: 'stroke-zinc-500', text: 'fill-zinc-700 dark:fill-zinc-200' },
}

/** Incoming-edge counts per target, used to fan edge endpoints out. */
function entryOffsets() {
  const byTarget = new Map<string, string[]>()
  for (const e of LIFECYCLE_EDGES) {
    if (e.to === 'CANCELLED' || e.to === 'FAILED') {
      const list = byTarget.get(e.to) ?? []
      list.push(edgeId(e.from, e.to))
      byTarget.set(e.to, list)
    }
  }
  const offsets = new Map<string, number>()
  for (const list of byTarget.values()) {
    list.forEach((id, i) => offsets.set(id, (i - (list.length - 1) / 2) * 22))
  }
  return offsets
}
const OFFSETS = entryOffsets()

function edgePath(from: PaymentStatus, to: PaymentStatus): { d: string; labelAt?: { x: number; y: number } } {
  const a = POS[from]
  const b = POS[to]
  if (from === 'FRAUD_CHECK' && to === 'PROCESSING') {
    const sx = a.x + W / 2
    const tx = b.x + W / 2
    return { d: `M ${sx} ${a.y} C ${sx} ${a.y - 42}, ${tx} ${b.y - 42}, ${tx} ${b.y - 2}`, labelAt: { x: (sx + tx) / 2, y: a.y - 36 } }
  }
  if (from === 'COMPLETED' && to === 'REVERSING') {
    const x = a.x + 44
    return { d: `M ${x} ${a.y + H} L ${x} ${b.y - 2}` }
  }
  if (from === 'REVERSING' && to === 'COMPLETED') {
    const x = a.x + 88
    return { d: `M ${x} ${a.y} L ${x} ${b.y + H + 2}`, labelAt: { x: x + 8, y: (a.y + b.y + H) / 2 } }
  }
  if (from === 'REVERSING' && to === 'REVERSED') {
    const x = a.x + W / 2
    return { d: `M ${x} ${a.y + H} L ${x} ${b.y - 2}` }
  }
  if (a.y === b.y) {
    return { d: `M ${a.x + W} ${a.y + H / 2} L ${b.x - 2} ${b.y + H / 2}` }
  }
  // Down into the failure row.
  const sx = a.x + W / 2
  const sy = a.y + H
  const tx = b.x + W / 2 + (OFFSETS.get(edgeId(from, to)) ?? 0)
  const ty = b.y - 2
  return { d: `M ${sx} ${sy} C ${sx} ${sy + 70}, ${tx} ${ty - 70}, ${tx} ${ty}` }
}

export function LifecycleDiagram({ history, current, className }: { history?: StatusHistoryEntry[]; current?: PaymentStatus; className?: string }) {
  const { t } = useTranslation()
  const path = pathFromHistory(history, current)
  const active = current && !isTerminalPaymentStatus(current)
  const summary = path.visited.map((s) => t(`status.payment.${s}`)).join(' → ')

  return (
    <div className={cn('w-full', className)}>
      <div className="overflow-x-auto">
        <svg viewBox="0 0 1050 290" className="min-w-[740px]" role="img" aria-label={t('lifecycle.diagramLabel', { path: summary || '—' })}>
          <defs>
            <marker id="ff-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
              <path d="M 0 0 L 10 5 L 0 10 z" className="fill-muted-foreground/50" />
            </marker>
            <marker id="ff-arrow-taken" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
              <path d="M 0 0 L 10 5 L 0 10 z" className="fill-primary" />
            </marker>
          </defs>

          {LIFECYCLE_EDGES.map((e) => {
            const id = edgeId(e.from, e.to)
            const taken = path.edges.has(id)
            const geo = edgePath(e.from, e.to)
            return (
              <g key={id}>
                <path
                  d={geo.d}
                  fill="none"
                  className={taken ? 'stroke-primary' : 'stroke-muted-foreground/35'}
                  strokeWidth={taken ? 2.5 : 1.25}
                  strokeDasharray={taken ? undefined : '4 4'}
                  markerEnd={taken ? 'url(#ff-arrow-taken)' : 'url(#ff-arrow)'}
                >
                  <title>
                    {t(`status.payment.${e.from}`)} → {t(`status.payment.${e.to}`)}
                  </title>
                </path>
                {e.note && geo.labelAt ? (
                  <text x={geo.labelAt.x} y={geo.labelAt.y} textAnchor={e.note === 'depositOnly' ? 'middle' : 'start'} className="fill-muted-foreground text-[10px]">
                    {t(`lifecycle.notes.${e.note}`)}
                  </text>
                ) : null}
              </g>
            )
          })}

          {(Object.keys(POS) as PaymentStatus[]).map((status) => {
            const p = POS[status]
            const visited = path.visitedSet.has(status)
            const isCurrent = status === current
            const tone = SVG_TONE[toneFor('payment', status)]
            return (
              <g key={status} data-visited={visited || undefined} data-current={isCurrent || undefined}>
                {isCurrent && active ? <rect x={p.x - 3} y={p.y - 3} width={W + 6} height={H + 6} rx={10} fill="none" className={cn('ff-pulse', tone.stroke)} /> : null}
                <rect
                  x={p.x}
                  y={p.y}
                  width={W}
                  height={H}
                  rx={8}
                  className={visited ? cn(tone.fill, tone.stroke) : 'fill-muted stroke-border'}
                  strokeWidth={isCurrent ? 3 : visited ? 1.75 : 1}
                />
                <text x={p.x + W / 2} y={p.y + H / 2 + 4} textAnchor="middle" className={cn('text-[11px]', visited ? cn(tone.text, 'font-semibold') : 'fill-muted-foreground')}>
                  {t(`status.payment.${status}`)}
                </text>
              </g>
            )
          })}
        </svg>
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-4 text-xs text-muted-foreground">
        <span className="flex items-center gap-1.5">
          <span className="h-0.5 w-6 rounded bg-primary" aria-hidden /> {t('lifecycle.legend.taken')}
        </span>
        <span className="flex items-center gap-1.5">
          <span className="h-0 w-6 border-t border-dashed border-muted-foreground/60" aria-hidden /> {t('lifecycle.legend.possible')}
        </span>
        <span className="flex items-center gap-1.5">
          <span className="size-3 rounded border-[3px] border-primary" aria-hidden /> {t('lifecycle.legend.current')}
        </span>
        {path.unexpected.length > 0 ? <span className="text-amber-700 dark:text-amber-400">{t('lifecycle.unexpected', { count: path.unexpected.length })}</span> : null}
      </div>
    </div>
  )
}
