import { describe, expect, it } from 'vitest'
import i18n from '@/i18n'
import { ApiError, KNOWN_ERROR_CODES, codeForStatus, describeError, errorCodeKey, extractFieldErrors, isRetryableError, parseApiError } from './errors'

const t = (key: string) => i18n.t(key, { lng: 'en' })
const tTr = (key: string) => i18n.t(key, { lng: 'tr' })

describe('parseApiError', () => {
  it('parses the standard error envelope (ARCHITECTURE §10.1)', () => {
    const err = parseApiError(422, { error: { code: 'INSUFFICIENT_FUNDS', message: 'Insufficient available balance', details: { account_id: 'x' }, correlation_id: 'corr-1' } }, 'hdr')
    expect(err).toBeInstanceOf(ApiError)
    expect(err.status).toBe(422)
    expect(err.code).toBe('INSUFFICIENT_FUNDS')
    expect(err.details).toEqual({ account_id: 'x' })
    expect(err.correlationId).toBe('corr-1')
  })

  it('falls back to the header correlation id and a status-derived code', () => {
    const err = parseApiError(503, '<html>Bad gateway</html>', 'hdr-2')
    expect(err.code).toBe('SERVICE_UNAVAILABLE')
    expect(err.correlationId).toBe('hdr-2')
  })

  it('handles framework default bodies ({"detail": ...})', () => {
    const err = parseApiError(404, { detail: 'Not found.' }, null)
    expect(err.code).toBe('NOT_FOUND')
    expect(err.message).toBe('Not found.')
  })

  it('maps statuses to codes', () => {
    expect(codeForStatus(401)).toBe('AUTHENTICATION_REQUIRED')
    expect(codeForStatus(409)).toBe('CONFLICT')
    expect(codeForStatus(428)).toBe('IDEMPOTENCY_KEY_REQUIRED')
    expect(codeForStatus(429)).toBe('RATE_LIMITED')
    expect(codeForStatus(500)).toBe('INTERNAL_ERROR')
    expect(codeForStatus(418)).toBe('UNKNOWN_ERROR')
  })
})

describe('error code → translated message', () => {
  it('has an EN and TR translation for every known code', () => {
    for (const code of KNOWN_ERROR_CODES) {
      const key = errorCodeKey(code)
      expect(key).toBe(`errors.codes.${code}`)
      expect(i18n.exists(key as string, { lng: 'en' })).toBe(true)
      expect(i18n.exists(key as string, { lng: 'tr' })).toBe(true)
    }
  })

  it('translates known codes in both languages', () => {
    const err = new ApiError({ status: 422, code: 'INSUFFICIENT_FUNDS', message: 'server text', correlationId: 'c-9' })
    expect(describeError(err, t).message).toBe('Insufficient available balance.')
    expect(describeError(err, tTr).message).toBe('Kullanılabilir bakiye yetersiz.')
    expect(describeError(err, t).correlationId).toBe('c-9')
  })

  it('uses the server message for unknown codes', () => {
    const err = new ApiError({ status: 422, code: 'SOMETHING_NEW', message: 'Server explanation' })
    expect(errorCodeKey('SOMETHING_NEW')).toBeNull()
    expect(describeError(err, t).message).toBe('Server explanation')
  })

  it('maps non-API errors to UNKNOWN_ERROR', () => {
    const d = describeError(new TypeError('boom'), t)
    expect(d.code).toBe('UNKNOWN_ERROR')
    expect(d.message).toBe('Something went wrong.')
  })

  it('extracts validation field errors', () => {
    expect(extractFieldErrors({ amount: ['Must be > 0'], currency: 'Unsupported' })).toEqual([
      { field: 'amount', message: 'Must be > 0' },
      { field: 'currency', message: 'Unsupported' },
    ])
    const err = new ApiError({ status: 400, code: 'VALIDATION_ERROR', message: 'invalid', details: { fields: { email: ['taken'] } } })
    expect(describeError(err, t).fieldErrors).toEqual([{ field: 'email', message: 'taken' }])
  })
})

describe('isRetryableError (outcome unknown → reuse idempotency key)', () => {
  it.each([
    [new ApiError({ status: 0, code: 'NETWORK_ERROR', message: '' }), true],
    [new ApiError({ status: 0, code: 'TIMEOUT', message: '' }), true],
    [new ApiError({ status: 503, code: 'SERVICE_UNAVAILABLE', message: '' }), true],
    [new ApiError({ status: 429, code: 'RATE_LIMITED', message: '' }), true],
    [new ApiError({ status: 422, code: 'INSUFFICIENT_FUNDS', message: '' }), false],
    [new ApiError({ status: 409, code: 'IDEMPOTENCY_KEY_REUSED', message: '' }), false],
    [new Error('unexpected'), true],
  ])('%o → %s', (err, expected) => {
    expect(isRetryableError(err)).toBe(expected)
  })
})
