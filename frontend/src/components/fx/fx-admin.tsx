/**
 * FX administration: rate book (payment service), position and revaluation (ledger service).
 * Döviz yönetimi: kur defteri (ödeme servisi), pozisyon ve değerleme (defter servisi).
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Loader2, Play, Save } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ledgerApi } from '@/api/services/ledger'
import { paymentsApi } from '@/api/services/payments'
import type { FxPositions, FxRates, FxRevaluationRun } from '@/api/types'
import { MoneyText } from '@/components/common/money'
import { EmptyState, QueryState, TableSkeleton } from '@/components/common/states'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { formatDateTime } from '@/lib/format'
import { displayRate } from '@/lib/fx'
import { toastSuccess } from '@/lib/toast'

const RATE_RE = /^\d{1,6}(\.\d{1,8})?$/

function RateRow({ currency, rate }: { currency: string; rate: string }) {
  const { t } = useTranslation()
  const qc = useQueryClient()
  const [value, setValue] = useState(displayRate(rate))
  const valid = RATE_RE.test(value) && Number(value) > 0
  const save = useMutation({
    mutationFn: () => paymentsApi.setFxRate(currency, value),
    onSuccess: () => {
      toastSuccess(t('fx.saved'), `${currency} ${value}`)
      void qc.invalidateQueries({ queryKey: ['fx'] })
    },
  })
  const base = currency === 'USD'
  return (
    <TableRow>
      <TableCell className="font-medium">{currency}</TableCell>
      <TableCell>
        {base ? (
          <span className="tabular">1</span>
        ) : (
          <Input aria-label={`${t('fx.perUsd')} ${currency}`} className="tabular h-8 w-36" inputMode="decimal" value={value} onChange={(e) => setValue(e.target.value)} aria-invalid={!valid} />
        )}
      </TableCell>
      <TableCell className="text-right">
        {base ? null : (
          <Button size="sm" variant="outline" disabled={!valid || save.isPending || value === displayRate(rate)} onClick={() => save.mutate()}>
            {save.isPending ? <Loader2 className="animate-spin" /> : <Save />} {t('fx.save')}
          </Button>
        )}
      </TableCell>
    </TableRow>
  )
}

export function FxRatesCard() {
  const { t } = useTranslation()
  const query = useQuery({ queryKey: ['fx', 'rates'], queryFn: paymentsApi.fxRates })
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">{t('fx.rates')}</CardTitle>
        <CardDescription>{t('fx.ratesHint')}</CardDescription>
      </CardHeader>
      <CardContent>
        <QueryState query={query} loading={<TableSkeleton rows={4} cols={3} />}>
          {(r: FxRates) => (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>{t('fx.currency')}</TableHead>
                  <TableHead>{t('fx.perUsd')}</TableHead>
                  <TableHead />
                </TableRow>
              </TableHeader>
              <TableBody>
                {Object.entries(r.rates).map(([code, rate]) => (
                  <RateRow key={`${code}-${rate}`} currency={code} rate={rate} />
                ))}
              </TableBody>
            </Table>
          )}
        </QueryState>
      </CardContent>
    </Card>
  )
}

export function FxPositionCard({ canRevalue }: { canRevalue: boolean }) {
  const { t } = useTranslation()
  const qc = useQueryClient()
  const positions = useQuery({ queryKey: ['fx', 'positions'], queryFn: ledgerApi.fxPositions })
  const runs = useQuery({ queryKey: ['fx', 'revaluations'], queryFn: ledgerApi.fxRevaluations })
  const revalue = useMutation({
    mutationFn: ledgerApi.runFxRevaluation,
    onSuccess: (run) => {
      toastSuccess(t('fx.revalued'), `${run.reference} · ${run.delta} USD`)
      void qc.invalidateQueries({ queryKey: ['fx'] })
      void qc.invalidateQueries({ queryKey: ['ledger'] })
    },
  })
  return (
    <Card>
      <CardHeader className="flex-row items-start justify-between gap-3">
        <div>
          <CardTitle className="text-base">{t('fx.positions')}</CardTitle>
          <CardDescription>{t('fx.positionsHint')}</CardDescription>
        </div>
        {canRevalue ? (
          <Button size="sm" onClick={() => revalue.mutate()} disabled={revalue.isPending}>
            {revalue.isPending ? <Loader2 className="animate-spin" /> : <Play />} {t('fx.revalue')}
          </Button>
        ) : null}
      </CardHeader>
      <CardContent className="space-y-6">
        <QueryState query={positions} loading={<TableSkeleton rows={4} cols={3} />}>
          {(p: FxPositions) => (
            <div className="space-y-3">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>{t('fx.currency')}</TableHead>
                    <TableHead className="text-right">{t('fx.balance')}</TableHead>
                    <TableHead className="text-right">{t('fx.usdValue')}</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {Object.entries(p.positions).map(([code, pos]) => (
                    <TableRow key={code}>
                      <TableCell className="font-medium">{code}</TableCell>
                      <TableCell className="text-right"><MoneyText amount={pos.balance} currency={code} signed /></TableCell>
                      <TableCell className="text-right"><MoneyText amount={pos.base_value} currency="USD" signed /></TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              <dl className="grid gap-2 text-sm sm:grid-cols-3">
                {[
                  [t('fx.net'), p.net_position_base],
                  [t('fx.booked'), p.booked_revaluation],
                  [t('fx.unbooked'), p.unbooked_delta],
                ].map(([label, value]) => (
                  <div key={label} className="rounded-lg border p-3">
                    <dt className="text-xs text-muted-foreground">{label}</dt>
                    <dd className="mt-1 font-semibold"><MoneyText amount={value} currency="USD" signed /></dd>
                  </div>
                ))}
              </dl>
            </div>
          )}
        </QueryState>
        <div>
          <p className="mb-2 text-sm font-medium">{t('fx.runs')}</p>
          <QueryState query={runs} loading={<TableSkeleton rows={3} cols={4} />}>
            {(r: { items: FxRevaluationRun[] }) =>
              r.items.length === 0 ? (
                <EmptyState title={t('fx.noRuns')} />
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>{t('fx.time')}</TableHead>
                      <TableHead>Ref</TableHead>
                      <TableHead className="text-right">{t('fx.delta')}</TableHead>
                      <TableHead>{t('fx.triggeredBy')}</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {r.items.slice(0, 10).map((run) => (
                      <TableRow key={run.id}>
                        <TableCell className="whitespace-nowrap text-xs">{formatDateTime(run.run_at)}</TableCell>
                        <TableCell className="font-mono text-xs">{run.reference}</TableCell>
                        <TableCell className="text-right"><MoneyText amount={run.delta} currency="USD" signed /></TableCell>
                        <TableCell className="text-xs text-muted-foreground">{run.triggered_by.split(':')[0]}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )
            }
          </QueryState>
        </div>
      </CardContent>
    </Card>
  )
}
