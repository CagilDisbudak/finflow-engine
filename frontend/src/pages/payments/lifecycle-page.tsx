/**
 * Payment lifecycle visualisation (dedicated route): state diagram, path taken, saga swim-lanes
 * grouped by service, expected saga steps and (staff) the Kafka events of the payment.
 * Ödeme yaşam döngüsü görselleştirmesi: durum diyagramı, izlenen yol, servis kulvarları,
 * beklenen saga adımları ve (personel) ödemeye ait Kafka olayları.
 *
 * Data: GET /payments, /payments/{id}, /sagas/{payment_id}, /events?key={payment_id}
 */
import { useQuery } from '@tanstack/react-query'
import { ArrowRight, CheckCircle2, Circle, GitBranch, Radio, Search } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'
import { paymentsApi } from '@/api/services/payments'
import { eventsApi } from '@/api/services/reporting'
import type { Payment, Saga } from '@/api/types'
import { MoneyText } from '@/components/common/money'
import { PageHeader } from '@/components/common/page-header'
import { CardsSkeleton, EmptyState, ErrorState, QueryState } from '@/components/common/states'
import { StatusBadge } from '@/components/common/status-badge'
import { LifecycleDiagram } from '@/components/payments/lifecycle-diagram'
import { SagaPanel } from '@/components/payments/saga-panel'
import { Button } from '@/components/ui/button'
import { Card, CardAction, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { POLL_INTERVAL_MS, usePaymentQuery } from '@/hooks/use-payment-query'
import { useSagasForPayment } from '@/hooks/use-sagas'
import { formatTime } from '@/lib/format'
import { laneFor, pathFromHistory, SWIM_LANES } from '@/lib/lifecycle'
import { isTerminalPaymentStatus } from '@/lib/status'
import { useCan } from '@/providers/auth-context'

/** Expected steps per saga type (ARCHITECTURE.md §6.1). */
const EXPECTED_STEPS: Record<string, string[]> = {
  TRANSFER: ['VALIDATE_ACCOUNTS', 'FRAUD_CHECK', 'RESERVE_FUNDS', 'POST_LEDGER', 'CAPTURE_FUNDS', 'COMPLETE'],
  WALLET_TRANSFER: ['VALIDATE_ACCOUNTS', 'FRAUD_CHECK', 'RESERVE_FUNDS', 'POST_LEDGER', 'CAPTURE_FUNDS', 'COMPLETE'],
  REFUND: ['VALIDATE_ACCOUNTS', 'FRAUD_CHECK', 'RESERVE_FUNDS', 'POST_LEDGER', 'CAPTURE_FUNDS', 'COMPLETE'],
  WITHDRAWAL: ['VALIDATE_ACCOUNTS', 'FRAUD_CHECK', 'RESERVE_FUNDS', 'POST_LEDGER', 'CAPTURE_FUNDS', 'COMPLETE'],
  DEPOSIT: ['VALIDATE_ACCOUNTS', 'FRAUD_CHECK', 'POST_LEDGER', 'CREDIT_FUNDS', 'COMPLETE'],
  REVERSAL: ['RESERVE_FUNDS', 'POST_REVERSAL', 'CAPTURE_FUNDS', 'COMPLETE'],
}

function Picker() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const [id, setId] = useState('')
  const recent = useQuery({ queryKey: ['payments', 'list', { page_size: 10 }], queryFn: () => paymentsApi.list({ page_size: 10 }) })
  const valid = /^[0-9a-f-]{8,}$/i.test(id.trim())
  return (
    <div className="space-y-6">
      <PageHeader icon={<GitBranch />} title={t('lifecycle.title')} description={t('lifecycle.pickerSubtitle')} />
      <Card>
        <CardHeader>
          <CardTitle className="text-base">{t('lifecycle.openById')}</CardTitle>
        </CardHeader>
        <CardContent>
          <form
            className="flex flex-wrap gap-2"
            onSubmit={(e) => {
              e.preventDefault()
              if (valid) void navigate(`/payments/${id.trim()}/lifecycle`)
            }}
          >
            <Input value={id} onChange={(e) => setId(e.target.value)} placeholder={t('lifecycle.paymentIdPlaceholder')} aria-label={t('payment.id')} className="max-w-md font-mono" />
            <Button type="submit" disabled={!valid}>
              <Search /> {t('common.open')}
            </Button>
          </form>
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle className="text-base">{t('lifecycle.recent')}</CardTitle>
          <CardDescription>{t('lifecycle.recentHint')}</CardDescription>
        </CardHeader>
        <CardContent>
          <QueryState query={recent} isEmpty={(d) => d.items.length === 0} empty={<EmptyState title={t('payments.empty')} />}>
            {(d) => (
              <ul className="divide-y">
                {d.items.map((p) => (
                  <li key={p.id}>
                    <Link to={`/payments/${p.id}/lifecycle`} className="flex items-center justify-between gap-3 rounded px-2 py-2.5 hover:bg-muted/50">
                      <span className="min-w-0">
                        <span className="block truncate text-sm font-medium">{p.description || t(`paymentType.${p.payment_type}`)}</span>
                        <span className="font-mono text-xs text-muted-foreground">{p.id}</span>
                      </span>
                      <span className="flex items-center gap-3">
                        <MoneyText amount={p.amount} currency={p.currency} className="text-sm" />
                        <StatusBadge kind="payment" value={p.status} />
                        <ArrowRight className="size-4 text-muted-foreground" aria-hidden />
                      </span>
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </QueryState>
        </CardContent>
      </Card>
    </div>
  )
}

function PathTaken({ payment }: { payment: Payment }) {
  const { t } = useTranslation()
  const path = pathFromHistory(payment.status_history, payment.status)
  return (
    <ol className="flex flex-wrap items-center gap-2" aria-label={t('lifecycle.pathTaken')}>
      {path.visited.map((s, i) => (
        <li key={`${s}-${i}`} className="flex items-center gap-2">
          <StatusBadge kind="payment" value={s} />
          {i < path.visited.length - 1 ? <ArrowRight className="size-3.5 text-muted-foreground" aria-hidden /> : null}
        </li>
      ))}
    </ol>
  )
}

function ExpectedSteps({ sagas }: { sagas: Saga[] }) {
  const { t } = useTranslation()
  if (sagas.length === 0) return <p className="text-sm text-muted-foreground">{t('saga.none')}</p>
  return (
    <div className="space-y-4">
      {sagas.map((saga) => {
        const expected = EXPECTED_STEPS[saga.saga_type] ?? []
        const done = new Map((saga.steps ?? []).map((s) => [s.step, s.status]))
        return (
          <div key={saga.id}>
            <p className="mb-2 text-sm font-medium">{t(`saga.types.${saga.saga_type}`, { defaultValue: saga.saga_type })}</p>
            <ol className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
              {expected.map((step, i) => {
                const status = done.get(step)
                return (
                  <li key={step} className="flex items-center gap-2 rounded-lg border px-3 py-2 text-sm">
                    {status === 'SUCCEEDED' ? <CheckCircle2 className="size-4 text-emerald-600" aria-hidden /> : <Circle className="size-4 text-muted-foreground" aria-hidden />}
                    <span className="text-muted-foreground tabular">{i + 1}.</span>
                    <span className="flex-1">{t(`saga.steps.${step}`, { defaultValue: step })}</span>
                    <span className="text-xs text-muted-foreground">{t(`saga.lanes.${laneFor(null, step)}`)}</span>
                    {status ? <StatusBadge kind="step" value={status} dot={false} /> : null}
                  </li>
                )
              })}
            </ol>
          </div>
        )
      })}
    </div>
  )
}

function PaymentEvents({ paymentId }: { paymentId: string }) {
  const { t, i18n } = useTranslation()
  const query = useQuery({
    queryKey: ['events', 'list', { key: paymentId }],
    queryFn: () => eventsApi.list({ key: paymentId, ordering: 'occurred_at', page_size: 100 }),
  })
  return (
    <QueryState query={query} isEmpty={(d) => d.items.length === 0} empty={<EmptyState title={t('events.empty')} />}>
      {(d) => {
        const items = [...d.items].sort((a, b) => a.occurred_at.localeCompare(b.occurred_at))
        const correlation = items.find((e) => e.correlation_id)?.correlation_id
        return (
          <div className="space-y-3">
            {correlation ? (
              <Button asChild variant="outline" size="sm">
                <Link to={`/events?correlation_id=${encodeURIComponent(correlation)}`}>{t('lifecycle.openFlow')}</Link>
              </Button>
            ) : null}
            <ol className="relative space-y-2 border-l pl-4">
              {items.map((e) => (
                <li key={e.event_id} className="text-sm">
                  <span className={`absolute -left-[5px] mt-1.5 size-2.5 rounded-full border-2 border-background ${e.topic.startsWith('dlq.') ? 'bg-rose-500' : e.topic.startsWith('retry.') ? 'bg-amber-500' : 'bg-primary'}`} aria-hidden />
                  <span className="font-mono text-xs text-muted-foreground tabular">{formatTime(e.occurred_at, i18n.language)}</span>{' '}
                  <span className="font-medium">{e.event_type}</span> <span className="text-xs text-muted-foreground">· {e.producer} → {e.topic}</span>
                </li>
              ))}
            </ol>
          </div>
        )
      }}
    </QueryState>
  )
}

function LifecycleView({ paymentId }: { paymentId: string }) {
  const { t } = useTranslation()
  const canEvents = useCan('viewEvents')
  const query = usePaymentQuery(paymentId)
  const live = !!query.data && !isTerminalPaymentStatus(query.data.status)
  const sagas = useSagasForPayment(paymentId, live)
  if (query.isPending) return <CardsSkeleton count={3} />
  if (query.isError) return <ErrorState error={query.error} onRetry={() => void query.refetch()} />
  const p = query.data
  return (
    <div className="space-y-6">
      <PageHeader
        icon={<GitBranch />}
        title={t('lifecycle.titleFor', { type: t(`paymentType.${p.payment_type}`) })}
        description={
          <span className="flex flex-wrap items-center gap-2">
            <MoneyText amount={p.amount} currency={p.currency} /> · <span className="font-mono text-xs">{p.id}</span>
            {live ? (
              <span className="inline-flex items-center gap-1 text-xs text-cyan-600 dark:text-cyan-400">
                <Radio className="size-3.5 animate-pulse" aria-hidden /> {t('payment.live', { seconds: POLL_INTERVAL_MS / 1000 })}
              </span>
            ) : null}
          </span>
        }
        actions={
          <Button asChild variant="outline" size="sm">
            <Link to={`/payments/${p.id}`}>{t('lifecycle.backToPayment')}</Link>
          </Button>
        }
      />
      <Card>
        <CardHeader>
          <CardTitle className="text-base">{t('lifecycle.stateDiagram')}</CardTitle>
          <CardDescription>{t('lifecycle.subtitle')}</CardDescription>
          <CardAction>
            <StatusBadge kind="payment" value={p.status} />
          </CardAction>
        </CardHeader>
        <CardContent className="space-y-4">
          <LifecycleDiagram history={p.status_history} current={p.status} />
          <div>
            <p className="mb-2 text-xs font-medium text-muted-foreground">{t('lifecycle.pathTaken')}</p>
            <PathTaken payment={p} />
          </div>
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle className="text-base">{t('saga.title')}</CardTitle>
          <CardDescription>{t('saga.swimlaneHint')}</CardDescription>
        </CardHeader>
        <CardContent>
          <SagaPanel paymentId={p.id} history={p.status_history} polling={live} />
        </CardContent>
      </Card>
      <div className="grid gap-6 xl:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle className="text-base">{t('lifecycle.expectedSteps')}</CardTitle>
            <CardDescription>{t('lifecycle.expectedStepsHint')}</CardDescription>
          </CardHeader>
          <CardContent>{sagas.data ? <ExpectedSteps sagas={sagas.data.items ?? []} /> : sagas.isError ? <ErrorState error={sagas.error} compact /> : <CardsSkeleton count={1} />}</CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle className="text-base">{t('lifecycle.services')}</CardTitle>
          </CardHeader>
          <CardContent>
            <dl className="space-y-2 text-sm">
              {SWIM_LANES.map((lane) => (
                <div key={lane} className="grid grid-cols-[120px_1fr] gap-2">
                  <dt className="font-medium">{t(`saga.lanes.${lane}`)}</dt>
                  <dd className="text-muted-foreground">{t(`lifecycle.serviceRoles.${lane}`)}</dd>
                </div>
              ))}
            </dl>
          </CardContent>
        </Card>
      </div>
      {canEvents ? (
        <Card>
          <CardHeader>
            <CardTitle className="text-base">{t('lifecycle.kafkaEvents')}</CardTitle>
            <CardDescription>{t('lifecycle.kafkaEventsHint')}</CardDescription>
          </CardHeader>
          <CardContent>
            <PaymentEvents paymentId={p.id} />
          </CardContent>
        </Card>
      ) : null}
      {p.original_payment_id ? (
        <Card>
          <CardHeader>
            <CardTitle className="text-base">{t('payment.originalPayment')}</CardTitle>
          </CardHeader>
          <CardContent>
            <Button asChild variant="link" className="px-0">
              <Link to={`/payments/${p.original_payment_id}/lifecycle`}>{p.original_payment_id}</Link>
            </Button>
          </CardContent>
        </Card>
      ) : null}
    </div>
  )
}

export default function LifecyclePage() {
  const { paymentId } = useParams()
  return paymentId ? <LifecycleView key={paymentId} paymentId={paymentId} /> : <Picker />
}

