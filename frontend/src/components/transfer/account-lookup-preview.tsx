/** Beneficiary preview from GET /accounts/lookup (no balances). / Alıcı hesap önizlemesi. */
import { AlertTriangle, ArrowLeftRight, CheckCircle2, Loader2, UserRound } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { isApiError } from '@/api/errors'
import type { AccountLookup } from '@/api/types'
import { StatusBadge } from '@/components/common/status-badge'

function lookupWarnings(lookup: AccountLookup, opts: { currency?: string; sourceId?: string; walletOnly?: boolean }): string[] {
  const w: string[] = []
  if (lookup.status !== 'ACTIVE') w.push('transfer.warnings.inactive')
  if (opts.walletOnly && lookup.account_type !== 'WALLET') w.push('transfer.warnings.notWallet')
  if (opts.sourceId && lookup.account_id === opts.sourceId) w.push('transfer.warnings.sameAccount')
  return w
}

export function AccountLookupPreview({ lookup, loading, error, currency, sourceId, walletOnly }: { lookup?: AccountLookup; loading: boolean; error: unknown; currency?: string; sourceId?: string; walletOnly?: boolean }) {
  const { t } = useTranslation()
  if (loading)
    return (
      <p className="flex items-center gap-2 text-xs text-muted-foreground" aria-live="polite">
        <Loader2 className="size-3.5 animate-spin" /> {t('transfer.lookingUp')}
      </p>
    )
  if (error)
    return (
      <p className="flex items-center gap-2 text-xs text-destructive" role="alert">
        <AlertTriangle className="size-3.5" /> {isApiError(error) && error.code === 'NOT_FOUND' ? t('transfer.lookupNotFound') : t('transfer.lookupFailed')}
      </p>
    )
  if (!lookup) return null
  const warnings = lookupWarnings(lookup, { currency, sourceId, walletOnly })
  const converts = !!currency && lookup.currency !== currency
  return (
    <div className="rounded-lg border bg-muted/30 p-3 text-sm" aria-live="polite">
      <div className="flex items-center gap-3">
        <span className="flex size-9 items-center justify-center rounded-full bg-primary/10 font-semibold text-primary">{lookup.holder_initials || <UserRound className="size-4" />}</span>
        <div className="min-w-0 flex-1">
          <p className="font-medium">{t('transfer.beneficiary', { initials: lookup.holder_initials })}</p>
          <p className="text-xs text-muted-foreground">
            {t(`accountType.${lookup.account_type}`)} · {lookup.currency}
          </p>
        </div>
        <StatusBadge kind="account" value={lookup.status} />
      </div>
      {converts ? (
        <p className="mt-2 flex items-center gap-1.5 text-xs text-teal-700 dark:text-teal-300">
          <ArrowLeftRight className="size-3.5" /> {t('transfer.warnings.currency')}
        </p>
      ) : null}
      {warnings.length === 0 ? (
        <p className="mt-2 flex items-center gap-1.5 text-xs text-emerald-700 dark:text-emerald-400">
          <CheckCircle2 className="size-3.5" /> {t('transfer.lookupOk')}
        </p>
      ) : (
        <ul className="mt-2 space-y-1">
          {warnings.map((w) => (
            <li key={w} className="flex items-center gap-1.5 text-xs text-amber-700 dark:text-amber-400">
              <AlertTriangle className="size-3.5" /> {t(w)}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
