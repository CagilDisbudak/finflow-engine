/** Ledger service endpoints. / Defter servisi uçları. */
import { api } from '../client'
import type {
  LedgerAccount,
  LedgerAccountBalance,
  LedgerEntry,
  LedgerEntryFilters,
  FxPositions,
  FxRevaluationRun,
  PageParams,
  Paginated,
  TrialBalance,
} from '../types'

export const ledgerApi = {
  entries: (filters: LedgerEntryFilters = {}) => api.get<Paginated<LedgerEntry>>('/ledger/entries', { ...filters }),
  entry: (id: string) => api.get<LedgerEntry>(`/ledger/entries/${encodeURIComponent(id)}`),
  accounts: (params: PageParams & { currency?: string; search?: string } = {}) =>
    api.get<Paginated<LedgerAccount>>('/ledger/accounts', { ...params }),
  accountBalance: (accountRef: string) =>
    api.get<LedgerAccountBalance>(`/ledger/accounts/${encodeURIComponent(accountRef)}/balance`),
  trialBalance: () => api.get<TrialBalance>('/ledger/trial-balance'),
  fxPositions: () => api.get<FxPositions>('/ledger/fx/positions'),
  fxRevaluations: () => api.get<{ items: FxRevaluationRun[] }>('/ledger/fx/revaluations'),
  runFxRevaluation: () => api.post<FxRevaluationRun>('/ledger/fx/revaluations', {}),
}
