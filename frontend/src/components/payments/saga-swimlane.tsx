/**
 * Swim-lane timeline of saga steps grouped by participating service.
 * Saga adımlarının katılımcı servise göre gruplanmış kulvar zaman çizelgesi.
 *
 * Lanes: payment, orchestrator, account, fraud, ledger, notification (ARCHITECTURE.md §6).
 * Bars = saga steps (started_at → finished_at); diamonds = payment status transitions and
 * saga lifecycle markers.
 */
import { useTranslation } from 'react-i18next'
import type { Saga, StatusHistoryEntry } from '@/api/types'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { durationBetween, formatDuration, formatTime } from '@/lib/format'
import { laneFor, SWIM_LANES, type SwimLane } from '@/lib/lifecycle'
import { TONE_DOT, toneFor, type StatusKind } from '@/lib/status'
import { cn } from '@/lib/utils'

interface TimelineItem {
  id: string
  lane: SwimLane
  start: number
  end: number
  label: string
  sub: string
  kind: StatusKind
  status: string
  point: boolean
}

function ts(iso: string | null | undefined): number | null {
  if (!iso) return null
  const v = new Date(iso).getTime()
  return Number.isNaN(v) ? null : v
}

function buildTimeline(sagas: Saga[], history: StatusHistoryEntry[] | undefined, now: number, labels: { step: (s: string) => string; status: (s: string) => string; sagaStarted: string; sagaEnded: string; notification: string }): TimelineItem[] {
  const items: TimelineItem[] = []
  for (const h of history ?? []) {
    const t = ts(h.created_at)
    if (t === null) continue
    items.push({ id: `h-${h.to_status}-${h.created_at}`, lane: 'payment', start: t, end: t, label: labels.status(h.to_status), sub: h.reason ?? h.reason_code ?? '', kind: 'payment', status: h.to_status, point: true })
  }
  for (const saga of sagas) {
    const created = ts(saga.created_at)
    if (created !== null) {
      items.push({ id: `s-${saga.id}-start`, lane: 'orchestrator', start: created, end: created, label: `${labels.sagaStarted} · ${saga.saga_type}`, sub: saga.id, kind: 'saga', status: 'RUNNING', point: true })
    }
    const done = ts(saga.completed_at)
    if (done !== null) {
      items.push({ id: `s-${saga.id}-end`, lane: 'orchestrator', start: done, end: done, label: `${labels.sagaEnded} · ${saga.saga_type}`, sub: saga.status, kind: 'saga', status: saga.status, point: true })
    }
    ;(saga.steps ?? []).forEach((step, i) => {
      const start = ts(step.started_at) ?? ts(step.finished_at)
      if (start === null) return
      const end = ts(step.finished_at) ?? (step.status === 'STARTED' ? now : start)
      items.push({ id: `st-${saga.id}-${i}`, lane: laneFor(step.service, step.step), start, end: Math.max(end, start), label: labels.step(step.step), sub: step.service, kind: 'step', status: step.status, point: false })
      // COMPLETE emits notification.requested (ARCHITECTURE.md §6.1, step 6).
      if (step.step === 'COMPLETE' && step.status === 'SUCCEEDED') {
        const at = ts(step.finished_at) ?? start
        items.push({ id: `n-${saga.id}-${i}`, lane: 'notification', start: at, end: at, label: labels.notification, sub: 'notification.requested', kind: 'step', status: 'SUCCEEDED', point: true })
      }
    })
  }
  return items.sort((a, b) => a.start - b.start)
}

/** Assigns overlapping bars of one lane to separate rows. */
function stack(items: TimelineItem[], minSpan: number): Array<TimelineItem & { row: number }> {
  const rowsEnd: number[] = []
  return items.map((it) => {
    const end = Math.max(it.end, it.start + minSpan)
    let row = rowsEnd.findIndex((e) => e <= it.start)
    if (row === -1) {
      row = rowsEnd.length
      rowsEnd.push(end)
    } else rowsEnd[row] = end
    return { ...it, row }
  })
}

