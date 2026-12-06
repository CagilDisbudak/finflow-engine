/** Reporting service endpoints (dashboards, reports, reconciliation, event explorer). / Raporlama servisi uçları. */
import { api } from '../client'
import type {

  DailySummaryItem,
  DashboardMetrics,
  Discrepancy,
  DiscrepancyReviewRequest,
  EventFilters,
  EventRecord,
  EventTopic,
  ItemsResponse,
  KafkaLag,
  PageParams,
  Paginated,
  PaymentFilters,
  QueryParams,
  ReconciliationReport,
  ReportFormat,
  Statement,
  TimeseriesPoint,
  AccountStreamEvent,
  AccountStreamState,
} from '../types'

export const dashboardApi = {
  metrics: (window: string) => api.get<DashboardMetrics>('/dashboard/metrics', { window }),
  timeseries: (window: string, bucket: string) =>
    api.get<ItemsResponse<TimeseriesPoint>>('/dashboard/timeseries', { window, bucket }),
  kafkaLag: () => api.get<KafkaLag>('/dashboard/kafka-lag'),
}

function stripPaging(filters: QueryParams): QueryParams {
  const { page: _page, page_size: _size, ...rest } = filters
  return rest
}

export const reportsApi = {
  /** Transaction history export (payment facts) with the same filters as GET /payments. */
  exportTransactions: (filters: PaymentFilters, format: ReportFormat) =>
    api.download('/reports/transactions', { ...stripPaging({ ...filters }), format }, `transactions.${format}`),
  statement: (params: { account_id: string; date_from?: string; date_to?: string }) =>
    api.get<Statement>('/reports/statements', { ...params, format: 'json' }),
  exportStatement: (params: { account_id: string; date_from?: string; date_to?: string }, format: ReportFormat) =>
    api.download('/reports/statements', { ...params, format }, `statement.${format}`),
  dailySummary: (params: { date_from?: string; date_to?: string } = {}) =>
    api.get<ItemsResponse<DailySummaryItem>>('/reports/daily-summary', { ...params }),
  exportDailySummary: (params: { date_from?: string; date_to?: string }, format: ReportFormat) =>
    api.download('/reports/daily-summary', { ...params, format }, `daily-summary.${format}`),
  exportFailedPayments: (format: ReportFormat) =>
    api.download('/reports/failed-payments', { format }, `failed-payments.${format}`),
  exportFraudAlerts: (format: ReportFormat, filters: QueryParams = {}) =>
    api.download('/reports/fraud-alerts', { ...stripPaging(filters), format }, `fraud-alerts.${format}`),
  /** Event-sourced account state; ``at`` = ISO instant for time travel. / Olay kaynaklı hesap durumu. */
  accountState: (accountId: string, at?: string) =>
    api.get<AccountStreamState>(`/reports/accounts/${encodeURIComponent(accountId)}/state`, at ? { at } : {}),
  accountEvents: (accountId: string, limit = 10) =>
    api.get<ItemsResponse<AccountStreamEvent>>(`/reports/accounts/${encodeURIComponent(accountId)}/events`, { limit }),
}

export const reconciliationApi = {
  reports: (params: PageParams = {}) => api.get<ItemsResponse<ReconciliationReport>>('/reconciliation/reports', { ...params }),
  report: (id: string) => api.get<ReconciliationReport>(`/reconciliation/reports/${encodeURIComponent(id)}`),
  /** Runs synchronously (≤ 30 s) – generous client timeout. */
  run: () => api.request<ReconciliationReport>('/reconciliation/run', { method: 'POST', body: {}, timeoutMs: 45_000 }),
  discrepancies: (params: PageParams & { status?: string } = {}) =>
    api.get<ItemsResponse<Discrepancy>>('/reconciliation/discrepancies', { ...params }),
  review: (id: string, body: DiscrepancyReviewRequest) =>
    api.post<Discrepancy>(`/reconciliation/discrepancies/${encodeURIComponent(id)}/review`, body),
}

export const eventsApi = {
  list: (filters: EventFilters = {}) => api.get<Paginated<EventRecord>>('/events', { ...filters }),
  get: (eventId: string) => api.get<EventRecord>(`/events/${encodeURIComponent(eventId)}`),
  topics: () => api.get<ItemsResponse<EventTopic>>('/events/topics'),
}

