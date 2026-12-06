/**
 * Payment details: fields, live polling until a terminal status, cancel / refund / reverse,
 * lifecycle diagram, saga swim-lanes, ledger postings and (staff) fraud assessment.
 * Ödeme detayı: alanlar, nihai duruma kadar canlı sorgulama, iptal / iade / ters kayıt,
 * yaşam döngüsü, saga kulvarları, defter kayıtları ve (personel) dolandırıcılık değerlendirmesi.
 *
 * Data: GET /payments/{id} (refetchInterval), /sagas/{payment_id}, /ledger/entries?payment_id=,
 * /fraud/assessments/{payment_id}, /accounts; POST cancel, reverse (Idempotency-Key), refund (Idempotency-Key).
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, Ban, GitBranch, Loader2, Radio, Undo2, RotateCcw } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { isApiError } from '@/api/errors'
import { accountsApi } from '@/api/services/accounts'
import { fraudApi } from '@/api/services/fraud'
import { ledgerApi } from '@/api/services/ledger'
import { paymentsApi } from '@/api/services/payments'
import type { Payment, RefundRequest } from '@/api/types'
import { IdText } from '@/components/common/copy-button'
import { DetailList } from '@/components/common/detail-list'
import { FormField } from '@/components/common/form-field'
import { MoneyText } from '@/components/common/money'
import { PageHeader } from '@/components/common/page-header'
import { ReasonDialog } from '@/components/common/reason-dialog'
import { CardsSkeleton, EmptyState, ErrorState, QueryState } from '@/components/common/states'
import { StatusBadge } from '@/components/common/status-badge'
import { ExplanationBlock, RuleHits } from '@/components/fraud/rule-hits'
import { EntryLines } from '@/components/ledger/entry-lines'
import { IdempotencyKeyBox } from '@/components/payments/idempotency-key-box'
import { LifecycleDiagram } from '@/components/payments/lifecycle-diagram'
import { SagaPanel } from '@/components/payments/saga-panel'
import { StatusHistoryTable } from '@/components/payments/status-history-table'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardAction, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { useIdempotentSubmit } from '@/hooks/use-idempotent-submit'
import { POLL_INTERVAL_MS, usePaymentQuery } from '@/hooks/use-payment-query'
import { displayRate } from '@/lib/fx'
import { formatDateTime, shortId } from '@/lib/format'
import { compareAmounts, normalizeAmount, subtractAmounts, toMinorUnits, validateAmount } from '@/lib/money'
import { can } from '@/lib/permissions'
import { CANCELLABLE_PAYMENT_STATUSES, isTerminalPaymentStatus } from '@/lib/status'
import { toastSuccess } from '@/lib/toast'
import { useAuth } from '@/providers/auth-context'

function AccountRef({ id, own, staff }: { id: string | null; own: Set<string>; staff: boolean }) {
  const { t } = useTranslation()
  if (!id) return <span className="text-muted-foreground">{t('payment.systemCash')}</span>
  if (staff || own.has(id))
    return (
      <Link to={`/accounts/${id}`} className="font-mono text-xs text-primary hover:underline" title={id}>
        {shortId(id, 13)}
      </Link>
    )
  return <IdText value={id} />
}

function RefundDialog({ payment, open, onOpenChange }: { payment: Payment; open: boolean; onOpenChange: (o: boolean) => void }) {
  const { t } = useTranslation()
  const qc = useQueryClient()
  const remaining = subtractAmounts(payment.amount, payment.refunded_amount || '0.00')
  const [amount, setAmount] = useState(remaining)
  const [reason, setReason] = useState('')
  const [touched, setTouched] = useState(false)
  const { mutation, info } = useIdempotentSubmit((body: RefundRequest, key: string) => paymentsApi.refund(payment.id, body, key), {
    onSuccess: (res) => {
      toastSuccess(t('payment.refundAccepted'), shortId(res.data.id))
      void qc.invalidateQueries({ queryKey: ['payments'] })
      onOpenChange(false)
    },
  })
  const amountError = validateAmount(amount)
  const exceeds = !amountError && compareAmounts(normalizeAmount(amount), remaining) > 0
  const reasonError = reason.trim().length < 3
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{t('payment.refundTitle')}</DialogTitle>
          <DialogDescription>{t('payment.refundBody')}</DialogDescription>
        </DialogHeader>
        <form
          className="space-y-4"
          noValidate
          onSubmit={(e) => {
            e.preventDefault()
            setTouched(true)
            if (amountError || exceeds || reasonError) return
            mutation.mutate({ amount: normalizeAmount(amount), reason: reason.trim() })
          }}
        >
          <FormField
            id="refund-amount"
            label={t('transfer.amountIn', { currency: payment.currency })}
            hint={
              <span>
                {t('payment.refundRemaining')}: <MoneyText amount={remaining} currency={payment.currency} />
              </span>
            }
            error={touched ? (amountError ? t(`validation.amount.${amountError}`) : exceeds ? t('errors.codes.REFUND_EXCEEDS_ORIGINAL') : undefined) : undefined}
            required
          >
            <Input id="refund-amount" inputMode="decimal" className="tabular" value={amount} onChange={(e) => setAmount(e.target.value)} aria-invalid={touched && (!!amountError || exceeds)} />
          </FormField>
          <FormField id="refund-reason" label={t('common.reason')} error={touched && reasonError ? t('validation.minLength', { count: 3 }) : undefined} required>
            <Textarea id="refund-reason" rows={2} value={reason} onChange={(e) => setReason(e.target.value)} maxLength={500} />
          </FormField>
          <IdempotencyKeyBox info={info} />
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              {t('common.cancel')}
            </Button>
            <Button type="submit" disabled={mutation.isPending}>
              {mutation.isPending ? <Loader2 className="animate-spin" /> : <Undo2 />}
              {info.pendingRetry ? t('idempotency.retrySubmit') : t('payment.refund')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

function ReverseDialog({ payment, open, onOpenChange }: { payment: Payment; open: boolean; onOpenChange: (o: boolean) => void }) {
  const { t } = useTranslation()
  const qc = useQueryClient()
  const { mutation, info } = useIdempotentSubmit((reason: string, key: string) => paymentsApi.reverse(payment.id, reason, key), {
    onSuccess: () => {
      toastSuccess(t('payment.reverseAccepted'))
      void qc.invalidateQueries({ queryKey: ['payments'] })
      void qc.invalidateQueries({ queryKey: ['sagas'] })
      onOpenChange(false)
    },
  })
  return (
    <ReasonDialog
      open={open}
      onOpenChange={onOpenChange}
      title={t('payment.reverseTitle')}
      description={t('payment.reverseBody')}
      confirmLabel={info.pendingRetry ? t('idempotency.retrySubmit') : t('payment.reverse')}
      destructive
      pending={mutation.isPending}
      onConfirm={(reason) => mutation.mutate(reason)}
    >
      <IdempotencyKeyBox info={info} />
    </ReasonDialog>
  )
}

function LedgerPostings({ paymentId, currencyHint }: { paymentId: string; currencyHint: string }) {
  const { t, i18n } = useTranslation()
  const query = useQuery({ queryKey: ['ledger', 'entries', { payment_id: paymentId }], queryFn: () => ledgerApi.entries({ payment_id: paymentId, page_size: 20 }) })
  return (
    <QueryState query={query} isEmpty={(d) => d.items.length === 0} empty={<EmptyState title={t('payment.noLedger')} description={t('payment.noLedgerHint')} />}>
      {(d) => (
        <div className="space-y-4">
          {d.items.map((e) => (
            <div key={e.id} className="space-y-2">
              <div className="flex flex-wrap items-center gap-2 text-sm">
                <span className="font-mono text-xs font-semibold">{e.reference}</span>
                <span className="rounded bg-muted px-1.5 py-0.5 text-xs">{t(`entryType.${e.entry_type}`, { defaultValue: e.entry_type })}</span>
                <span className="text-xs text-muted-foreground">{formatDateTime(e.posted_at, i18n.language, true)}</span>
                {e.reversed_by_entry_id ? <span className="text-xs text-amber-700 dark:text-amber-400">{t('ledger.reversed')}</span> : null}
              </div>
              <EntryLines entry={{ ...e, currency: e.currency || (currencyHint as typeof e.currency) }} />
            </div>
          ))}
        </div>
      )}
    </QueryState>
  )
}

function FraudAssessmentCard({ paymentId }: { paymentId: string }) {
  const { t } = useTranslation()
  const query = useQuery({ queryKey: ['fraud', 'assessment', paymentId], queryFn: () => fraudApi.assessment(paymentId), retry: false })
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">{t('payment.fraudAssessment')}</CardTitle>
      </CardHeader>
      <CardContent>
        {query.isPending ? (
          <CardsSkeleton count={1} />
        ) : query.isError ? (
          isApiError(query.error) && query.error.code === 'NOT_FOUND' ? (
            <p className="text-sm text-muted-foreground">{t('payment.noAssessment')}</p>
          ) : (
            <ErrorState error={query.error} onRetry={() => void query.refetch()} compact />
          )
        ) : (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center gap-3">
              <StatusBadge kind="risk" value={query.data.risk_level} />
              <StatusBadge kind="decision" value={query.data.decision} />
              <span className="text-sm">
                {t('fraud.riskScore')}: <strong className="tabular">{query.data.risk_score ?? query.data.score ?? '—'}</strong>
              </span>
              {query.data.anomaly_score !== null ? (
                <span className="text-sm">
                  {t('fraud.anomalyScore')}: <strong className="tabular">{query.data.anomaly_score}</strong>
                </span>
              ) : null}
            </div>
            <ExplanationBlock explanation={query.data.explanation} />
            <RuleHits hits={query.data.rule_hits ?? []} />
          </div>
        )}
      </CardContent>
    </Card>
  )
}

export default function PaymentDetailPage() {
  const { paymentId = '' } = useParams()
  const { t, i18n } = useTranslation()
  const { user } = useAuth()
  const qc = useQueryClient()
  const [dialog, setDialog] = useState<'cancel' | 'refund' | 'reverse' | null>(null)
  const query = usePaymentQuery(paymentId)
  const role = user?.role
  const staff = can(role, 'viewAnyAccount')
  const accounts = useQuery({ queryKey: ['accounts', 'list', { page_size: 100 }], queryFn: () => accountsApi.list({ page_size: 100 }), enabled: role === 'CUSTOMER' })
  const own = new Set((accounts.data?.items ?? []).map((a) => a.id))

  const cancel = useMutation({
    mutationFn: (reason: string) => paymentsApi.cancel(paymentId, reason),
    onSuccess: (res) => {
      toastSuccess(res.status === 202 ? t('payment.cancelRequested') : t('payment.cancelled'))
      setDialog(null)
      void qc.invalidateQueries({ queryKey: ['payments'] })
    },
  })

  if (query.isPending) return <CardsSkeleton count={4} />
  if (query.isError) return <ErrorState error={query.error} onRetry={() => void query.refetch()} />
  const p = query.data
  const live = !isTerminalPaymentStatus(p.status)
  const remainingMinor = toMinorUnits(p.amount) - toMinorUnits(p.refunded_amount || '0')
  const canCancel = (user?.id === p.initiator_id || can(role, 'cancelAnyPayment')) && CANCELLABLE_PAYMENT_STATUSES.has(p.status) && !p.cancellation_requested
  const canReverse = can(role, 'reversePayment') && p.status === 'COMPLETED'
  const canRefund =
    can(role, 'refundPayment') &&
    p.status === 'COMPLETED' &&
    (p.payment_type === 'TRANSFER' || p.payment_type === 'WALLET_TRANSFER') &&
    !!p.destination_account_id &&
    own.has(p.destination_account_id) &&
    remainingMinor > 0n &&
    !p.destination_currency // FX transfers are reversed by an operator, not refunded / döviz: yalnızca ters kayıt

  return (
    <div className="space-y-6">
      <Button asChild variant="ghost" size="sm" className="-ml-2">
        <Link to="/transactions">
          <ArrowLeft /> {t('payment.backToHistory')}
        </Link>
      </Button>
      <PageHeader
        title={
          <span className="flex flex-wrap items-center gap-3">
            <MoneyText amount={p.amount} currency={p.currency} />
            <StatusBadge kind="payment" value={p.status} className="text-sm" />
            {p.cancellation_requested ? <span className="rounded-full border border-amber-300 px-2 py-0.5 text-xs text-amber-700 dark:text-amber-400">{t('payment.cancellationRequested')}</span> : null}
          </span>
        }
        description={
          <span className="flex flex-wrap items-center gap-2">
            {t(`paymentType.${p.payment_type}`)} · {p.description || t('payment.noDescription')}
            {live ? (
              <span className="inline-flex items-center gap-1 text-xs text-flow" aria-live="polite">
                <Radio className="size-3.5 animate-pulse" aria-hidden /> {t('payment.live', { seconds: POLL_INTERVAL_MS / 1000 })}
              </span>
            ) : null}
          </span>
        }
        actions={
          <>
            <Button asChild variant="outline" size="sm">
              <Link to={`/payments/${p.id}/lifecycle`}>
                <GitBranch /> {t('payment.openLifecycle')}
              </Link>
            </Button>
            {canCancel ? (
              <Button variant="outline" size="sm" onClick={() => setDialog('cancel')}>
                <Ban /> {t('payment.cancel')}
              </Button>
            ) : null}
            {canRefund ? (
              <Button variant="outline" size="sm" onClick={() => setDialog('refund')}>
                <Undo2 /> {t('payment.refund')}
              </Button>
            ) : null}
            {canReverse ? (
              <Button variant="destructive" size="sm" onClick={() => setDialog('reverse')}>
                <RotateCcw /> {t('payment.reverse')}
              </Button>
            ) : null}
          </>
        }
      />

      {p.failure_code || p.failure_reason ? (
        <Alert variant="destructive">
          <AlertTitle>{p.failure_code ? t(`errors.codes.${p.failure_code}`, { defaultValue: p.failure_code }) : t('payment.failed')}</AlertTitle>
          <AlertDescription>{p.failure_reason}</AlertDescription>
        </Alert>
      ) : null}

      <div className="grid gap-6 xl:grid-cols-3">
        <Card className="xl:col-span-2">
          <CardHeader>
            <CardTitle className="text-base">{t('payment.details')}</CardTitle>
          </CardHeader>
          <CardContent>
            <DetailList
              items={[
                { label: t('payment.id'), value: <IdText value={p.id} short={false} /> },
                { label: t('payment.type'), value: t(`paymentType.${p.payment_type}`) },
                { label: t('payment.source'), value: <AccountRef id={p.source_account_id} own={own} staff={staff} /> },
                { label: t('payment.destination'), value: <AccountRef id={p.destination_account_id} own={own} staff={staff} /> },
                { label: t('payment.amount'), value: <MoneyText amount={p.amount} currency={p.currency} /> },
                {
                  label: t('fx.recipientGets'),
                  value: p.destination_amount && p.destination_currency ? <MoneyText amount={p.destination_amount} currency={p.destination_currency} /> : '—',
                  hidden: !p.destination_currency,
                },
                {
                  label: t('fx.rate'),
                  value: p.fx_rate ? (
                    <span className="tabular" title={p.fx_mid_rate ? `${t('fx.midRate')}: ${displayRate(p.fx_mid_rate)}` : undefined}>
                      {t('fx.rateLine', { from: p.currency, rate: displayRate(p.fx_rate), to: p.destination_currency })}
                    </span>
                  ) : '—',
                  hidden: !p.fx_rate,
                },
                { label: t('payment.refundedAmount'), value: <MoneyText amount={p.refunded_amount} currency={p.currency} />, hidden: !p.refunded_amount || toMinorUnits(p.refunded_amount) === 0n },
                { label: t('payment.scheduledFor'), value: formatDateTime(p.scheduled_for, i18n.language), hidden: !p.scheduled_for },
                { label: t('payment.ledgerReference'), value: p.ledger_reference ? <span className="font-mono text-xs">{p.ledger_reference}</span> : '—' },
                {
                  label: t('payment.originalPayment'),
                  value: p.original_payment_id ? (
                    <Link to={`/payments/${p.original_payment_id}`} className="font-mono text-xs text-primary hover:underline">
                      {shortId(p.original_payment_id, 13)}
                    </Link>
                  ) : null,
                  hidden: !p.original_payment_id,
                },
                { label: t('payment.initiator'), value: <IdText value={p.initiator_id} />, hidden: !staff },
                { label: t('payment.createdAt'), value: formatDateTime(p.created_at, i18n.language, true) },
                { label: t('common.updatedAt'), value: formatDateTime(p.updated_at, i18n.language, true) },
                { label: t('payment.completedAt'), value: formatDateTime(p.completed_at, i18n.language, true), hidden: !p.completed_at },
              ]}
            />
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle className="text-base">{t('payment.historyTitle')}</CardTitle>
            <CardDescription>{t('payment.historyHint')}</CardDescription>
          </CardHeader>
          <CardContent>
            <ol className="relative space-y-3 border-l pl-4">
              {[...(p.status_history ?? [])]
                .sort((a, b) => a.created_at.localeCompare(b.created_at))
                .map((h, i) => (
                  <li key={`${h.created_at}-${i}`} className="text-sm">
                    <span className="absolute -left-[5px] mt-1.5 size-2.5 rounded-full border-2 border-background bg-primary" aria-hidden />
                    <StatusBadge kind="payment" value={h.to_status} />
                    <span className="ml-2 text-xs text-muted-foreground tabular">{formatDateTime(h.created_at, i18n.language, true)}</span>
                    {h.reason ? <p className="mt-0.5 text-xs text-muted-foreground">{h.reason}</p> : null}
                  </li>
                ))}
            </ol>
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">{t('lifecycle.title')}</CardTitle>
          <CardDescription>{t('lifecycle.subtitle')}</CardDescription>
          <CardAction>
            <Button asChild variant="ghost" size="sm">
              <Link to={`/payments/${p.id}/lifecycle`}>{t('payment.openLifecycle')}</Link>
            </Button>
          </CardAction>
        </CardHeader>
        <CardContent>
          <LifecycleDiagram history={p.status_history} current={p.status} />
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">{t('saga.title')}</CardTitle>
          <CardDescription>{t('saga.subtitle')}</CardDescription>
        </CardHeader>
        <CardContent>
          <SagaPanel paymentId={p.id} history={p.status_history} polling={live} />
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">{t('payment.statusHistory')}</CardTitle>
        </CardHeader>
        <CardContent>
          <StatusHistoryTable history={p.status_history ?? []} />
        </CardContent>
      </Card>

      <div className="grid gap-6 xl:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle className="text-base">{t('payment.ledgerPostings')}</CardTitle>
            <CardDescription>{t('payment.ledgerPostingsHint')}</CardDescription>
          </CardHeader>
          <CardContent>
            <LedgerPostings paymentId={p.id} currencyHint={p.currency} />
          </CardContent>
        </Card>
        {can(role, 'viewFraudAssessment') ? <FraudAssessmentCard paymentId={p.id} /> : null}
      </div>

      <ReasonDialog
        open={dialog === 'cancel'}
        onOpenChange={(o) => !o && setDialog(null)}
        title={t('payment.cancelTitle')}
        description={t('payment.cancelBody')}
        confirmLabel={t('payment.cancel')}
        destructive
        pending={cancel.isPending}
        onConfirm={(reason) => cancel.mutate(reason)}
      />
      {dialog === 'refund' ? <RefundDialog payment={p} open onOpenChange={(o) => !o && setDialog(null)} /> : null}
      {dialog === 'reverse' ? <ReverseDialog payment={p} open onOpenChange={(o) => !o && setDialog(null)} /> : null}
    </div>
  )
}
