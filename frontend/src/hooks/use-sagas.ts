/** Sagas of a payment (forward + reversal), polled while the payment is in flight. / Ödemenin sagaları. */
import { useQuery } from '@tanstack/react-query'
import { sagasApi } from '@/api/services/sagas'

export function useSagasForPayment(paymentId: string | undefined, polling: boolean) {
  return useQuery({
    queryKey: ['sagas', 'payment', paymentId],
    queryFn: () => sagasApi.forPayment(paymentId as string),
    enabled: !!paymentId,
    refetchInterval: polling ? 2000 : false,
  })
}
