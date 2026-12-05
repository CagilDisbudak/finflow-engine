/** Audit logs (GET /audit/logs, AUDITOR/ADMIN) with filters and pagination. / Denetim kayıtları. */
import { useQuery } from '@tanstack/react-query'
import { ChevronRight, ScrollText } from 'lucide-react'
import { Fragment, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { auditApi } from '@/api/services/identity'
import type { AuditLogFilters } from '@/api/types'
import { IdText } from '@/components/common/copy-button'
import { DateRangeFilter, FilterBar, SearchInput, SelectFilter, TextFilter } from '@/components/common/filters'
import { JsonViewer } from '@/components/common/json-viewer'
import { PageHeader } from '@/components/common/page-header'
import { Pagination } from '@/components/common/pagination'
import { EmptyState, QueryState } from '@/components/common/states'
import { StatusBadge } from '@/components/common/status-badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { useListParams } from '@/hooks/use-list-params'
import { dayEndIso, dayStartIso, formatDateTime } from '@/lib/format'
import { cn } from '@/lib/utils'

const KEYS = ['service', 'actor_id', 'action', 'resource_type', 'resource_id', 'outcome', 'correlation_id', 'search', 'from', 'to'] as const
const SERVICES = ['gateway', 'identity-service', 'account-service', 'payment-service', 'orchestrator-service', 'ledger-service', 'fraud-service', 'notification-service', 'reporting-service']

export default function AuditLogsPage() {
  const { t, i18n } = useTranslation()
  const { values, page, pageSize, set, setPage, setPageSize, reset } = useListParams(KEYS, 25)
  const [open, setOpen] = useState<string | null>(null)
  const filters: AuditLogFilters = {
    page,
    page_size: pageSize,
    service: values.service,
    actor_id: values.actor_id,
    action: values.action,
    resource_type: values.resource_type,
    resource_id: values.resource_id,
    outcome: values.outcome,
    correlation_id: values.correlation_id,
    search: values.search,
    date_from: dayStartIso(values.from),
    date_to: dayEndIso(values.to),
  }
  const query = useQuery({ queryKey: ['audit', filters], queryFn: () => auditApi.list(filters), placeholderData: (p) => p })

  return (
    <div>
      <PageHeader icon={<ScrollText />} title={t('audit.title')} description={t('audit.subtitle')} />
      <FilterBar onReset={reset}>
        <SearchInput value={values.search} onChange={(v) => set({ search: v })} />
        <SelectFilter label={t('audit.service')} value={values.service} onChange={(v) => set({ service: v })} options={SERVICES.map((s) => ({ value: s, label: s }))} className="w-48" />
        <TextFilter label={t('audit.action')} value={values.action} onChange={(v) => set({ action: v })} placeholder="payment.transfer.create" />
        <SelectFilter label={t('audit.outcome')} value={values.outcome} onChange={(v) => set({ outcome: v })} options={['SUCCESS', 'FAILURE', 'DENIED'].map((s) => ({ value: s, label: t(`status.outcome.${s}`) }))} className="w-36" />
        <TextFilter label={t('audit.actorId')} value={values.actor_id} onChange={(v) => set({ actor_id: v })} placeholder="UUID" className="w-64" />
        <TextFilter label={t('audit.resourceType')} value={values.resource_type} onChange={(v) => set({ resource_type: v })} placeholder="payment" className="w-36" />
        <TextFilter label={t('audit.resourceId')} value={values.resource_id} onChange={(v) => set({ resource_id: v })} placeholder="UUID" className="w-64" />
        <TextFilter label={t('events.correlationId')} value={values.correlation_id} onChange={(v) => set({ correlation_id: v })} placeholder="UUID" className="w-64" />
        <DateRangeFilter from={values.from} to={values.to} onChange={(r) => set({ from: r.from, to: r.to })} />
      </FilterBar>
      <Card>
        <CardContent>
          <QueryState query={query} isEmpty={(d) => d.items.length === 0} empty={<EmptyState title={t('audit.empty')} />}>
            {(d) => (
              <>
                <div className="overflow-x-auto">
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead className="w-8">
                          <span className="sr-only">{t('common.expand')}</span>
                        </TableHead>
                        <TableHead>{t('audit.occurredAt')}</TableHead>
                        <TableHead>{t('audit.service')}</TableHead>
                        <TableHead>{t('audit.action')}</TableHead>
                        <TableHead>{t('audit.actor')}</TableHead>
                        <TableHead>{t('audit.resource')}</TableHead>
                        <TableHead>{t('audit.outcome')}</TableHead>
                        <TableHead>{t('audit.ip')}</TableHead>
                        <TableHead>{t('events.correlationId')}</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {d.items.map((log) => (
                        <Fragment key={log.id}>
                          <TableRow>
                            <TableCell>
                              <Button variant="ghost" size="icon-xs" aria-expanded={open === log.id} aria-label={t('common.details')} onClick={() => setOpen(open === log.id ? null : log.id)}>
                                <ChevronRight className={cn('transition-transform', open === log.id && 'rotate-90')} />
                              </Button>
                            </TableCell>
                            <TableCell className="text-xs whitespace-nowrap tabular">{formatDateTime(log.occurred_at, i18n.language, true)}</TableCell>
                            <TableCell className="text-xs">{log.service}</TableCell>
                            <TableCell className="font-mono text-xs">{log.action}</TableCell>
                            <TableCell className="text-xs">
                              {log.actor_role ? <span className="block">{t(`roles.${log.actor_role}`, { defaultValue: log.actor_role })}</span> : null}
                              <IdText value={log.actor_id} />
                            </TableCell>
                            <TableCell className="text-xs">
                              {log.resource_type ?? '—'}
                              {log.resource_id ? (
                                log.resource_type === 'payment' ? (
                                  <Link to={`/payments/${log.resource_id}`} className="block font-mono text-primary hover:underline">
                                    {log.resource_id.slice(0, 8)}…
                                  </Link>
                                ) : (
                                  <span className="block">
                                    <IdText value={log.resource_id} />
                                  </span>
                                )
                              ) : null}
                            </TableCell>
                            <TableCell>
                              <StatusBadge kind="outcome" value={log.outcome} />
                            </TableCell>
                            <TableCell className="font-mono text-xs">{log.ip ?? '—'}</TableCell>
                            <TableCell>
                              {log.correlation_id ? (
                                <button type="button" className="font-mono text-xs text-primary hover:underline" onClick={() => set({ correlation_id: log.correlation_id })}>
                                  {log.correlation_id.slice(0, 8)}…
                                </button>
                              ) : (
                                '—'
                              )}
                            </TableCell>
                          </TableRow>
                          {open === log.id ? (
                            <TableRow className="hover:bg-transparent">
                              <TableCell colSpan={9} className="bg-muted/30">
                                <JsonViewer value={log.details} />
                              </TableCell>
                            </TableRow>
                          ) : null}
                        </Fragment>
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
    </div>
  )
}
