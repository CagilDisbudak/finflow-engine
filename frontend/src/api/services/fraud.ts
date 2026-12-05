/** Fraud service endpoints. / Dolandırıcılık servisi uçları. */
import { api } from '../client'
import type {
  FraudAlert,
  FraudAlertFilters,
  FraudAssessment,
  FraudReviewRequest,
  FraudSettings,
  FraudStats,
  Paginated,
} from '../types'

export const fraudApi = {
  alerts: (filters: FraudAlertFilters = {}) => api.get<Paginated<FraudAlert>>('/fraud/alerts', { ...filters }),
  alert: (id: string) => api.get<FraudAlert>(`/fraud/alerts/${encodeURIComponent(id)}`),
  review: (id: string, body: FraudReviewRequest) => api.post<FraudAlert>(`/fraud/alerts/${encodeURIComponent(id)}/review`, body),
  /** LLM (or deterministic fallback) explanation; may take a while. */
  explain: (id: string) =>
    api.request<Partial<FraudAlert> & { llm_explanation?: string | null }>(`/fraud/alerts/${encodeURIComponent(id)}/explain`, {
      method: 'POST',
      body: {},
      timeoutMs: 60_000,
    }),
  assessment: (paymentId: string) => api.get<FraudAssessment>(`/fraud/assessments/${encodeURIComponent(paymentId)}`),
  stats: () => api.get<FraudStats>('/fraud/stats'),
  settings: () => api.get<FraudSettings>('/fraud/settings'),
  updateSettings: (body: FraudSettings) => api.put<FraudSettings>('/fraud/settings', body),
}
