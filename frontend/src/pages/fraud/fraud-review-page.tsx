/**
 * Manual fraud review: alert detail, rule hits (EN/TR), explanation, AI explanation, approve/reject.
 * Manuel dolandırıcılık incelemesi: uyarı detayı, kural eşleşmeleri, açıklama, YZ açıklaması, onay/red.
 *
 * Data: GET /fraud/alerts/{id}; POST /fraud/alerts/{id}/explain, /fraud/alerts/{id}/review
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, Bot, CheckCircle2, Loader2, ShieldAlert, Sparkles, XCircle } from 'lucide-react'
import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { fraudApi } from '@/api/services/fraud'
import type { FraudAlert } from '@/api/types'
import { IdText } from '@/components/common/copy-button'
import { DetailList } from '@/components/common/detail-list'
import { MoneyText } from '@/components/common/money'
import { PageHeader } from '@/components/common/page-header'
import { CardsSkeleton, ErrorState } from '@/components/common/states'
import { StatusBadge } from '@/components/common/status-badge'
import { ExplanationBlock, RuleHits } from '@/components/fraud/rule-hits'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { formatDateTime } from '@/lib/format'
import { toastSuccess } from '@/lib/toast'
import { cn } from '@/lib/utils'
import { useCan } from '@/providers/auth-context'

function RiskGauge({ score, level }: { score: number; level: string }) {
  const { t } = useTranslation()
  const clamped = Math.max(0, Math.min(100, score))
  const color = level === 'CRITICAL' ? 'var(--status-critical)' : level === 'HIGH' ? 'var(--status-serious)' : level === 'MEDIUM' ? 'var(--status-warning)' : 'var(--status-good)'
  return (
    <div className="flex items-center gap-4">
      <svg viewBox="0 0 120 70" className="w-32" role="img" aria-label={t('fraud.gaugeLabel', { score })}>
        <path d="M 10 60 A 50 50 0 0 1 110 60" fill="none" stroke="var(--muted)" strokeWidth="12" strokeLinecap="round" />
        <path d="M 10 60 A 50 50 0 0 1 110 60" fill="none" stroke={color} strokeWidth="12" strokeLinecap="round" pathLength={100} strokeDasharray={`${clamped} 100`} />
        <text x="60" y="58" textAnchor="middle" className="fill-foreground text-[22px] font-semibold">
          {score}
        </text>
      </svg>
      <div>
        <StatusBadge kind="risk" value={level} />
        <p className="mt-1 text-xs text-muted-foreground">{t('fraud.scoreScale')}</p>
      </div>
    </div>
  )
}

function ReviewForm({ alert }: { alert: FraudAlert }) {
  const { t } = useTranslation()
  const qc = useQueryClient()
  const id = useId()
  const [notes, setNotes] = useState('')
  const [touched, setTouched] = useState(false)
  const review = useMutation({
    mutationFn: (decision: 'APPROVE' | 'REJECT') => fraudApi.review(alert.id, { decision, notes: notes.trim() }),
    onSuccess: (_a, decision) => {
      toastSuccess(decision === 'APPROVE' ? t('fraud.approved') : t('fraud.rejected'))
      void qc.invalidateQueries({ queryKey: ['fraud'] })
    },
  })
  const invalid = notes.trim().length < 3
  const submit = (decision: 'APPROVE' | 'REJECT') => {
    setTouched(true)
    if (!invalid) review.mutate(decision)
  }
  return (
    <div className="space-y-3">
      <div className="space-y-1.5">
        <Label htmlFor={id}>{t('fraud.reviewNotes')}</Label>
        <Textarea id={id} rows={4} value={notes} onChange={(e) => setNotes(e.target.value)} maxLength={1000} aria-invalid={touched && invalid} placeholder={t('fraud.reviewNotesPlaceholder')} />
        {touched && invalid ? <p className="text-xs text-destructive">{t('validation.minLength', { count: 3 })}</p> : null}
      </div>
      <div className="flex flex-wrap gap-2">
        <Button onClick={() => submit('APPROVE')} disabled={review.isPending} className="bg-emerald-600 text-white hover:bg-emerald-700">
          {review.isPending && review.variables === 'APPROVE' ? <Loader2 className="animate-spin" /> : <CheckCircle2 />} {t('fraud.approve')}
        </Button>
        <Button variant="destructive" onClick={() => submit('REJECT')} disabled={review.isPending}>
          {review.isPending && review.variables === 'REJECT' ? <Loader2 className="animate-spin" /> : <XCircle />} {t('fraud.reject')}
        </Button>
      </div>
      <p className="text-xs text-muted-foreground">{t('fraud.reviewHint')}</p>
    </div>
  )
}

export default function FraudReviewPage() {
  const { alertId = '' } = useParams()
  const { t, i18n } = useTranslation()
  const qc = useQueryClient()
  const canReview = useCan('reviewFraud')
  const query = useQuery({ queryKey: ['fraud', 'alert', alertId], queryFn: () => fraudApi.alert(alertId), enabled: !!alertId })
  const explain = useMutation({
    mutationFn: () => fraudApi.explain(alertId),
    onSuccess: (res) => {
      if (res && typeof res.llm_explanation === 'string') {
        qc.setQueryData<FraudAlert>(['fraud', 'alert', alertId], (prev) => (prev ? { ...prev, llm_explanation: res.llm_explanation ?? null } : prev))
      }
      void qc.invalidateQueries({ queryKey: ['fraud', 'alert', alertId] })
      toastSuccess(t('fraud.explanationReady'))
    },
  })

  if (query.isPending) return <CardsSkeleton count={3} />
  if (query.isError) return <ErrorState error={query.error} onRetry={() => void query.refetch()} />
  const a = query.data
  const open = a.status === 'OPEN'

  return (
    <div className="space-y-6">
      <Button asChild variant="ghost" size="sm" className="-ml-2">
        <Link to="/fraud">
          <ArrowLeft /> {t('fraud.backToAlerts')}
        </Link>
      </Button>
      <PageHeader
        icon={<ShieldAlert />}
        title={
          <span className="flex flex-wrap items-center gap-3">
            {t('fraud.reviewTitle')}
            <StatusBadge kind="alert" value={a.status} />
          </span>
        }
        description={t('fraud.reviewSubtitle')}
        actions={
          <Button asChild variant="outline" size="sm">
            <Link to={`/payments/${a.payment_id}`}>{t('fraud.openPayment')}</Link>
          </Button>
        }
      />
      <div className="grid gap-6 xl:grid-cols-3">
        <div className="space-y-6 xl:col-span-2">
          <Card>
            <CardHeader>
              <CardTitle className="text-base">{t('fraud.assessment')}</CardTitle>
            </CardHeader>
            <CardContent className="space-y-5">
              <div className="flex flex-wrap items-center justify-between gap-4">
                <RiskGauge score={a.risk_score} level={a.risk_level} />
                <div className="text-right">
                  <MoneyText amount={a.amount} currency={a.currency} className="text-2xl font-semibold" />
                  <div className="mt-1">
                    <StatusBadge kind="decision" value={a.decision} />
                  </div>
                </div>
              </div>
              <DetailList
                columns={3}
                items={[
                  { label: t('fraud.alertId'), value: <IdText value={a.id} /> },
                  { label: t('payment.payment'), value: <IdText value={a.payment_id} /> },
                  { label: t('accounts.customer'), value: <IdText value={a.customer_id} /> },
                  { label: t('fraud.anomalyScore'), value: a.anomaly_score ?? '—' },
                  { label: t('fraud.modelVersion'), value: a.model_version ?? '—' },
                  { label: t('common.createdAt'), value: formatDateTime(a.created_at, i18n.language) },
                ]}
              />
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle className="text-base">{t('fraud.ruleHits')}</CardTitle>
              <CardDescription>{t('fraud.ruleHitsHint')}</CardDescription>
            </CardHeader>
            <CardContent>
              <RuleHits hits={a.rule_hits} />
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle className="text-base">{t('fraud.explanation')}</CardTitle>
            </CardHeader>
            <CardContent>
              <ExplanationBlock explanation={a.explanation} />
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-base">
                <Bot className="size-4" /> {t('fraud.aiExplanation')}
              </CardTitle>
              <CardDescription>{t('fraud.aiExplanationHint')}</CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              {a.llm_explanation ? <p className="rounded-md bg-muted/50 p-3 text-sm whitespace-pre-line">{a.llm_explanation}</p> : <p className="text-sm text-muted-foreground">{t('fraud.noAiExplanation')}</p>}
              {canReview ? (
                <Button variant="outline" onClick={() => explain.mutate()} disabled={explain.isPending}>
                  {explain.isPending ? <Loader2 className="animate-spin" /> : <Sparkles />}
                  {a.llm_explanation ? t('fraud.regenerateExplanation') : t('fraud.generateExplanation')}
                </Button>
              ) : null}
            </CardContent>
          </Card>
        </div>
        <div className="space-y-6">
          <Card className={cn(open && canReview && 'border-amber-300 dark:border-amber-800')}>
            <CardHeader>
              <CardTitle className="text-base">{t('fraud.decisionTitle')}</CardTitle>
            </CardHeader>
            <CardContent>
              {open && canReview ? (
                <ReviewForm alert={a} />
              ) : open ? (
                <Alert>
                  <AlertTitle>{t('fraud.readOnlyTitle')}</AlertTitle>
                  <AlertDescription>{t('fraud.readOnlyBody')}</AlertDescription>
                </Alert>
              ) : (
                <DetailList
                  columns={1}
                  items={[
                    { label: t('common.status'), value: <StatusBadge kind="alert" value={a.status} /> },
                    { label: t('fraud.reviewer'), value: <IdText value={a.reviewer_id} />, hidden: !a.reviewer_id },
                    { label: t('fraud.reviewedAt'), value: formatDateTime(a.reviewed_at, i18n.language), hidden: !a.reviewed_at },
                    { label: t('fraud.reviewNotes'), value: a.review_notes || '—' },
                  ]}
                />
              )}
            </CardContent>
          </Card>
          <Card>
            <CardContent className="text-xs text-muted-foreground">{t('fraud.educationalNote')}</CardContent>
          </Card>
        </div>
      </div>
    </div>
  )
}
