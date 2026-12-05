import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { cn } from '@/lib/utils'

/** Two-tone wordmark: "Fin" + gradient "Flow". / İki tonlu marka yazısı. */
export function Wordmark({ className }: { className?: string }) {
  return (
    <span className={cn('font-display font-semibold tracking-tight', className)}>
      Fin
      <span className="bg-gradient-to-r from-[#7C5CFF] via-[#5B3FF0] to-[#14B8A6] bg-clip-text text-transparent dark:from-[#B9A6FF] dark:via-[#8F7BFF] dark:to-[#5EEAD4]">Flow</span>
    </span>
  )
}

/** Logo + wordmark. `inverted` uses sidebar colours. / Logo ve marka adı. */
export function BrandMark({ inverted = true, className }: { inverted?: boolean; className?: string }) {
  const { t } = useTranslation()
  return (
    <Link to="/dashboard" className={cn('flex items-center gap-2.5 rounded-lg focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none', className)}>
      <img src="/favicon.svg" alt="" className="size-8 drop-shadow-[0_4px_10px_rgba(91,63,240,0.35)]" />
      <div className="min-w-0 leading-tight">
        <p className="text-[15px]">
          <Wordmark />
        </p>
        <p className={cn('truncate text-[11px]', inverted ? 'text-sidebar-muted' : 'text-muted-foreground')}>{t('app.tagline')}</p>
      </div>
    </Link>
  )
}
