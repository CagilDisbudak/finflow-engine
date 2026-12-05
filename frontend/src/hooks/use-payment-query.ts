/** Payment query that polls until a terminal status (TanStack refetchInterval). / Nihai duruma kadar sorgulama. */
import { useQuery } from '@tanstack/react-query'
import { paymentsApi } from '@/api/services/payments'
import { isTerminalPaymentStatus } from '@/lib/status'

export const POLL_INTERVAL_MS = 2000

export function usePaymentQuery(paymentId: string | undefined) {
  return useQuery({
    queryKey: ['payments', 'detail', paymentId],
    queryFn: () => paymentsApi.get(paymentId as string),
    enabled: !!paymentId,
    refetchInterval: (q) => (q.state.data && isTerminalPaymentStatus(q.state.data.status) ? false : POLL_INTERVAL_MS),
  })
}
