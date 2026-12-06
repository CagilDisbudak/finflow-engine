/** Debounced, single-use FX quote for a cross-currency transfer. / Dövizli transfer için gecikmeli kur teklifi. */
import { useQuery } from '@tanstack/react-query'
import { useCallback, useState } from 'react'
import { paymentsApi } from '@/api/services/payments'
import { useDebouncedValue } from '@/hooks/use-debounced-value'

export function useFxQuote(sourceCurrency?: string, destinationCurrency?: string, amount?: string, enabled = true) {
  const [nonce, setNonce] = useState(0)
  const debounced = useDebouncedValue(amount ?? '', 400)
  const query = useQuery({
    queryKey: ['fx', 'quote', sourceCurrency, destinationCurrency, debounced, nonce],
    queryFn: () =>
      paymentsApi.fxQuote({ source_currency: sourceCurrency!, destination_currency: destinationCurrency!, amount: debounced }),
    enabled: enabled && !!sourceCurrency && !!destinationCurrency && sourceCurrency !== destinationCurrency && !!debounced,
    staleTime: Infinity,
    gcTime: 0,
    retry: false,
  })
  // A quote belongs to the amount it was priced for; a newer amount is still being debounced.
  const current = query.data && query.data.source_amount === amount ? query.data : undefined
  const refresh = useCallback(() => setNonce((n) => n + 1), [])
  return { query, quote: current, refresh }
}
