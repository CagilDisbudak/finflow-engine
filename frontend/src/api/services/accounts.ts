/** Account service endpoints. / Hesap servisi uçları. */
import { api } from '../client'
import type {
  Account,
  AccountBalance,
  AccountFilters,
  AccountLookup,
  BalanceMovement,
  CommonFilters,
  CreateAccountRequest,
  Paginated,
} from '../types'

/** Account numbers are displayed grouped ("FF12 3456 …"); the lookup receives them without spaces. */
export function normalizeAccountNumber(input: string): string {
  return input.replace(/\s+/g, '').toUpperCase()
}

export const accountsApi = {
  list: (filters: AccountFilters = {}) => api.get<Paginated<Account>>('/accounts', { ...filters }),
  create: (body: CreateAccountRequest) => api.post<Account>('/accounts', body),
  /** Legal entities accounts can be opened in (ADR-0015). / Hesap açılabilecek grup şirketleri. */
  tenants: () => api.get<{ items: string[]; default: string }>('/accounts/tenants'),
  get: (id: string) => api.get<Account>(`/accounts/${encodeURIComponent(id)}`),
  balance: (id: string) => api.get<AccountBalance>(`/accounts/${encodeURIComponent(id)}/balance`),
  transactions: (id: string, filters: CommonFilters = {}) =>
    api.get<Paginated<BalanceMovement>>(`/accounts/${encodeURIComponent(id)}/transactions`, { ...filters }),
  freeze: (id: string, reason: string) => api.post<Account>(`/accounts/${encodeURIComponent(id)}/freeze`, { reason }),
  unfreeze: (id: string, reason: string) => api.post<Account>(`/accounts/${encodeURIComponent(id)}/unfreeze`, { reason }),
  close: (id: string, reason: string) => api.post<Account>(`/accounts/${encodeURIComponent(id)}/close`, { reason }),
  lookup: (accountNumber: string, signal?: AbortSignal) =>
    api.get<AccountLookup>('/accounts/lookup', { account_number: normalizeAccountNumber(accountNumber) }, { signal }),
}
