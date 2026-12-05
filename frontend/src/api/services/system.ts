/** Gateway endpoints (health, outbox, info, failure simulation). / Gateway uçları. */
import { api } from '../client'
import type {
  ItemsResponse,
  OutboxStats,
  SetFaultRequest,
  SimulationRun,
  SimulationsOverview,
  SystemHealth,
  SystemInfo,
} from '../types'

export const systemApi = {
  health: () => api.get<SystemHealth>('/system/health'),
  outbox: () => api.get<ItemsResponse<OutboxStats>>('/system/outbox'),
  info: () => api.get<SystemInfo>('/system/info', undefined, { auth: false }),
}

export const simulationsApi = {
  overview: () => api.get<SimulationsOverview>('/admin/simulations'),
  setFault: (body: SetFaultRequest) => api.post<unknown>('/admin/simulations/faults', body),
  /** Both parameters optional; omitting them clears every active fault. */
  clearFaults: (params: { service?: string; fault?: string } = {}) => api.del<unknown>('/admin/simulations/faults', params),
  run: (scenarioId: string) => api.post<{ run_id: string }>(`/admin/simulations/${encodeURIComponent(scenarioId)}/run`),
  getRun: (runId: string) => api.get<SimulationRun>(`/admin/simulations/runs/${encodeURIComponent(runId)}`),
  runs: () => api.get<ItemsResponse<SimulationRun>>('/admin/simulations/runs'),
}
