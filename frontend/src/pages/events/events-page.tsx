/**
 * Kafka Event Explorer: filter by topic/type/correlation id, JSON viewer, correlation flow
 * ordered by time, DLQ / retry topics highlighted.
 * Kafka Olay Gezgini: topic/tip/korelasyon filtresi, JSON görüntüleyici, zamana göre akış,
 * DLQ / retry topic'leri vurgulu.
 *
 * Data: GET /events, /events/{event_id}, /events/topics
 */
import { useQuery } from '@tanstack/react-query'
import { AlertOctagon, ArrowDown, RadioTower, RotateCw, Workflow, X } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { eventsApi } from '@/api/services/reporting'
import type { EventFilters, EventRecord } from '@/api/types'
import { CopyButton } from '@/components/common/copy-button'
import { DateRangeFilter, FilterBar, SearchInput, SelectFilter, TextFilter } from '@/components/common/filters'
import { JsonViewer } from '@/components/common/json-viewer'
import { PageHeader } from '@/components/common/page-header'
import { Pagination } from '@/components/common/pagination'
import { EmptyState, ErrorState, QueryState, TableSkeleton } from '@/components/common/states'
import { Button } from '@/components/ui/button'
import { Card, CardAction, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { useListParams } from '@/hooks/use-list-params'
import { dayEndIso, dayStartIso, formatDateTime, formatDuration, formatNumber, formatRelative, formatTime, shortId } from '@/lib/format'
import { cn } from '@/lib/utils'

const KEYS = ['topic', 'event_type', 'correlation_id', 'key', 'producer', 'search', 'from', 'to'] as const

function topicKind(topic: string): 'dlq' | 'retry' | 'normal' {
  if (topic.startsWith('dlq.')) return 'dlq'
  if (topic.startsWith('retry.')) return 'retry'
  return 'normal'
}

function TopicBadge({ topic }: { topic: string }) {
  const kind = topicKind(topic)
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1 rounded px-1.5 py-0.5 font-mono text-[11px]',
        kind === 'dlq' && 'bg-red-500/15 text-red-700 dark:text-red-300',
        kind === 'retry' && 'bg-amber-500/15 text-amber-800 dark:text-amber-300',
        kind === 'normal' && 'bg-muted text-foreground',
      )}
    >
      {kind === 'dlq' ? <AlertOctagon className="size-3" aria-hidden /> : kind === 'retry' ? <RotateCw className="size-3" aria-hidden /> : null}
      {topic}
    </span>
  )
}

