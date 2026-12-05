/**
 * Mutation wrapper for money-moving POSTs with Idempotency-Key reuse on unknown outcomes.
 * Para hareketi yapan POST'lar için Idempotency-Key yeniden kullanımlı mutation sarmalayıcısı.
 */
import { useMutation } from '@tanstack/react-query'
import { useCallback, useState } from 'react'
import { toast } from 'sonner'
import type { ApiResponse } from '@/api/client'
import { isRetryableError } from '@/api/errors'
import i18n from '@/i18n'
import { IdempotencyKeyManager } from '@/lib/idempotency'
import { toastError } from '@/lib/toast'

export interface IdempotencyInfo {
  key: string | null
  attempt: number
  reused: boolean
  /** Last attempt had an unknown outcome – resubmitting the same data reuses the key. */
  pendingRetry: boolean
  replayed: boolean
}

const INITIAL: IdempotencyInfo = { key: null, attempt: 0, reused: false, pendingRetry: false, replayed: false }

export function useIdempotentSubmit<TPayload, TResult>(
  submit: (payload: TPayload, idempotencyKey: string) => Promise<ApiResponse<TResult>>,
  options: { onSuccess?: (result: ApiResponse<TResult>, payload: TPayload) => void } = {},
) {
  const [manager] = useState(() => new IdempotencyKeyManager())
  const [info, setInfo] = useState<IdempotencyInfo>(INITIAL)

  const mutation = useMutation({
    meta: { skipGlobalError: true },
    mutationFn: async (payload: TPayload) => {
      const acquired = manager.acquire(payload)
      setInfo({ key: acquired.key, attempt: acquired.attempt, reused: acquired.reused, pendingRetry: false, replayed: false })
      if (acquired.reused) toast.info(i18n.t('idempotency.retryingSafely'), { description: acquired.key })
      try {
        const res = await submit(payload, acquired.key)
        manager.settle('success')
        setInfo((i) => ({ ...i, pendingRetry: false, replayed: res.replayed }))
        return res
      } catch (err) {
        const retryable = isRetryableError(err)
        manager.settle(retryable ? 'retryable-failure' : 'final-failure')
        setInfo((i) => ({ ...i, pendingRetry: retryable }))
        throw err
      }
    },
    onSuccess: (res, payload) => options.onSuccess?.(res, payload),
    onError: (err) => {
      toastError(err, isRetryableError(err) ? i18n.t('idempotency.outcomeUnknown') : undefined)
    },
  })

  const wouldReuse = useCallback((payload: TPayload) => manager.wouldReuse(payload), [manager])
  const resetKey = useCallback(() => {
    manager.reset()
    setInfo(INITIAL)
  }, [manager])

  return { mutation, info, wouldReuse, resetKey }
}
