import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'

export function BrandMark({ inverted = true }: { inverted?: boolean }) {
  const { t } = useTranslation()
  return (
    <Link to="/dashboard" className="flex items-center gap-2.5 rounded-md focus-visible:ring-2 focus-visible:ring-sidebar-primary focus-visible:outline-none">
      <img src="/favicon.svg" alt="" className="size-8" />
      <div className="leading-tight">
        <p className={inverted ? 'font-semibold text-sidebar-foreground' : 'font-semibold'}>FinFlow</p>
        <p className={inverted ? 'text-[11px] text-sidebar-muted' : 'text-[11px] text-muted-foreground'}>{t('app.tagline')}</p>
      </div>
    </Link>
  )
}
