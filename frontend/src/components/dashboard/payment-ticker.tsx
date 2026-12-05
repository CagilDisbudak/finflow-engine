/**
 * Live strip of the latest payments, gliding past like a departures board (pauses on hover/focus).
 * Son ödemelerin canlı şeridi; üzerine gelince durur.
 */
import { useQuery } from '@tanstack/react-query'
import { ArrowDownLeft, ArrowLeftRight, ArrowUpRight, Radio, RotateCcw } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { paymentsApi } from '@/api/services/payments'
import type { Payment } from '@/api/types'
import { MoneyText } from '@/components/common/money'
import { useReducedMotion } from '@/hooks/use-motion'
import { formatRelative } from '@/lib/format'
import { TONE_DOT, toneFor } from '@/lib/status'
import { cn } from '@/lib/utils'

const ICONS = { TRANSFER: ArrowLeftRight, DEPOSIT: ArrowDownLeft, WITHDRAWAL: ArrowUpRight, REFUND: RotateCcw } as Record<string, typeof ArrowLeftRight>

function Item({ p, lang, dup }: { p: Payment; lang: string; dup?: boolean }) {
  const { t } = useTranslation()
  const Icon = ICONS[p.payment_type] ?? ArrowLeftRight
  const tone = toneFor('payment', p.status)
  return (
    <Link
      to={`/payments/${p.id}`}
      tabIndex={dup ? -1 : undefined}
      className="group flex shrink-0 items-center gap-3 rounded-2xl border border-[var(--glass-edge)] bg-popover/70 py-2 pr-4 pl-2 shadow-card backdrop-blur transition-colors hover:border-brand/30 focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
    >
      <span className="flex size-8 items-center justify-center rounded-xl bg-brand/10 text-brand">
        <Icon className="size-4" aria-hidden />
      </span>
      <span className="flex flex-col leading-tight">
        <MoneyText amount={p.amount} currency={p.currency} className="text-sm font-semibold" />
        <span className="text-[11px] text-muted-foreground">
          {t(`paymentType.${p.payment_type}`)} · {formatRelative(p.created_at, lang)}
        </span>
      </span>
      <span className="ml-1 inline-flex items-center gap-1.5 text-[11px] font-medium text-foreground/75">
        <span className={cn('size-2 rounded-full', TONE_DOT[tone])} aria-hidden />
        {t(`status.payment.${p.status}`, { defaultValue: p.status })}
      </span>
    </Link>
  )
}

export function PaymentTicker() {
  const { t, i18n } = useTranslation()
  const reduced = useReducedMotion()
  const q = useQuery({ queryKey: ['payments', 'list', { page_size: 14, ticker: true }], queryFn: () => paymentsApi.list({ page_size: 14 }), refetchInterval: 15_000 })
  const items = q.data?.items ?? []
  if (items.length === 0) return null
  const loop = reduced ? items : [...items, ...items]
  return (
    <section aria-label={t('dashboard.recentPayments')} className="ff-marquee-wrap relative flex items-center gap-3">
      <span className="flex shrink-0 items-center gap-2 rounded-full bg-brand px-3 py-1.5 text-xs font-semibold text-primary-foreground shadow-[0_6px_16px_-6px_var(--c-brand)]">
        <Radio className="size-3.5" aria-hidden />
        <span className="hidden sm:inline">{t('dashboard.flow.live')}</span>
      </span>
      <div className={cn('min-w-0 flex-1', reduced ? 'overflow-x-auto' : 'overflow-hidden [mask-image:linear-gradient(to_right,transparent,black_6%,black_94%,transparent)]')}>
        <div className={cn('flex w-max gap-3 py-1', !reduced && 'ff-marquee')}>
          {loop.map((p, i) => (
            <div key={`${p.id}-${i}`} aria-hidden={i >= items.length ? true : undefined} className="contents">
              <Item p={p} lang={i18n.language} dup={i >= items.length} />
            </div>
          ))}
        </div>
      </div>
    </section>
  )
}