function EventSheet({ eventId, onClose, onCorrelation }: { eventId: string | null; onClose: () => void; onCorrelation: (id: string) => void }) {
  const { t, i18n } = useTranslation()
  const query = useQuery({ queryKey: ['events', 'detail', eventId], queryFn: () => eventsApi.get(eventId as string), enabled: !!eventId })
  return (
    <Sheet open={!!eventId} onOpenChange={(o) => !o && onClose()}>
      <SheetContent className="w-full overflow-y-auto sm:max-w-2xl">
        <SheetHeader>
          <SheetTitle>{query.data?.event_type ?? t('events.event')}</SheetTitle>
          <SheetDescription className="font-mono text-xs">{eventId}</SheetDescription>
        </SheetHeader>
        <div className="space-y-4 px-4 pb-6">
          {query.isPending ? (
            <TableSkeleton rows={6} cols={1} />
          ) : query.isError ? (
            <ErrorState error={query.error} onRetry={() => void query.refetch()} compact />
          ) : (
            <>
              <dl className="grid grid-cols-2 gap-3 text-sm">
                <div>
                  <dt className="text-xs text-muted-foreground">{t('events.topic')}</dt>
                  <dd>
                    <TopicBadge topic={query.data.topic} />
                  </dd>
                </div>
                <div>
                  <dt className="text-xs text-muted-foreground">{t('events.coordinates')}</dt>
                  <dd className="font-mono text-xs">
                    p{query.data.partition ?? '?'} @ {query.data.offset ?? '?'}
                  </dd>
                </div>
                <div>
                  <dt className="text-xs text-muted-foreground">{t('events.producer')}</dt>
                  <dd className="text-xs">{query.data.producer}</dd>
                </div>
                <div>
                  <dt className="text-xs text-muted-foreground">{t('events.occurredAt')}</dt>
                  <dd className="text-xs tabular">{formatDateTime(query.data.occurred_at, i18n.language, true)}</dd>
                </div>
                {query.data.headers?.schema_subject ? (
                  <div className="col-span-2">
                    <dt className="text-xs text-muted-foreground">{t('events.schema')}</dt>
                    <dd className="font-mono text-xs">
                      {String(query.data.headers.schema_subject)}
                      {query.data.headers.schema_id ? ` · id ${String(query.data.headers.schema_id)}` : ''}
                    </dd>
                  </div>
                ) : null}
                <div className="col-span-2">
                  <dt className="text-xs text-muted-foreground">{t('events.correlationId')}</dt>
                  <dd className="flex items-center gap-1">
                    {query.data.correlation_id ? (
                      <>
                        <Button
                          variant="link"
                          size="sm"
                          className="h-auto px-0 font-mono text-xs"
                          onClick={() => {
                            onCorrelation(query.data.correlation_id as string)
                            onClose()
                          }}
                        >
                          {query.data.correlation_id}
                        </Button>
                        <CopyButton value={query.data.correlation_id} />
                      </>
                    ) : (
                      '—'
                    )}
                  </dd>
                </div>
              </dl>
              <JsonViewer value={query.data} defaultOpenDepth={3} />
            </>
          )}
        </div>
      </SheetContent>
    </Sheet>
  )
}

function FlowView({ correlationId, onOpen, onClear }: { correlationId: string; onOpen: (id: string) => void; onClear: () => void }) {
  const { t, i18n } = useTranslation()
  const query = useQuery({
    queryKey: ['events', 'flow', correlationId],
    queryFn: () => eventsApi.list({ correlation_id: correlationId, ordering: 'occurred_at', page_size: 100 }),
    refetchInterval: 10_000,
  })
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base">
          <Workflow className="size-4" /> {t('events.flowTitle')}
        </CardTitle>
        <CardDescription className="font-mono text-xs">{correlationId}</CardDescription>
        <CardAction>
          <Button variant="ghost" size="sm" onClick={onClear}>
            <X /> {t('events.clearFlow')}
          </Button>
        </CardAction>
      </CardHeader>
      <CardContent>
        <QueryState query={query} isEmpty={(d) => d.items.length === 0} empty={<EmptyState title={t('events.empty')} />}>
          {(d) => {
            const items = [...d.items].sort((a, b) => a.occurred_at.localeCompare(b.occurred_at))
            const t0 = new Date(items[0]?.occurred_at ?? 0).getTime()
            return (
              <ol className="space-y-1" aria-label={t('events.flowTitle')}>
                {items.map((e, i) => {
                  const offset = new Date(e.occurred_at).getTime() - t0
                  const kind = topicKind(e.topic)
                  return (
                    <li key={e.event_id}>
                      <button
                        type="button"
                        onClick={() => onOpen(e.event_id)}
                        className={cn(
                          'grid w-full grid-cols-[120px_1fr] items-start gap-3 rounded-lg border px-3 py-2 text-left hover:bg-muted/50 focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none sm:grid-cols-[120px_160px_1fr]',
                          kind === 'dlq' && 'border-red-300 dark:border-red-900',
                          kind === 'retry' && 'border-amber-300 dark:border-amber-900',
                        )}
                      >
                        <span className="text-xs text-muted-foreground tabular">
                          +{formatDuration(offset, i18n.language)}
                          <span className="block">{formatTime(e.occurred_at, i18n.language)}</span>
                        </span>
                        <span className="hidden text-xs sm:block">
                          <span className="font-medium">{e.producer}</span>
                        </span>
                        <span className="min-w-0">
                          <span className="block text-sm font-medium">{e.event_type}</span>
                          <TopicBadge topic={e.topic} />
                          {e.key ? <span className="ml-2 font-mono text-[11px] text-muted-foreground">key={shortId(e.key, 12)}</span> : null}
                        </span>
                      </button>
                      {i < items.length - 1 ? <ArrowDown className="mx-auto my-0.5 size-3 text-muted-foreground" aria-hidden /> : null}
                    </li>
                  )
                })}
              </ol>
            )
          }}
        </QueryState>
      </CardContent>
    </Card>
  )
}

