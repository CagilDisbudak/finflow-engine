import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import type { ApiResponse } from '@/api/client'
import { ApiError } from '@/api/errors'
import { useIdempotentSubmit } from './use-idempotent-submit'

vi.mock('sonner', () => ({ toast: Object.assign(vi.fn(), { info: vi.fn(), error: vi.fn(), success: vi.fn() }) }))

function wrapper({ children }: { children: ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { mutations: { retry: false } } })
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>
}

const ok = <T,>(data: T): ApiResponse<T> => ({ data, status: 202, headers: new Headers(), correlationId: 'c', replayed: false })

describe('useIdempotentSubmit', () => {
  it('sends the same Idempotency-Key when the user retries after a network error', async () => {
    const keys: string[] = []
    let calls = 0
    const submit = vi.fn(async (_payload: { amount: string }, key: string) => {
      keys.push(key)
      calls += 1
      if (calls === 1) throw new ApiError({ status: 0, code: 'NETWORK_ERROR', message: 'offline' })
      return ok({ id: 'p1' })
    })
    const { result } = renderHook(() => useIdempotentSubmit(submit), { wrapper })

    await act(async () => {
      await result.current.mutation.mutateAsync({ amount: '10.00' }).catch(() => undefined)
    })
    await waitFor(() => expect(result.current.info.pendingRetry).toBe(true))

    await act(async () => {
      await result.current.mutation.mutateAsync({ amount: '10.00' })
    })
    expect(keys).toHaveLength(2)
    expect(keys[0]).toBe(keys[1])
    await waitFor(() => expect(result.current.info.reused).toBe(true))
    expect(result.current.info.attempt).toBe(2)
  })

  it('uses a new key after a business error (422)', async () => {
    const keys: string[] = []
    const submit = vi.fn(async (_p: { amount: string }, key: string) => {
      keys.push(key)
      throw new ApiError({ status: 422, code: 'INSUFFICIENT_FUNDS', message: 'nope' })
    })
    const { result } = renderHook(() => useIdempotentSubmit(submit), { wrapper })
    await act(async () => {
      await result.current.mutation.mutateAsync({ amount: '10.00' }).catch(() => undefined)
    })
    await act(async () => {
      await result.current.mutation.mutateAsync({ amount: '10.00' }).catch(() => undefined)
    })
    expect(keys[0]).not.toBe(keys[1])
  })
})
