/** Orchestrator (saga) endpoints. / Saga orkestratör uçları. */
import { api } from '../client'
import type { ItemsResponse, Paginated, Saga, SagaFilters, SagaStats } from '../types'

export const sagasApi = {
  list: (filters: SagaFilters = {}) => api.get<Paginated<Saga>>('/sagas', { ...filters }),
  stats: () => api.get<SagaStats>('/sagas/stats'),
  /** Forward saga first, then the reversal saga if any. */
  forPayment: (paymentId: string) => api.get<ItemsResponse<Saga>>(`/sagas/${encodeURIComponent(paymentId)}`),
  retry: (sagaId: string) => api.post<Saga>(`/sagas/${encodeURIComponent(sagaId)}/retry`),
}