export function SagaSwimlane({ sagas, history }: { sagas: Saga[]; history?: StatusHistoryEntry[] }) {
  const { t, i18n } = useTranslation()
  // eslint-disable-next-line react-hooks/purity -- "now" only extends still-running bars
  const now = Date.now()
  const items = buildTimeline(sagas, history, now, {
    step: (s) => t(`saga.steps.${s}`, { defaultValue: s }),
    status: (s) => t(`status.payment.${s}`, { defaultValue: s }),
    sagaStarted: t('saga.started'),
    sagaEnded: t('saga.ended'),
    notification: t('saga.notificationRequested'),
  })
  if (items.length === 0) return <p className="text-sm text-muted-foreground">{t('saga.noTimeline')}</p>

  const t0 = Math.min(...items.map((i) => i.start))
  const t1 = Math.max(...items.map((i) => i.end))
  const span = Math.max(t1 - t0, 1)
  const minSpan = span * 0.012
  const pct = (v: number) => ((v - t0) / span) * 100

  return (
    <div className="space-y-1" role="figure" aria-label={t('saga.swimlaneLabel')}>
      <div className="grid grid-cols-[110px_1fr] gap-2 text-[11px] text-muted-foreground">
        <span />
        <div className="relative h-4">
          {[0, 25, 50, 75, 100].map((p) => (
            <span key={p} className={cn('absolute whitespace-nowrap tabular', p === 0 ? '' : p === 100 ? '-translate-x-full' : '-translate-x-1/2')} style={{ left: `${p}%` }}>
              +{formatDuration((span * p) / 100, i18n.language)}
            </span>
          ))}
        </div>
      </div>
      {SWIM_LANES.map((lane) => {
        const laneItems = stack(
          items.filter((i) => i.lane === lane),
          minSpan,
        )
        const rows = Math.max(1, ...laneItems.map((i) => i.row + 1))
        return (
          <div key={lane} className="grid grid-cols-[110px_1fr] items-stretch gap-2">
            <div className="flex items-center rounded-md bg-muted/60 px-2 text-xs font-medium">{t(`saga.lanes.${lane}`)}</div>
            <div className="relative rounded-md border bg-card" style={{ height: rows * 26 + 10 }}>
              {[25, 50, 75].map((p) => (
                <span key={p} className="absolute inset-y-0 border-l border-dashed border-border" style={{ left: `${p}%` }} aria-hidden />
              ))}
              {laneItems.map((it) => {
                const tone = TONE_DOT[toneFor(it.kind, it.status)]
                const left = Math.min(pct(it.start), 99)
                const width = Math.max(pct(it.end) - pct(it.start), 1.2)
                const dur = durationBetween(new Date(it.start).toISOString(), new Date(it.end).toISOString())
                return (
                  <Tooltip key={it.id}>
                    <TooltipTrigger asChild>
                      <button
                        type="button"
                        className={cn(
                          'absolute flex h-5 items-center overflow-hidden rounded px-1.5 text-[10px] font-medium text-white focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none',
                          it.point ? 'w-3 rotate-45 rounded-[3px] px-0' : '',
                          tone,
                        )}
                        style={it.point ? { left: `calc(${left}% - 6px)`, top: 8 + it.row * 26, width: 12, height: 12 } : { left: `${left}%`, width: `${Math.min(width, 100 - left)}%`, top: 5 + it.row * 26 }}
                        aria-label={`${it.label} – ${t(`status.${it.kind}.${it.status}`, { defaultValue: it.status })}`}
                      >
                        {!it.point && width > 9 ? <span className="truncate">{it.label}</span> : null}
                      </button>
                    </TooltipTrigger>
                    <TooltipContent>
                      <p className="font-semibold">{it.label}</p>
                      <p>{t(`status.${it.kind}.${it.status}`, { defaultValue: it.status })}</p>
                      <p className="tabular">
                        {formatTime(new Date(it.start).toISOString(), i18n.language)}
                        {!it.point ? ` · ${formatDuration(dur, i18n.language)}` : ''}
                      </p>
                      {it.sub ? <p className="max-w-xs truncate opacity-80">{it.sub}</p> : null}
                    </TooltipContent>
                  </Tooltip>
                )
              })}
            </div>
          </div>
        )
      })}
    </div>
  )
}
