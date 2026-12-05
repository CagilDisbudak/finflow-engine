import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { cn } from '@/lib/utils'

/** Logo + wordmark. `inverted` uses sidebar colours. / Logo ve marka adı. */
export function BrandMark({ inverted = true, className }: { inverted?: boolean; className?: string }) {
  const { t } = useTranslation()
  return (
    <Link to="/dashboard" className={cn('flex items-center gap-2.5 rounded-lg focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none', className)}>
      <img src="/favicon.svg" alt="" className="size-8 rounded-[9px] shadow-[0_1px_2px_oklch(0.3_0.15_266/0.3)]" />
      <div className="min-w-0 leading-tight">
        <p className={cn('text-[15px] font-semibold tracking-tight', inverted ? 'text-foreground' : 'text-foreground')}>FinFlow</p>
        <p className={cn('truncate text-[11px]', inverted ? 'text-sidebar-muted' : 'text-muted-foreground')}>{t('app.tagline')}</p>
      </div>
    </Link>
  )
}
