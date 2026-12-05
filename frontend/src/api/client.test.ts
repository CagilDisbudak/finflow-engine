import { describe, expect, it, vi } from 'vitest'
import { buildUrl, createApiClient } from './client'
import { ApiError } from './errors'
import { createTokenStore } from './tokens'

function memoryStorage(): Storage {
  const m = new Map<string, string>()
  return {
    get length() {
      return m.size
    },
    clear: () => m.clear(),
    getItem: (k) => m.get(k) ?? null,
    key: (i) => [...m.keys()][i] ?? null,
    removeItem: (k) => void m.delete(k),
    setItem: (k, v) => void m.set(k, v),
  }
}

function json(status: number, body: unknown, headers: Record<string, string> = {}) {
  return new Response(body === undefined ? null : JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json', ...headers } })
}

const delay = (ms: number) => new Promise((r) => setTimeout(r, ms))

function setup(opts: { refreshFails?: boolean; alwaysExpired?: boolean } = {}) {
  const tokens = createTokenStore(memoryStorage())
  tokens.setAccess('old-access')
  tokens.setRefresh('refresh-1')
  const onSessionExpired = vi.fn()
  let refreshCalls = 0
  const seen: Array<{ url: string; headers: Headers; body?: string }> = []
  const fetchFn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const headers = new Headers(init?.headers)
    seen.push({ url, headers, body: init?.body as string | undefined })
    if (url.endsWith('/auth/refresh')) {
      refreshCalls += 1
      await delay(15)
      if (opts.refreshFails) return json(401, { error: { code: 'TOKEN_INVALID', message: 'blacklisted' } })
      return json(200, { tokens: { access: 'new-access', refresh: 'refresh-2', token_type: 'Bearer', expires_in: 900 } })
    }
    if (opts.alwaysExpired || headers.get('Authorization') === 'Bearer old-access') {
      return json(401, { error: { code: 'TOKEN_EXPIRED', message: 'expired', correlation_id: 'c-exp' } })
    }
    return json(200, { ok: true, url }, { 'X-Correlation-ID': headers.get('X-Correlation-ID') ?? '' })
  })
  let n = 0
  const client = createApiClient({ baseUrl: '/api/v1', fetchFn: fetchFn as unknown as typeof fetch, tokens, onSessionExpired, generateId: () => `cid-${++n}` })
  return { client, tokens, fetchFn, onSessionExpired, seen, refreshCalls: () => refreshCalls }
}

describe('buildUrl', () => {
  it('skips empty query values', () => {
    expect(buildUrl('/api/v1/', '/payments', { page: 1, status: '', search: undefined, ordering: '-created_at' })).toBe('/api/v1/payments?page=1&ordering=-created_at')
  })
})

describe('token refresh (single-flight)', () => {
  it('collapses concurrent TOKEN_EXPIRED failures into ONE refresh and retries each request once', async () => {
    const { client, tokens, refreshCalls, fetchFn } = setup()
    const results = await Promise.all([client.get<{ url: string }>('/a'), client.get<{ url: string }>('/b'), client.get<{ url: string }>('/c')])
    expect(results.map((r) => r.url)).toEqual(['/api/v1/a', '/api/v1/b', '/api/v1/c'])
    expect(refreshCalls()).toBe(1)
    expect(tokens.getAccess()).toBe('new-access')
    expect(tokens.getRefresh()).toBe('refresh-2') // rotation persisted
    // 3 failed + 1 refresh + 3 retries
    expect(fetchFn).toHaveBeenCalledTimes(7)
  })

  it('retries only once – a second TOKEN_EXPIRED surfaces as an error', async () => {
    const { client, refreshCalls } = setup({ alwaysExpired: true })
    await expect(client.get('/a')).rejects.toMatchObject({ code: 'TOKEN_EXPIRED', status: 401 })
    expect(refreshCalls()).toBe(1)
  })

  it('ends the session when the refresh token is rejected', async () => {
    const { client, tokens, onSessionExpired } = setup({ refreshFails: true })
    const err = await client.get('/a').catch((e: unknown) => e)
    expect(err).toBeInstanceOf(ApiError)
    expect((err as ApiError).code).toBe('SESSION_EXPIRED')
    expect(onSessionExpired).toHaveBeenCalledTimes(1)
    expect(tokens.getAccess()).toBeNull()
    expect(tokens.getRefresh()).toBeNull()
  })

  it('refreshes proactively after a reload (refresh token present, no access token)', async () => {
    const { client, tokens, refreshCalls } = setup()
    tokens.setAccess(null)
    await client.get('/a')
    expect(refreshCalls()).toBe(1)
  })

  it('does not refresh for other 401 codes', async () => {
    const tokens = createTokenStore(memoryStorage())
    tokens.setAccess('x')
    tokens.setRefresh('r')
    const fetchFn = vi.fn(async () => json(401, { error: { code: 'TOKEN_INVALID', message: 'bad' } }))
    const client = createApiClient({ baseUrl: '/api/v1', fetchFn: fetchFn as unknown as typeof fetch, tokens })
    await expect(client.get('/a')).rejects.toMatchObject({ code: 'TOKEN_INVALID' })
    expect(fetchFn).toHaveBeenCalledTimes(1)
  })
})

describe('request headers & errors', () => {
  it('sends Bearer token, X-Correlation-ID and Idempotency-Key', async () => {
    const { client, tokens, seen } = setup()
    tokens.setAccess('new-access')
    const res = await client.requestWithMeta('/payments/transfers', { method: 'POST', body: { amount: '1.00' }, idempotencyKey: 'idem-123' })
    const req = seen.at(-1)
    expect(req?.headers.get('Authorization')).toBe('Bearer new-access')
    expect(req?.headers.get('Idempotency-Key')).toBe('idem-123')
    expect(req?.headers.get('X-Correlation-ID')).toMatch(/^cid-/)
    expect(req?.body).toBe('{"amount":"1.00"}') // amount stays a string
    expect(res.correlationId).toBe(req?.headers.get('X-Correlation-ID'))
  })

  it('maps network failures to NETWORK_ERROR with the request correlation id', async () => {
    const tokens = createTokenStore(memoryStorage())
    const fetchFn = vi.fn(async () => {
      throw new TypeError('Failed to fetch')
    })
    const client = createApiClient({ baseUrl: '/api/v1', fetchFn: fetchFn as unknown as typeof fetch, tokens, generateId: () => 'cid-net' })
    await expect(client.get('/x', undefined, { auth: false })).rejects.toMatchObject({ code: 'NETWORK_ERROR', correlationId: 'cid-net' })
  })

  it('reads the Idempotent-Replayed header', async () => {
    const tokens = createTokenStore(memoryStorage())
    const fetchFn = vi.fn(async () => json(202, { id: 'p1' }, { 'Idempotent-Replayed': 'true' }))
    const client = createApiClient({ baseUrl: '/api/v1', fetchFn: fetchFn as unknown as typeof fetch, tokens })
    const res = await client.requestWithMeta('/payments/transfers', { method: 'POST', body: {}, idempotencyKey: 'k-12345678', auth: false })
    expect(res.replayed).toBe(true)
    expect(res.status).toBe(202)
  })
})
