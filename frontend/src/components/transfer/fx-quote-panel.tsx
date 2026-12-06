/**
 * Live FX quote for a cross-currency transfer (POST /payments/fx/quotes).
 * Dövizli transfer için canlı kur teklifi.
 *
 * The quote is single-use and held for a short time; the countdown shows how long the price is guaranteed and
 * the panel offers a refresh when it expires. Amounts are decimal strings – never floats.
 */
import { ArrowLeftRight, Loader2, RefreshCw, TimerReset } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { FxQuote } from '@/api/types'
import { MoneyText } from '@/components/common/money'
import { ErrorState } from '@/components/common/states'
import { Button } from '@/components/ui/button'
import { displayRate } from '@/lib/fx'

/**
 * Price-guarantee countdown, anchored to when this quote arrived (keyed by quote id): the server's own duration
 * (expires_at − created_at) is used so that browser/server clock skew cannot show more than the real TTL.
 * Fiyat garantisi geri sayımı; teklifin geldiği ana sabitlenir, sunucu süresi kullanılır.
 */
function QuoteCountdown({ quote, onRefresh }: { quote: FxQuote; onRefresh: () => void }) {
  const { t } = useTranslation()
  const [receivedAt] = useState(() => Date.now())
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(id)
  }, [])
  const ttl = (new Date(quote.expires_at).getTime() - new Date(quote.created_at).getTime()) / 1000
  const left = Math.max(0, Math.floor(ttl - (now - receivedAt) / 1000))
  const expired = left === 0
  return (
    <div className="flex items-center justify-between gap-2 border-t pt-2">
      {expired ? (
        <span className="flex items-center gap-1.5 text-xs font-medium text-amber-700 dark:text-amber-400">
          <TimerReset className="size-3.5" /> {t('fx.expired')}
        </span>
      ) : (
        <span className="tabular text-xs text-muted-foreground">{t('fx.validFor', { seconds: left })}</span>
      )}
      <Button type="button" size="sm" variant={expired ? 'default' : 'ghost'} onClick={onRefresh}>
        <RefreshCw className="size-3.5" /> {t('fx.refresh')}
      </Button>
    </div>
  )
}

export function FxQuotePanel({ quote, loading, error, onRefresh, hasAmount }: { quote?: FxQuote; loading: boolean; error: unknown; onRefresh: () => void; hasAmount: boolean }) {
  const { t } = useTranslation()
  return (
    <section aria-label={t('fx.title')} aria-live="polite" className="rounded-xl border border-teal-200 bg-teal-50/60 p-4 text-sm dark:border-teal-900 dark:bg-teal-950/30" data-testid="fx-quote">
      <p className="mb-3 flex items-center gap-2 font-medium">
        <ArrowLeftRight className="size-4 text-teal-700 dark:text-teal-300" aria-hidden /> {t('fx.title')}
      </p>
      {!hasAmount ? (
        <p className="text-xs text-muted-foreground">{t('fx.enterAmount')}</p>
      ) : error ? (
        <ErrorState error={error} onRetry={onRefresh} compact />
      ) : loading || !quote ? (
        <p className="flex items-center gap-2 text-xs text-muted-foreground">
          <Loader2 className="size-3.5 animate-spin" /> {t('fx.fetching')}
        </p>
      ) : (
        <div className="space-y-2">
          <p className="tabular text-base font-semibold">{t('fx.rateLine', { from: quote.source_currency, rate: displayRate(quote.rate), to: quote.destination_currency })}</p>
          <dl className="grid grid-cols-2 gap-x-3 gap-y-1 text-xs">
            <dt className="text-muted-foreground">{t('fx.youSend')}</dt>
            <dd className="text-right font-medium"><MoneyText amount={quote.source_amount} currency={quote.source_currency} /></dd>
            <dt className="text-muted-foreground">{t('fx.recipientGets')}</dt>
            <dd className="text-right text-sm font-semibold text-teal-800 dark:text-teal-200"><MoneyText amount={quote.destination_amount} currency={quote.destination_currency} /></dd>
            <dt className="text-muted-foreground">{t('fx.midRate')}</dt>
            <dd className="tabular text-right">{displayRate(quote.mid_rate)}</dd>
            <dt className="text-muted-foreground">{t('fx.spread')}</dt>
            <dd className="text-right">
              {t('fx.spreadValue', { pct: (quote.spread_bps / 100).toFixed(2), amount: `${quote.fx_revenue} ${quote.destination_currency}` })}
            </dd>
          </dl>
          <QuoteCountdown key={quote.id} quote={quote} onRefresh={onRefresh} />
          <p className="text-[11px] leading-snug text-muted-foreground">{t('fx.explain')}</p>
        </div>
      )}
    </section>
  )
}