export default function EventsPage() {
  const { t, i18n } = useTranslation()
  const { values, page, pageSize, set, setPage, setPageSize, reset } = useListParams(KEYS, 25)
  const [openId, setOpenId] = useState<string | null>(null)
  const topics = useQuery({ queryKey: ['events', 'topics'], queryFn: eventsApi.topics, refetchInterval: 30_000 })
  const filters: EventFilters = {
    page,
    page_size: pageSize,
    topic: values.topic,
    event_type: values.event_type,
    key: values.key,
    producer: values.producer,
    search: values.search,
    date_from: dayStartIso(values.from),
    date_to: dayEndIso(values.to),
    ordering: '-occurred_at',
  }
  const events = useQuery({ queryKey: ['events', 'list', filters], queryFn: () => eventsApi.list(filters), placeholderData: (p) => p, enabled: !values.correlation_id, refetchInterval: 15_000 })
  const topicItems = [...(topics.data?.items ?? [])].sort((a, b) => {
    const rank = (x: string) => (topicKind(x) === 'dlq' ? 0 : topicKind(x) === 'retry' ? 1 : 2)
    return rank(a.topic) - rank(b.topic) || a.topic.localeCompare(b.topic)
  })
  const dlqCount = topicItems.filter((x) => topicKind(x.topic) === 'dlq').reduce((acc, x) => acc + x.count, 0)
  const setCorrelation = (id: string) => set({ correlation_id: id })

  return (
    <div className="space-y-6">
      <PageHeader icon={<RadioTower />} title={t('events.title')} description={t('events.subtitle')} />
      <div className="grid gap-6 xl:grid-cols-[320px_1fr]">
        <Card className="h-fit">
          <CardHeader>
            <CardTitle className="text-base">{t('events.topics')}</CardTitle>
            <CardDescription>{dlqCount > 0 ? t('events.dlqWarning', { count: dlqCount }) : t('events.topicsHint')}</CardDescription>
          </CardHeader>
          <CardContent>
            <QueryState query={topics} loading={<TableSkeleton rows={8} cols={1} />} isEmpty={(d) => d.items.length === 0} empty={<EmptyState title={t('events.noTopics')} />}>
              {() => (
                <ul className="max-h-[560px] space-y-0.5 overflow-y-auto">
                  {topicItems.map((tp) => (
                    <li key={tp.topic}>
                      <button
                        type="button"
                        onClick={() => set({ topic: values.topic === tp.topic ? '' : tp.topic, correlation_id: '' })}
                        aria-pressed={values.topic === tp.topic}
                        className={cn('flex w-full items-center justify-between gap-2 rounded px-2 py-1.5 text-left hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none', values.topic === tp.topic && 'bg-accent')}
                      >
                        <span className="min-w-0">
                          <TopicBadge topic={tp.topic} />
                          <span className="block text-[11px] text-muted-foreground">{tp.last_event_at ? formatRelative(tp.last_event_at, i18n.language) : '—'}</span>
                        </span>
                        <span className="text-xs font-medium tabular">{formatNumber(tp.count, i18n.language)}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </QueryState>
          </CardContent>
        </Card>
        <div className="min-w-0 space-y-4">
          <FilterBar onReset={reset}>
            <SelectFilter label={t('events.topic')} value={values.topic} onChange={(v) => set({ topic: v })} options={topicItems.map((x) => ({ value: x.topic, label: x.topic }))} className="w-56" />
            <TextFilter label={t('events.eventType')} value={values.event_type} onChange={(v) => set({ event_type: v })} placeholder="funds.reserved" />
            <TextFilter label={t('events.correlationId')} value={values.correlation_id} onChange={setCorrelation} placeholder="UUID" className="w-64" />
            <TextFilter label={t('events.key')} value={values.key} onChange={(v) => set({ key: v })} placeholder="payment_id" className="w-64" />
            <TextFilter label={t('events.producer')} value={values.producer} onChange={(v) => set({ producer: v })} placeholder="payment-service" />
            <SearchInput value={values.search} onChange={(v) => set({ search: v })} />
            <DateRangeFilter from={values.from} to={values.to} onChange={(r) => set({ from: r.from, to: r.to })} />
          </FilterBar>
          {values.correlation_id ? (
            <FlowView correlationId={values.correlation_id} onOpen={setOpenId} onClear={() => set({ correlation_id: '' })} />
          ) : (
            <Card>
              <CardContent>
                <QueryState query={events} isEmpty={(d) => d.items.length === 0} empty={<EmptyState title={t('events.empty')} />}>
                  {(d) => (
                    <>
                      <div className="overflow-x-auto">
                        <Table>
                          <TableHeader>
                            <TableRow>
                              <TableHead>{t('events.occurredAt')}</TableHead>
                              <TableHead>{t('events.topic')}</TableHead>
                              <TableHead>{t('events.eventType')}</TableHead>
                              <TableHead>{t('events.producer')}</TableHead>
                              <TableHead>{t('events.key')}</TableHead>
                              <TableHead>{t('events.correlationId')}</TableHead>
                              <TableHead>{t('events.coordinates')}</TableHead>
                            </TableRow>
                          </TableHeader>
                          <TableBody>
                            {d.items.map((e: EventRecord) => (
                              <TableRow key={e.event_id} className="cursor-pointer" onClick={(ev) => !(ev.target as HTMLElement).closest('button') && setOpenId(e.event_id)}>
                                <TableCell className="text-xs whitespace-nowrap tabular">{formatDateTime(e.occurred_at, i18n.language, true)}</TableCell>
                                <TableCell>
                                  <TopicBadge topic={e.topic} />
                                </TableCell>
                                <TableCell className="text-sm font-medium">
                                  <button type="button" className="hover:underline" onClick={() => setOpenId(e.event_id)}>
                                    {e.event_type}
                                  </button>
                                </TableCell>
                                <TableCell className="text-xs">{e.producer}</TableCell>
                                <TableCell className="font-mono text-xs" title={e.key ?? ''}>
                                  {shortId(e.key, 10)}
                                </TableCell>
                                <TableCell>
                                  {e.correlation_id ? (
                                    <button type="button" className="font-mono text-xs text-primary hover:underline" onClick={() => setCorrelation(e.correlation_id as string)} title={t('events.showFlow')}>
                                      {shortId(e.correlation_id, 10)}
                                    </button>
                                  ) : (
                                    '—'
                                  )}
                                </TableCell>
                                <TableCell className="font-mono text-xs text-muted-foreground">
                                  {e.partition ?? '?'}:{e.offset ?? '?'}
                                </TableCell>
                              </TableRow>
                            ))}
                          </TableBody>
                        </Table>
                      </div>
                      <Pagination page={d.page} pageSize={d.page_size} total={d.total} totalPages={d.total_pages} onPageChange={setPage} onPageSizeChange={setPageSize} />
                    </>
                  )}
                </QueryState>
              </CardContent>
            </Card>
          )}
        </div>
      </div>
      <EventSheet eventId={openId} onClose={() => setOpenId(null)} onCorrelation={setCorrelation} />
    </div>
  )
}
