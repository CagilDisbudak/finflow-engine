/** TanStack Query client with FinFlow defaults. / Varsayılan ayarlarla TanStack Query istemcisi. */
import { MutationCache, QueryClient } from '@tanstack/react-query'
import { isApiError } from '@/api/errors'
import { toastError } from './toast'

declare module '@tanstack/react-query' {
  interface Register {
    mutationMeta: { skipGlobalError?: boolean }
  }
}

export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 15_000,
        refetchOnWindowFocus: false,
        // Never retry client errors (4xx); retry transient failures twice.
        retry: (failureCount, error) => {
          if (isApiError(error) && error.status >= 400 && error.status < 500 && error.status !== 429) return false
          return failureCount < 2
        },
      },
      mutations: { retry: false },
    },
    mutationCache: new MutationCache({
      onError: (error, _vars, _ctx, mutation) => {
        if (mutation.meta?.skipGlobalError) return
        toastError(error)
      },
    }),
  })
}
