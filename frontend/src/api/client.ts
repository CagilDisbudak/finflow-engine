/**
 * Typed HTTP client for the FinFlow gateway.
 * FinFlow gateway'i için tipli HTTP istemcisi.
 *
 * Responsibilities / Sorumluluklar:
 *  - base URL `/api/v1` (Vite proxy in dev, nginx proxy in Docker)
 *  - Bearer access token, `X-Correlation-ID` per request, optional `Idempotency-Key`
 *  - on `401 TOKEN_EXPIRED`: single-flight refresh via `/auth/refresh`, then ONE retry
 *  - standard error body parsing → `ApiError`
 *  - timeouts (AbortController) and blob downloads (CSV/PDF)
 */
import type { QueryParams, Tokens } from './types'
import { ApiError, isApiError, networkError, parseApiError, timeoutError } from './errors'
import { singleFlight } from './single-flight'
import { type TokenStore, tokenStore as defaultTokenStore } from './tokens'

export type HttpMethod = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'

export interface RequestOptions {
  method?: HttpMethod
  query?: QueryParams
  body?: unknown
  /** Sent as the `Idempotency-Key` header (money-moving POSTs). */
  idempotencyKey?: string
  /** Default 20 s. */
  timeoutMs?: number
  /** Attach the bearer token (default true). */
  auth?: boolean
  signal?: AbortSignal
}

export interface ApiResponse<T> {
  data: T
  status: number
  headers: Headers
  correlationId: string | null
  /** `Idempotent-Replayed: true` – the server returned a stored response. */
  replayed: boolean
}

export interface DownloadResult {
  blob: Blob
  filename: string
  correlationId: string | null
}

export interface ApiClientConfig {
  baseUrl: string
  fetchFn?: typeof fetch
  tokens?: TokenStore
  generateId?: () => string
  getLanguage?: () => string
  /** Called when the refresh token is rejected – the session is over. */
  onSessionExpired?: () => void
  defaultTimeoutMs?: number
}

export const DEFAULT_TIMEOUT_MS = 20_000

export function buildUrl(baseUrl: string, path: string, query?: QueryParams): string {
  const base = baseUrl.replace(/\/+$/, '')
  const p = path.startsWith('/') ? path : `/${path}`
  const params = new URLSearchParams()
  if (query) {
    for (const [k, v] of Object.entries(query)) {
      if (v === undefined || v === null || v === '') continue
      params.append(k, String(v))
    }
  }
  const qs = params.toString()
  return `${base}${p}${qs ? `?${qs}` : ''}`
}

function filenameFromDisposition(header: string | null, fallback: string): string {
  if (!header) return fallback
  const star = /filename\*=(?:UTF-8'')?([^;]+)/i.exec(header)
  if (star?.[1]) {
    try {
      return decodeURIComponent(star[1].trim().replace(/^"|"$/g, ''))
    } catch {
      /* fall through */
    }
  }
  const plain = /filename="?([^";]+)"?/i.exec(header)
  return plain?.[1]?.trim() || fallback
}

