/** Payment service endpoints. / Ödeme servisi uçları. */
import { api } from '../client'
import type { CashOperationRequest, FxQuote, FxRates, Paginated, Payment, PaymentFilters, RefundRequest, TransferRequest } from '../types'

/** Money-moving POSTs always carry an Idempotency-Key and expose the replay flag. */
export const paymentsApi = {
  list: (filters: PaymentFilters = {}) =>
    api.get<Paginated<Payment>>('/payments', { ordering: '-created_at', ...filters }),
  get: (id: string) => api.get<Payment>(`/payments/${encodeURIComponent(id)}`),
  transfer: (body: TransferRequest, idempotencyKey: string) =>
    api.requestWithMeta<Payment>('/payments/transfers', { method: 'POST', body, idempotencyKey }),
  deposit: (body: CashOperationRequest, idempotencyKey: string) =>
    api.requestWithMeta<Payment>('/payments/deposits', { method: 'POST', body, idempotencyKey }),
  withdraw: (body: CashOperationRequest, idempotencyKey: string) =>
    api.requestWithMeta<Payment>('/payments/withdrawals', { method: 'POST', body, idempotencyKey }),
  cancel: (id: string, reason: string) =>
    api.requestWithMeta<Payment>(`/payments/${encodeURIComponent(id)}/cancel`, { method: 'POST', body: { reason } }),
  reverse: (id: string, reason: string, idempotencyKey: string) =>
    api.requestWithMeta<Payment>(`/payments/${encodeURIComponent(id)}/reverse`, {
      method: 'POST',
      body: { reason },
      idempotencyKey,
    }),
  refund: (id: string, body: RefundRequest, idempotencyKey: string) =>
    api.requestWithMeta<Payment>(`/payments/${encodeURIComponent(id)}/refund`, { method: 'POST', body, idempotencyKey }),
  fxRates: () => api.get<FxRates>('/payments/fx/rates'),
  fxQuote: (body: { source_currency: string; destination_currency: string; amount: string }) =>
    api.post<FxQuote>('/payments/fx/quotes', body),
  setFxRate: (currency: string, midRate: string) =>
    api.put<FxRates>(`/payments/fx/rates/${encodeURIComponent(currency)}`, { mid_rate: midRate }),
}
