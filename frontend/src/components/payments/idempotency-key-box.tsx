import { KeyRound, RotateCcw, ShieldCheck } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { CopyButton } from '@/components/common/copy-button'
import type { IdempotencyInfo } from '@/hooks/use-idempotent-submit'

/** Shows the Idempotency-Key used for the current submission and its retry state. */
export function IdempotencyKeyBox({ info }: { info: IdempotencyInfo }) {
  const { t } = useTranslation()
  return (
    <div className="rounded-lg border border-dashed bg-muted/30 p-3 text-xs" aria-live="polite">
      <div className="flex items-center gap-2 font-medium">
        <KeyRound className="size-3.5" aria-hidden /> {t('idempotency.title')}
      </div>
      {info.key ? (
        <div className="mt-1.5 flex items-center gap-1 font-mono break-all">
          {info.key}
          <CopyButton value={info.key} />
        </div>
      ) : (
        <p className="mt-1 text-muted-foreground">{t('idempotency.generatedOnSubmit')}</p>
      )}
      {info.key ? <p className="mt-1 text-muted-foreground">{t('idempotency.attempt', { count: info.attempt })}</p> : null}
      {info.pendingRetry ? (
        <p className="mt-1.5 flex items-center gap-1 text-amber-700 dark:text-amber-400">
          <RotateCcw className="size-3.5" aria-hidden /> {t('idempotency.pendingRetry')}
        </p>
      ) : null}
      {info.reused ? (
        <p className="mt-1.5 flex items-center gap-1 text-blue-700 dark:text-blue-400">
          <RotateCcw className="size-3.5" aria-hidden /> {t('idempotency.retryingSafely')}
        </p>
      ) : null}
      {info.replayed ? (
        <p className="mt-1.5 flex items-center gap-1 text-emerald-700 dark:text-emerald-400">
          <ShieldCheck className="size-3.5" aria-hidden /> {t('idempotency.replayed')}
        </p>
      ) : null}
      <p className="mt-2 text-muted-foreground">{t('idempotency.explainer')}</p>
    </div>
  )
}