async function readBody(res: Response): Promise<unknown> {
  if (res.status === 204 || res.status === 205) return undefined
  const text = await res.text()
  if (!text) return undefined
  const type = res.headers.get('content-type') ?? ''
  if (type.includes('json') || /^[[{]/.test(text.trim())) {
    try {
      return JSON.parse(text) as unknown
    } catch {
      return text
    }
  }
  return text
}

export function createApiClient(config: ApiClientConfig) {
  const fetchFn: typeof fetch = config.fetchFn ?? ((...args) => globalThis.fetch(...args))
  const tokens = config.tokens ?? defaultTokenStore
  const genId = config.generateId ?? (() => crypto.randomUUID())
  const defaultTimeout = config.defaultTimeoutMs ?? DEFAULT_TIMEOUT_MS

  /** Low-level fetch with correlation id, auth header and timeout. Throws ApiError on transport failures. */
  async function send(path: string, opts: RequestOptions, accept: string): Promise<{ res: Response; correlationId: string }> {
    const correlationId = genId()
    const headers = new Headers({ Accept: accept, 'X-Correlation-ID': correlationId })
    const lang = config.getLanguage?.()
    if (lang) headers.set('Accept-Language', lang)
    if (opts.body !== undefined) headers.set('Content-Type', 'application/json')
    if (opts.idempotencyKey) headers.set('Idempotency-Key', opts.idempotencyKey)
    if (opts.auth !== false) {
      const access = tokens.getAccess()
      if (access) headers.set('Authorization', `Bearer ${access}`)
    }

    const controller = new AbortController()
    let timedOut = false
    const timer = setTimeout(() => {
      timedOut = true
      controller.abort()
    }, opts.timeoutMs ?? defaultTimeout)
    const onExternalAbort = () => controller.abort()
    opts.signal?.addEventListener('abort', onExternalAbort, { once: true })

    try {
      const res = await fetchFn(buildUrl(config.baseUrl, path, opts.query), {
        method: opts.method ?? 'GET',
        headers,
        body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
        signal: controller.signal,
        credentials: 'same-origin',
      })
      return { res, correlationId: res.headers.get('X-Correlation-ID') ?? correlationId }
    } catch (err) {
      if (timedOut) throw timeoutError(correlationId)
      if (opts.signal?.aborted) throw err // caller cancelled (e.g. TanStack Query) – propagate as-is
      throw networkError(correlationId, err)
    } finally {
      clearTimeout(timer)
      opts.signal?.removeEventListener('abort', onExternalAbort)
    }
  }

  /**
   * POST /auth/refresh – rotation: the old refresh token is blacklisted, so concurrent refreshes
   * MUST be collapsed into one (single-flight).
   */
  const refreshOnce = singleFlight(async (): Promise<Tokens> => {
    const refresh = tokens.getRefresh()
    if (!refresh) {
      tokens.clear()
      config.onSessionExpired?.()
      throw new ApiError({ status: 401, code: 'SESSION_EXPIRED', message: 'No refresh token' })
    }
    const { res, correlationId } = await send('/auth/refresh', { method: 'POST', body: { refresh }, auth: false }, 'application/json')
    const body = await readBody(res)
    if (!res.ok) {
      const err = parseApiError(res.status, body, correlationId)
      // Transient upstream failure: keep the refresh token so the user can retry.
      if (err.status >= 500 || err.status === 429) throw err
      tokens.clear()
      config.onSessionExpired?.()
      throw new ApiError({ status: 401, code: 'SESSION_EXPIRED', message: err.message, correlationId })
    }
    const data = body as { tokens?: Tokens }
    if (!data?.tokens?.access) {
      throw new ApiError({ status: res.status, code: 'UNKNOWN_ERROR', message: 'Malformed refresh response', correlationId })
    }
    tokens.setAccess(data.tokens.access)
    tokens.setRefresh(data.tokens.refresh)
    return data.tokens
  })

  /** Sends a request; on 401 TOKEN_EXPIRED refreshes once (shared) and retries exactly once. */
  async function execute(path: string, opts: RequestOptions, accept: string): Promise<{ res: Response; correlationId: string }> {
    const wantsAuth = opts.auth !== false
    // After a reload the access token is gone but a refresh token may exist.
    if (wantsAuth && !tokens.getAccess() && tokens.getRefresh()) {
      await refreshOnce()
    }
    let attempt = await send(path, opts, accept)
    if (wantsAuth && attempt.res.status === 401) {
      const body = await readBody(attempt.res.clone())
      const err = parseApiError(401, body, attempt.correlationId)
      if (err.code === 'TOKEN_EXPIRED') {
        await refreshOnce()
        attempt = await send(path, opts, accept) // single retry / tek tekrar
      }
    }
    return attempt
  }

  async function requestWithMeta<T>(path: string, opts: RequestOptions = {}): Promise<ApiResponse<T>> {
    const { res, correlationId } = await execute(path, opts, 'application/json')
    const body = await readBody(res)
    if (!res.ok) throw parseApiError(res.status, body, correlationId)
    return {
      data: body as T,
      status: res.status,
      headers: res.headers,
      correlationId,
      replayed: res.headers.get('Idempotent-Replayed') === 'true',
    }
  }

  async function request<T>(path: string, opts: RequestOptions = {}): Promise<T> {
    return (await requestWithMeta<T>(path, opts)).data
  }

  /** Downloads a file (CSV/PDF) as a Blob, preserving auth/refresh/error semantics. */
  async function download(path: string, query: QueryParams, fallbackFilename: string): Promise<DownloadResult> {
    const { res, correlationId } = await execute(path, { query, timeoutMs: 60_000 }, '*/*')
    if (!res.ok) throw parseApiError(res.status, await readBody(res), correlationId)
    const blob = await res.blob()
    return {
      blob,
      filename: filenameFromDisposition(res.headers.get('Content-Disposition'), fallbackFilename),
      correlationId,
    }
  }

  return {
    request,
    requestWithMeta,
    download,
    refresh: refreshOnce,
    get: <T>(path: string, query?: QueryParams, opts?: Omit<RequestOptions, 'query' | 'method'>) =>
      request<T>(path, { ...opts, query, method: 'GET' }),
    post: <T>(path: string, body?: unknown, opts?: Omit<RequestOptions, 'body' | 'method'>) =>
      request<T>(path, { ...opts, body: body ?? {}, method: 'POST' }),
    put: <T>(path: string, body?: unknown, opts?: Omit<RequestOptions, 'body' | 'method'>) =>
      request<T>(path, { ...opts, body: body ?? {}, method: 'PUT' }),
    patch: <T>(path: string, body?: unknown, opts?: Omit<RequestOptions, 'body' | 'method'>) =>
      request<T>(path, { ...opts, body: body ?? {}, method: 'PATCH' }),
    del: <T>(path: string, query?: QueryParams, opts?: Omit<RequestOptions, 'query' | 'method'>) =>
      request<T>(path, { ...opts, query, method: 'DELETE' }),
  }
}

export type ApiClient = ReturnType<typeof createApiClient>

/* ---------------------------------------------------------------- singleton */

type Listener = () => void
const sessionExpiredListeners = new Set<Listener>()

/** Subscribe to "refresh token rejected" (used by AuthProvider to log out). */
export function onSessionExpired(listener: Listener): () => void {
  sessionExpiredListeners.add(listener)
  return () => sessionExpiredListeners.delete(listener)
}

export const API_BASE_URL: string = (import.meta.env.VITE_API_BASE_URL as string | undefined) || '/api/v1'

export const api = createApiClient({
  baseUrl: API_BASE_URL,
  tokens: defaultTokenStore,
  getLanguage: () => (typeof document !== 'undefined' ? document.documentElement.lang || 'en' : 'en'),
  onSessionExpired: () => sessionExpiredListeners.forEach((l) => l()),
})

export { isApiError }
