import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { cn } from '@/lib/utils'

/**
 * FinFlow mark: an "F" whose middle stroke is the mint "money" line. Ink tile in light mode,
 * mint tile in dark mode. / FinFlow logosu: orta çizgisi nane yeşili "para" çizgisi olan bir "F".
 */
export function Logo({ className, inverse = false }: { className?: string; inverse?: boolean }) {
  if (inverse) {
    return (
      <svg viewBox="0 0 64 64" fill="none" aria-hidden className={cn('size-8 shrink-0', className)}>
        <rect width="64" height="64" rx="16" fill="#10b981" />
        <path d="M23 46V21h21" stroke="#0c1311" strokeWidth="7" strokeLinecap="round" strokeLinejoin="round" />
        <path d="M23 33.5h13" stroke="#fff" strokeWidth="7" strokeLinecap="round" />
      </svg>
    )
  }
  return (
    <svg viewBox="0 0 64 64" fill="none" aria-hidden className={cn('size-8 shrink-0', className)}>
      <rect width="64" height="64" rx="16" className="fill-[#0c1311] dark:fill-[#10b981]" />
      <path d="M23 46V21h21" strokeWidth="7" strokeLinecap="round" strokeLinejoin="round" className="stroke-white dark:stroke-[#0c1311]" />
      <path d="M23 33.5h13" strokeWidth="7" strokeLinecap="round" className="stroke-[#10b981] dark:stroke-white" />
    </svg>
  )
}

/** Plain wordmark. / Marka yazısı. */
export function Wordmark({ className }: { className?: string }) {
  return <span className={cn('font-display font-semibold tracking-[-0.03em]', className)}>FinFlow</span>
}

/** Logo + wordmark. `inverted` uses sidebar colours. / Logo ve marka adı. */
export function BrandMark({ inverted = true, className }: { inverted?: boolean; className?: string }) {
  const { t } = useTranslation()
  return (
    <Link to="/dashboard" className={cn('flex items-center gap-2.5 rounded-lg focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none', className)}>
      <Logo />
      <div className="min-w-0 leading-tight">
        <p className="text-[15px]">
          <Wordmark />
        </p>
        <p className={cn('truncate text-[11px]', inverted ? 'text-sidebar-muted' : 'text-muted-foreground')}>{t('app.tagline')}</p>
      </div>
    </Link>
  )
}
