/**
 * Saga section: swim-lane timeline + step table + admin retry for STUCK sagas.
 * Saga bölümü: kulvar zaman çizelgesi, adım tablosu ve STUCK sagalar için yeniden deneme.
 */
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ChevronDown, Loader2, RotateCw } from 'lucide-react'
import { Fragment, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { sagasApi } from '@/api/services/sagas'
import type { Saga, StatusHistoryEntry } from '@/api/types'
import { JsonViewer } from '@/components/common/json-viewer'
import { ErrorState, TableSkeleton } from '@/components/common/states'
import { StatusBadge } from '@/components/common/status-badge'
import { Button } from '@/components/ui/button'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { useSagasForPayment } from '@/hooks/use-sagas'
import { durationBetween, formatDuration, formatTime } from '@/lib/format'
import { laneFor } from '@/lib/lifecycle'
import { toastSuccess } from '@/lib/toast'
import { useCan } from '@/providers/auth-context'
import { SagaSwimlane } from './saga-swimlane'

function StepTable({ saga }: { saga: Saga }) {
  const { t, i18n } = useTranslation()
  const [open, setOpen] = useState<number | null>(null)
  const steps = saga.steps ?? []
  if (steps.length === 0) return <p className="text-sm text-muted-foreground">{t('saga.noSteps')}</p>
  return (
    <div className="overflow-x-auto rounded-lg border [&_th]:rounded-none">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>#</TableHead>
            <TableHead>{t('saga.step')}</TableHead>
            <TableHead>{t('saga.service')}</TableHead>
            <TableHead>{t('common.status')}</TableHead>
            <TableHead>{t('saga.startedAt')}</TableHead>
            <TableHead>{t('saga.duration')}</TableHead>
            <TableHead className="w-10">
              <span className="sr-only">{t('common.details')}</span>
            </TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {steps.map((s, i) => (
            <Fragment key={`${s.step}-${i}`}>
              <TableRow>
                <TableCell className="text-muted-foreground tabular">{i + 1}</TableCell>
                <TableCell className="font-medium">{t(`saga.steps.${s.step}`, { defaultValue: s.step })}</TableCell>
                <TableCell>
                  <span className="text-xs">{t(`saga.lanes.${laneFor(s.service, s.step)}`)}</span>
                  <span className="block font-mono text-[11px] text-muted-foreground">{s.service}</span>
                </TableCell>
                <TableCell>
                  <StatusBadge kind="step" value={s.status} />
                </TableCell>
                <TableCell className="text-xs tabular">{formatTime(s.started_at, i18n.language)}</TableCell>
                <TableCell className="text-xs tabular">{formatDuration(durationBetween(s.started_at, s.finished_at), i18n.language)}</TableCell>
                <TableCell>
                  <Button variant="ghost" size="icon-xs" aria-expanded={open === i} aria-label={t('common.details')} onClick={() => setOpen(open === i ? null : i)}>
                    <ChevronDown className={open === i ? 'rotate-180' : undefined} />
                  </Button>
                </TableCell>
              </TableRow>
              {open === i ? (
                <TableRow>
                  <TableCell colSpan={7} className="bg-muted/30">
                    <JsonViewer value={{ command_id: s.command_id, reply_event_id: s.reply_event_id, details: s.details }} />
                  </TableCell>
                </TableRow>
              ) : null}
            </Fragment>
          ))}
        </TableBody>
      </Table>
    </div>
  )
}

function SagaHeader({ saga }: { saga: Saga }) {
  const { t } = useTranslation()
  const qc = useQueryClient()
  const canRetry = useCan('retrySaga')
  const retry = useMutation({
    mutationFn: () => sagasApi.retry(saga.id),
    onSuccess: () => {
      toastSuccess(t('saga.retried'))
      void qc.invalidateQueries({ queryKey: ['sagas'] })
    },
  })
  return (
    <div className="flex flex-wrap items-center gap-3">
      <span className="text-sm font-semibold">{t(`saga.types.${saga.saga_type}`, { defaultValue: saga.saga_type })}</span>
      <StatusBadge kind="saga" value={saga.status} />
      {saga.current_step ? (
        <span className="text-xs text-muted-foreground">
          {t('saga.currentStep')}: {t(`saga.steps.${saga.current_step}`, { defaultValue: saga.current_step })}
        </span>
      ) : null}
      <span className="text-xs text-muted-foreground">
        {t('saga.attempts')}: {saga.attempts}
      </span>
      {saga.failure_reason ? (
        <span className="text-xs text-rose-600 dark:text-rose-400">
          {saga.failure_code}: {saga.failure_reason}
        </span>
      ) : null}
      {canRetry && saga.status === 'STUCK' ? (
        <Button size="sm" variant="outline" className="ml-auto" onClick={() => retry.mutate()} disabled={retry.isPending}>
          {retry.isPending ? <Loader2 className="animate-spin" /> : <RotateCw />} {t('saga.retry')}
        </Button>
      ) : null}
    </div>
  )
}

export function SagaPanel({ paymentId, history, polling }: { paymentId: string; history?: StatusHistoryEntry[]; polling: boolean }) {
  const { t } = useTranslation()
  const query = useSagasForPayment(paymentId, polling)
  if (query.isPending) return <TableSkeleton rows={4} cols={3} />
  if (query.isError) return <ErrorState error={query.error} onRetry={() => void query.refetch()} compact />
  const sagas = query.data.items ?? []
  return (
    <div className="space-y-6">
      <SagaSwimlane sagas={sagas} history={history} />
      {sagas.length === 0 ? <p className="text-sm text-muted-foreground">{t('saga.none')}</p> : null}
      {sagas.map((saga) => (
        <div key={saga.id} className="space-y-3">
          <SagaHeader saga={saga} />
          <StepTable saga={saga} />
        </div>
      ))}
    </div>
  )
}
