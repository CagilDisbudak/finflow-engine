/**
 * API error model and error-code → translation mapping.
 * API hata modeli ve hata kodu → çeviri anahtarı eşlemesi.
 *
 * Every FinFlow service returns
 *   {"error": {"code", "message", "details", "correlation_id"}}
 * (ARCHITECTURE.md §10.1). Client-side failures (network, timeout) get synthetic codes.
 */

/** Error codes defined by the API contract plus client-side codes. */
export const KNOWN_ERROR_CODES = [
  'VALIDATION_ERROR',
  'AUTHENTICATION_REQUIRED',
  'TOKEN_INVALID',
  'TOKEN_EXPIRED',
  'INVALID_CREDENTIALS',
  'PERMISSION_DENIED',
  'ACCOUNT_LOCKED',
  'NOT_FOUND',
  'IDEMPOTENCY_KEY_REUSED',
  'INVALID_STATE_TRANSITION',
  'PAYMENT_NOT_CANCELLABLE',
  'CONFLICT',
  'CURRENCY_MISMATCH',
  'FX_QUOTE_REQUIRED',
  'FX_QUOTE_INVALID',
  'FX_QUOTE_EXPIRED',
  'ACCOUNT_NOT_ACTIVE',
  'INSUFFICIENT_FUNDS',
  'BUSINESS_RULE_VIOLATION',
  'REFUND_EXCEEDS_ORIGINAL',
  'IDEMPOTENCY_KEY_REQUIRED',
  'RATE_LIMITED',
  'SERVICE_UNAVAILABLE',
  'CIRCUIT_OPEN',
  'INTERNAL_ERROR',
  // client-side / istemci tarafı
  'NETWORK_ERROR',
  'TIMEOUT',
  'SESSION_EXPIRED',
  'UNKNOWN_ERROR',
] as const

export type KnownErrorCode = (typeof KNOWN_ERROR_CODES)[number]

const KNOWN_SET: ReadonlySet<string> = new Set(KNOWN_ERROR_CODES)

export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly details: Record<string, unknown>
  readonly correlationId: string | null

  constructor(init: {
    status: number
    code: string
    message: string
    details?: Record<string, unknown>
    correlationId?: string | null
  }) {
    super(init.message)
    this.name = 'ApiError'
    this.status = init.status
    this.code = init.code
    this.details = init.details ?? {}
    this.correlationId = init.correlationId ?? null
  }
}

export function isApiError(err: unknown): err is ApiError {
  return err instanceof ApiError
}

/** Fallback code when the body carries no error envelope (e.g. proxy-generated 502). */
export function codeForStatus(status: number): KnownErrorCode {
  if (status === 400) return 'VALIDATION_ERROR'
  if (status === 401) return 'AUTHENTICATION_REQUIRED'
  if (status === 403) return 'PERMISSION_DENIED'
  if (status === 404) return 'NOT_FOUND'
  if (status === 409) return 'CONFLICT'
  if (status === 422) return 'BUSINESS_RULE_VIOLATION'
  if (status === 428) return 'IDEMPOTENCY_KEY_REQUIRED'
  if (status === 429) return 'RATE_LIMITED'
  if (status === 502 || status === 503 || status === 504) return 'SERVICE_UNAVAILABLE'
  if (status >= 500) return 'INTERNAL_ERROR'
  return 'UNKNOWN_ERROR'
}

function isRecord(v: unknown): v is Record<string, unknown> {
  return typeof v === 'object' && v !== null && !Array.isArray(v)
}

/**
 * Builds an ApiError from an HTTP status, a parsed body (any shape) and the response
 * correlation header. Tolerates non-standard bodies.
 */
export function parseApiError(status: number, body: unknown, headerCorrelationId: string | null): ApiError {
  if (isRecord(body) && isRecord(body.error)) {
    const e = body.error
    const code = typeof e.code === 'string' && e.code ? e.code : codeForStatus(status)
    return new ApiError({
      status,
      code,
      message: typeof e.message === 'string' ? e.message : code,
      details: isRecord(e.details) ? e.details : {},
      correlationId: typeof e.correlation_id === 'string' ? e.correlation_id : headerCorrelationId,
    })
  }
  // DRF/FastAPI default shapes ({"detail": "..."}) – still map to a code.
  const message = isRecord(body) && typeof body.detail === 'string' ? body.detail : `HTTP ${status}`
  return new ApiError({ status, code: codeForStatus(status), message, correlationId: headerCorrelationId })
}

export function networkError(correlationId: string | null, cause?: unknown): ApiError {
  const err = new ApiError({
    status: 0,
    code: 'NETWORK_ERROR',
    message: cause instanceof Error ? cause.message : 'Network error',
    correlationId,
  })
  return err
}

export function timeoutError(correlationId: string | null): ApiError {
  return new ApiError({ status: 0, code: 'TIMEOUT', message: 'Request timed out', correlationId })
}

/**
 * True when the outcome of a request is unknown or it was not processed, i.e. it is safe
 * (and sensible) to retry the *same* submission with the *same* Idempotency-Key.
 * Sonucu bilinmeyen istekler: aynı Idempotency-Key ile güvenle yeniden denenebilir.
 */
export function isRetryableError(err: unknown): boolean {
  if (!isApiError(err)) return true // unexpected client exception: outcome unknown
  if (err.code === 'NETWORK_ERROR' || err.code === 'TIMEOUT') return true
  if (err.status === 429) return true
  return err.status >= 500
}

/** i18n key for an error code; unknown codes map to null. */
export function errorCodeKey(code: string): string | null {
  return KNOWN_SET.has(code) ? `errors.codes.${code}` : null
}

/** Accepts i18next's TFunction (single-argument form). */
type Translate = (key: string) => string

export interface DescribedError {
  code: string
  message: string
  correlationId: string | null
  fieldErrors: Array<{ field: string; message: string }>
}

/** Flattens VALIDATION_ERROR details ({field: [msg]} or {field: msg}) into a list. */
export function extractFieldErrors(details: Record<string, unknown>): Array<{ field: string; message: string }> {
  const out: Array<{ field: string; message: string }> = []
  const source = isRecord(details.fields) ? details.fields : details
  for (const [field, value] of Object.entries(source)) {
    if (Array.isArray(value)) {
      for (const v of value) if (typeof v === 'string') out.push({ field, message: v })
    } else if (typeof value === 'string') {
      out.push({ field, message: value })
    }
  }
  return out
}

/**
 * Converts any thrown value into a translated, user-facing description.
 * Her hatayı çevrilmiş, kullanıcıya gösterilebilir bir açıklamaya dönüştürür.
 */
export function describeError(err: unknown, t: Translate): DescribedError {
  if (isApiError(err)) {
    const key = errorCodeKey(err.code)
    const message = key ? t(key) : err.message || t('errors.codes.UNKNOWN_ERROR')
    return {
      code: err.code,
      message,
      correlationId: err.correlationId,
      fieldErrors: err.code === 'VALIDATION_ERROR' ? extractFieldErrors(err.details) : [],
    }
  }
  return {
    code: 'UNKNOWN_ERROR',
    message: t('errors.codes.UNKNOWN_ERROR'),
    correlationId: null,
    fieldErrors: [],
  }
}
