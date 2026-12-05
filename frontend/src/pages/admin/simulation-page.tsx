/**
 * Failure simulation (ADMIN): scenarios with bilingual descriptions, run + live step log,
 * verification results, active faults with manual set/clear.
 * Hata simülasyonu (ADMIN): iki dilli senaryolar, çalıştırma + canlı adım günlüğü,
 * doğrulama sonuçları, aktif hatalar ve elle ekleme/temizleme.
 *
 * Data: GET /admin/simulations, /admin/simulations/runs, /admin/simulations/runs/{id} (polling),
 * POST /admin/simulations/{scenario_id}/run, POST/DELETE /admin/simulations/faults, GET /system/info
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, Eraser, FlaskConical, Loader2, Play, Plus, ShieldAlert, Trash2, XCircle } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { simulationsApi, systemApi } from '@/api/services/system'
import type { SimulationRun, SimulationScenario, SimulationsOverview } from '@/api/types'
import { JsonViewer } from '@/components/common/json-viewer'
import { FormField } from '@/components/common/form-field'
import { PageHeader } from '@/components/common/page-header'
import { CardsSkeleton, EmptyState, ErrorState, QueryState } from '@/components/common/states'
import { StatusBadge } from '@/components/common/status-badge'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardAction, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { durationBetween, formatDateTime, formatDuration, formatTime } from '@/lib/format'
import { toastSuccess } from '@/lib/toast'
import { faultCatalog } from '@/lib/faults'
import { cn } from '@/lib/utils'

function scenarioText(s: SimulationScenario, lang: string) {
  const tr = lang.startsWith('tr')
  return { name: (tr && s.name_tr) || s.name, description: (tr && s.description_tr) || s.description }
}

function VerificationResults({ verification }: { verification: Record<string, unknown> }) {
  const { t } = useTranslation()
  const entries = Object.entries(verification ?? {})
  if (entries.length === 0) return <p className="text-sm text-muted-foreground">{t('simulation.noVerification')}</p>
  const verdict = (v: unknown): boolean | null => {
    if (typeof v === 'boolean') return v
    if (v && typeof v === 'object') {
      const o = v as Record<string, unknown>
      if (typeof o.passed === 'boolean') return o.passed
      if (typeof o.ok === 'boolean') return o.ok
      if (typeof o.status === 'string') return o.status === 'PASS' || o.status === 'PASSED' || o.status === 'ok'
    }
    return null
  }
  return (
    <ul className="space-y-2">
      {entries.map(([k, v]) => {
        const ok = verdict(v)
        return (
          <li key={k} className="rounded-lg border p-3">
            <div className="flex items-center gap-2 text-sm font-medium">
              {ok === true ? <CheckCircle2 className="size-4 text-emerald-600" aria-label={t('simulation.passed')} /> : ok === false ? <XCircle className="size-4 text-rose-600" aria-label={t('simulation.failed')} /> : null}
              {t(`simulation.checks.${k}`, { defaultValue: k })}
            </div>
            {typeof v === 'object' && v !== null ? <JsonViewer value={v} defaultOpenDepth={1} className="mt-2" /> : typeof v !== 'boolean' ? <p className="mt-1 font-mono text-xs">{String(v)}</p> : null}
          </li>
        )
      })}
    </ul>
  )
}

function RunPanel({ runId, scenarios }: { runId: string; scenarios: SimulationScenario[] }) {
  const { t, i18n } = useTranslation()
  const run = useQuery({
    queryKey: ['simulations', 'run', runId],
    queryFn: () => simulationsApi.getRun(runId),
    refetchInterval: (q) => (!q.state.data || q.state.data.status === 'RUNNING' ? 1000 : false),
  })
  const scenario = scenarios.find((s) => s.id === run.data?.scenario_id)
  return (
    <Card className="border-primary/40">
      <CardHeader>
        <CardTitle className="text-base">{scenario ? scenarioText(scenario, i18n.language).name : t('simulation.run')}</CardTitle>
        <CardDescription className="font-mono text-xs">{runId}</CardDescription>
        <CardAction>{run.data ? <StatusBadge kind="simulation" value={run.data.status} /> : null}</CardAction>
      </CardHeader>
      <CardContent>
        <QueryState query={run}>
          {(r: SimulationRun) => (
            <div className="grid gap-6 xl:grid-cols-2">
              <div>
                <p className="mb-2 text-sm font-medium">
                  {t('simulation.stepLog')}
                  {r.status === 'RUNNING' ? <Loader2 className="ml-2 inline size-3.5 animate-spin" aria-label={t('common.loading')} /> : null}
                </p>
                <p className="mb-3 text-xs text-muted-foreground">
                  {formatDateTime(r.started_at, i18n.language, true)}
                  {r.finished_at ? ` · ${formatDuration(durationBetween(r.started_at, r.finished_at), i18n.language)}` : ''}
                </p>
                {r.steps.length === 0 ? (
                  <p className="text-sm text-muted-foreground">{t('simulation.waiting')}</p>
                ) : (
                  <ol className="relative max-h-[480px] space-y-3 overflow-y-auto border-l pl-4" aria-live="polite">
                    {r.steps.map((s, i) => (
                      <li key={`${s.at}-${i}`} className="text-sm">
                        <span className={cn('absolute -left-[5px] mt-1.5 size-2.5 rounded-full border-2 border-background', s.status === 'FAILED' || s.status === 'ERROR' ? 'bg-rose-500' : s.status === 'PASSED' || s.status === 'OK' || s.status === 'SUCCEEDED' ? 'bg-emerald-500' : 'bg-primary')} aria-hidden />
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-mono text-xs text-muted-foreground tabular">{formatTime(s.at, i18n.language)}</span>
                          <span className="rounded bg-muted px-1.5 text-[11px] font-medium">{t(`simulation.stepStatus.${s.status}`, { defaultValue: s.status })}</span>
                        </div>
                        <p className="mt-0.5">{i18n.language.startsWith('tr') ? s.message_tr || s.message : s.message || s.message_tr}</p>
                        {s.data !== null && s.data !== undefined && !(typeof s.data === 'object' && Object.keys(s.data as object).length === 0) ? <JsonViewer value={s.data} defaultOpenDepth={0} className="mt-1" /> : null}
                      </li>
                    ))}
                  </ol>
                )}
              </div>
              <div>
                <p className="mb-2 text-sm font-medium">{t('simulation.verification')}</p>
                {r.status === 'RUNNING' && Object.keys(r.verification ?? {}).length === 0 ? <p className="text-sm text-muted-foreground">{t('simulation.verificationPending')}</p> : <VerificationResults verification={r.verification} />}
              </div>
            </div>
          )}
        </QueryState>
      </CardContent>
    </Card>
  )
}

function FaultsCard({ overview }: { overview: SimulationsOverview }) {
  const { t } = useTranslation()
  const qc = useQueryClient()
  const catalog = faultCatalog(overview.known_faults)
  const [service, setService] = useState(catalog.services[0] ?? '')
  const faults = catalog.faultsFor(service)
  const [fault, setFault] = useState(faults[0] ?? '')
  const [value, setValue] = useState('1')
  const [ttl, setTtl] = useState('120')
  const ttlNum = Number(ttl)
  const ttlInvalid = !/^\d+$/.test(ttl) || ttlNum < 1 || ttlNum > 86400
  const invalidate = () => void qc.invalidateQueries({ queryKey: ['simulations', 'overview'] })
  const setFaultM = useMutation({
    mutationFn: () => simulationsApi.setFault({ service, fault, value, ttl_seconds: ttlNum }),
    onSuccess: () => {
      toastSuccess(t('simulation.faultSet', { service, fault }))
      invalidate()
    },
  })
  const clear = useMutation({
    mutationFn: simulationsApi.clearFaults,
    onSuccess: () => {
      toastSuccess(t('simulation.faultsCleared'))
      invalidate()
    },
  })
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">{t('simulation.activeFaults')}</CardTitle>
        <CardDescription>{t('simulation.activeFaultsHint')}</CardDescription>
        <CardAction>
          <Button variant="outline" size="sm" onClick={() => clear.mutate({})} disabled={clear.isPending || overview.active_faults.length === 0}>
            <Eraser /> {t('simulation.clearAll')}
          </Button>
        </CardAction>
      </CardHeader>
      <CardContent className="space-y-6">
        {overview.active_faults.length === 0 ? (
          <EmptyState icon={<CheckCircle2 />} title={t('simulation.noFaults')} />
        ) : (
          <div className="overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>{t('simulation.service')}</TableHead>
                  <TableHead>{t('simulation.fault')}</TableHead>
                  <TableHead>{t('simulation.value')}</TableHead>
                  <TableHead className="text-right">{t('simulation.ttl')}</TableHead>
                  <TableHead />
                </TableRow>
              </TableHeader>
              <TableBody>
                {overview.active_faults.map((f) => (
                  <TableRow key={`${f.service}-${f.fault}`}>
                    <TableCell className="font-medium">{f.service}</TableCell>
                    <TableCell className="font-mono text-xs">{f.fault}</TableCell>
                    <TableCell className="font-mono text-xs">{f.value}</TableCell>
                    <TableCell className="text-right tabular">{f.ttl_seconds ?? '∞'}</TableCell>
                    <TableCell className="text-right">
                      <Button variant="ghost" size="sm" onClick={() => clear.mutate({ service: f.service, fault: f.fault })} disabled={clear.isPending}>
                        <Trash2 /> {t('simulation.clear')}
                      </Button>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        )}
        <form
          className="grid gap-4 rounded-lg border p-4 sm:grid-cols-2 xl:grid-cols-5"
          onSubmit={(e) => {
            e.preventDefault()
            if (!service || !fault || ttlInvalid) return
            setFaultM.mutate()
          }}
        >
          <FormField id="fault-service" label={t('simulation.service')}>
            <Select
              value={service}
              onValueChange={(v) => {
                setService(v)
                setFault(catalog.faultsFor(v)[0] ?? '')
              }}
            >
              <SelectTrigger id="fault-service" className="w-full">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {catalog.services.map((s) => (
                  <SelectItem key={s} value={s}>
                    {s}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </FormField>
          <FormField id="fault-fault" label={t('simulation.fault')}>
            <Select value={fault} onValueChange={setFault}>
              <SelectTrigger id="fault-fault" className="w-full">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {faults.map((f) => (
                  <SelectItem key={f} value={f}>
                    {f}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </FormField>
          <FormField id="fault-value" label={t('simulation.value')} hint={t(`simulation.faultHints.${fault}`, { defaultValue: '' })}>
            <Input id="fault-value" value={value} onChange={(e) => setValue(e.target.value)} maxLength={64} />
          </FormField>
          <FormField id="fault-ttl" label={t('simulation.ttlSeconds')} error={ttlInvalid ? t('validation.range', { min: 1, max: 86400 }) : undefined}>
            <Input id="fault-ttl" inputMode="numeric" value={ttl} onChange={(e) => setTtl(e.target.value)} />
          </FormField>
          <div className="flex items-end">
            <Button type="submit" className="w-full" disabled={setFaultM.isPending || ttlInvalid || !service || !fault}>
              {setFaultM.isPending ? <Loader2 className="animate-spin" /> : <Plus />} {t('simulation.setFault')}
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
  )
}

export default function SimulationPage() {
  const { t, i18n } = useTranslation()
  const qc = useQueryClient()
  const [activeRun, setActiveRun] = useState<string | null>(null)
  const overview = useQuery({ queryKey: ['simulations', 'overview'], queryFn: simulationsApi.overview, refetchInterval: 5000 })
  const runs = useQuery({ queryKey: ['simulations', 'runs'], queryFn: simulationsApi.runs, refetchInterval: activeRun ? 3000 : 15_000 })
  const info = useQuery({ queryKey: ['system', 'info'], queryFn: systemApi.info, staleTime: 5 * 60_000 })
  const start = useMutation({
    mutationFn: simulationsApi.run,
    onSuccess: (res) => {
      setActiveRun(res.run_id)
      toastSuccess(t('simulation.started'))
      void qc.invalidateQueries({ queryKey: ['simulations'] })
    },
  })
  const scenarios = overview.data?.scenarios ?? []

  return (
    <div className="space-y-6">
      <PageHeader icon={<FlaskConical />} title={t('simulation.title')} description={t('simulation.subtitle')} />
      {info.data && !info.data.chaos_enabled ? (
        <Alert>
          <ShieldAlert />
          <AlertTitle>{t('simulation.chaosDisabled')}</AlertTitle>
          <AlertDescription>{t('simulation.chaosDisabledBody')}</AlertDescription>
        </Alert>
      ) : null}
      {activeRun ? <RunPanel runId={activeRun} scenarios={scenarios} /> : null}
      {overview.isPending ? (
        <CardsSkeleton count={6} />
      ) : overview.isError ? (
        <ErrorState error={overview.error} onRetry={() => void overview.refetch()} />
      ) : (
        <>
          <div>
            <h2 className="mb-3 text-lg font-semibold">{t('simulation.scenarios')}</h2>
            {scenarios.length === 0 ? (
              <EmptyState title={t('simulation.noScenarios')} />
            ) : (
              <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
                {scenarios.map((s) => {
                  const txt = scenarioText(s, i18n.language)
                  const other = i18n.language.startsWith('tr') ? s.description : s.description_tr
                  return (
                    <Card key={s.id} className="flex flex-col">
                      <CardHeader>
                        <CardTitle className="text-sm">{txt.name}</CardTitle>
                        <CardDescription className="font-mono text-[11px]">{s.id}</CardDescription>
                      </CardHeader>
                      <CardContent className="flex-1 space-y-2 text-sm">
                        <p>{txt.description}</p>
                        {other ? (
                          <p className="text-xs text-muted-foreground" lang={i18n.language.startsWith('tr') ? 'en' : 'tr'}>
                            {other}
                          </p>
                        ) : null}
                      </CardContent>
                      <CardFooter>
                        <Button size="sm" onClick={() => start.mutate(s.id)} disabled={start.isPending}>
                          {start.isPending && start.variables === s.id ? <Loader2 className="animate-spin" /> : <Play />} {t('simulation.runScenario')}
                        </Button>
                      </CardFooter>
                    </Card>
                  )
                })}
              </div>
            )}
          </div>
          <FaultsCard key={JSON.stringify(Object.keys(overview.data.known_faults ?? {}))} overview={overview.data} />
        </>
      )}
      <Card>
        <CardHeader>
          <CardTitle className="text-base">{t('simulation.recentRuns')}</CardTitle>
        </CardHeader>
        <CardContent>
          <QueryState query={runs} isEmpty={(d) => d.items.length === 0} empty={<EmptyState title={t('simulation.noRuns')} />}>
            {(d) => (
              <div className="overflow-x-auto">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>{t('simulation.startedAt')}</TableHead>
                      <TableHead>{t('simulation.scenario')}</TableHead>
                      <TableHead>{t('common.status')}</TableHead>
                      <TableHead>{t('simulation.duration')}</TableHead>
                      <TableHead />
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {d.items.map((r) => {
                      const sc = scenarios.find((s) => s.id === r.scenario_id)
                      return (
                        <TableRow key={r.run_id} data-state={activeRun === r.run_id ? 'selected' : undefined}>
                          <TableCell className="text-xs whitespace-nowrap tabular">{formatDateTime(r.started_at, i18n.language, true)}</TableCell>
                          <TableCell className="text-sm">{sc ? scenarioText(sc, i18n.language).name : r.scenario_id}</TableCell>
                          <TableCell>
                            <StatusBadge kind="simulation" value={r.status} />
                          </TableCell>
                          <TableCell className="text-xs tabular">{formatDuration(durationBetween(r.started_at, r.finished_at), i18n.language)}</TableCell>
                          <TableCell className="text-right">
                            <Button variant="ghost" size="sm" onClick={() => setActiveRun(r.run_id)}>
                              {t('common.view')}
                            </Button>
                          </TableCell>
                        </TableRow>
                      )
                    })}
                  </TableBody>
                </Table>
              </div>
            )}
          </QueryState>
        </CardContent>
      </Card>
    </div>
  )
}
