/** Date/number formatting helpers (display only). / Tarih ve sayı biçimlendirme (yalnızca gösterim). */
import { intlLocale } from './money'

export function formatDateTime(iso: string | null | undefined, language = 'en', withSeconds = false): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return new Intl.DateTimeFormat(intlLocale(language), {
    dateStyle: 'medium',
    timeStyle: withSeconds ? 'medium' : 'short',
  }).format(d)
}

export function formatDate(iso: string | null | undefined, language = 'en'): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return new Intl.DateTimeFormat(intlLocale(language), { dateStyle: 'medium' }).format(d)
}

export function formatTime(iso: string | null | undefined, language = 'en'): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return new Intl.DateTimeFormat(intlLocale(language), {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    fractionalSecondDigits: 3,
  }).format(d)
}

export function formatRelative(iso: string | null | undefined, language = 'en', now = Date.now()): string {
  if (!iso) return '—'
  const t = new Date(iso).getTime()
  if (Number.isNaN(t)) return iso
  const diffSec = Math.round((t - now) / 1000)
  const rtf = new Intl.RelativeTimeFormat(intlLocale(language), { numeric: 'auto' })
  const abs = Math.abs(diffSec)
  if (abs < 60) return rtf.format(diffSec, 'second')
  if (abs < 3600) return rtf.format(Math.round(diffSec / 60), 'minute')
  if (abs < 86400) return rtf.format(Math.round(diffSec / 3600), 'hour')
  return rtf.format(Math.round(diffSec / 86400), 'day')
}

export function formatNumber(value: number | null | undefined, language = 'en', maxFractionDigits = 2): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—'
  return new Intl.NumberFormat(intlLocale(language), { maximumFractionDigits: maxFractionDigits }).format(value)
}

export function formatPercent(ratio: number | null | undefined, language = 'en'): string {
  if (ratio === null || ratio === undefined || Number.isNaN(ratio)) return '—'
  return new Intl.NumberFormat(intlLocale(language), { style: 'percent', maximumFractionDigits: 2 }).format(ratio)
}

/** Milliseconds → "840 ms" / "1.2 s" / "2 min 3 s" (unit names localised by Intl). */
export function formatDuration(ms: number | null | undefined, language = 'en'): string {
  if (ms === null || ms === undefined || Number.isNaN(ms)) return '—'
  const unit = (v: number, u: 'millisecond' | 'second' | 'minute', d = 0) =>
    new Intl.NumberFormat(intlLocale(language), { style: 'unit', unit: u, unitDisplay: 'short', maximumFractionDigits: d }).format(v)
  if (ms < 1000) return unit(ms, 'millisecond', 1)
  if (ms < 60_000) return unit(ms / 1000, 'second', 2)
  const min = Math.floor(ms / 60_000)
  const sec = Math.round((ms % 60_000) / 1000)
  return `${unit(min, 'minute')} ${unit(sec, 'second')}`
}

export function durationBetween(start: string | null | undefined, end: string | null | undefined): number | null {
  if (!start || !end) return null
  const a = new Date(start).getTime()
  const b = new Date(end).getTime()
  if (Number.isNaN(a) || Number.isNaN(b)) return null
  return Math.max(0, b - a)
}

/** `<input type="date">` value (local day) → ISO start/end of that day in UTC. */
export function dayStartIso(day: string | undefined): string | undefined {
  if (!day) return undefined
  const d = new Date(`${day}T00:00:00`)
  return Number.isNaN(d.getTime()) ? undefined : d.toISOString()
}

export function dayEndIso(day: string | undefined): string | undefined {
  if (!day) return undefined
  const d = new Date(`${day}T23:59:59.999`)
  return Number.isNaN(d.getTime()) ? undefined : d.toISOString()
}

/** `<input type="datetime-local">` value → ISO-8601 UTC. */
export function localDateTimeToIso(value: string | undefined): string | null {
  if (!value) return null
  const d = new Date(value)
  return Number.isNaN(d.getTime()) ? null : d.toISOString()
}

export function shortId(id: string | null | undefined, size = 8): string {
  if (!id) return '—'
  return id.length > size ? `${id.slice(0, size)}…` : id
}

/** Masks all but the last 4 characters of an account number. */
export function maskAccountNumber(value: string | null | undefined): string {
  if (!value) return '—'
  const compact = value.replace(/\s+/g, '')
  return `•••• ${compact.slice(-4)}`
}
