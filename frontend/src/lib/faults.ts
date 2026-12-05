/** Fault catalog helpers for the failure-simulation UI. / Hata simülasyonu katalog yardımcıları. */

/** Fallbacks from ARCHITECTURE.md §11 when `known_faults` does not enumerate them. */
const DEFAULT_SERVICES = ['gateway', 'identity', 'account', 'payment', 'orchestrator', 'ledger', 'fraud', 'notification', 'reporting']
const DEFAULT_FAULTS = ['crash_after_commit', 'delay_ms', 'unavailable', 'fail_capture', 'fail_publish', 'outbox_delay_ms', 'duplicate_publish', 'fail_processing', 'force_fraud_decision']

/** Interprets `known_faults` as service → faults[] or fault → description. */
export function faultCatalog(known: Record<string, unknown> | undefined): { services: string[]; faultsFor: (service: string) => string[] } {
  const entries = Object.entries(known ?? {})
  const byService = entries.filter(([, v]) => Array.isArray(v)) as Array<[string, unknown[]]>
  if (byService.length > 0) {
    const map = new Map(byService.map(([k, v]) => [k, v.map(String)]))
    return { services: [...map.keys()], faultsFor: (s) => map.get(s) ?? DEFAULT_FAULTS }
  }
  const faultKeys = entries.filter(([, v]) => typeof v === 'string' || (typeof v === 'object' && v !== null)).map(([k]) => k)
  return { services: DEFAULT_SERVICES, faultsFor: () => (faultKeys.length > 0 ? faultKeys : DEFAULT_FAULTS) }
}
