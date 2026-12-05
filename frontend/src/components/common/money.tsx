import { useTranslation } from 'react-i18next'
import { formatMoney } from '@/lib/money'
import { cn } from '@/lib/utils'

/** Renders a decimal-string amount with the current locale (display only). */
export function MoneyText({ amount, currency, signed, className }: { amount: string | null | undefined; currency: string; signed?: boolean; className?: string }) {
  const { i18n } = useTranslation()
  const negative = typeof amount === 'string' && amount.trim().startsWith('-')
  return (
    <span className={cn('tabular whitespace-nowrap', signed && (negative ? 'text-rose-600 dark:text-rose-400' : 'text-emerald-700 dark:text-emerald-400'), className)}>
      {formatMoney(amount, currency, i18n.language, { signed })}
    </span>
  )
}
