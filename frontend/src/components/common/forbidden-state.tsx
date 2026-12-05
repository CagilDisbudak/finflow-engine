import { ShieldAlert } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Button } from '@/components/ui/button'

/** Shown when the current role may not open a route (ARCHITECTURE.md §10.3). */
export function ForbiddenState() {
  const { t } = useTranslation()
  return (
    <div className="mx-auto flex max-w-md flex-col items-center gap-3 py-16 text-center" data-testid="forbidden">
      <ShieldAlert className="size-10 text-amber-500" aria-hidden />
      <h1 className="text-xl font-semibold">{t('errors.forbiddenTitle')}</h1>
      <p className="text-sm text-muted-foreground">{t('errors.forbiddenBody')}</p>
      <Button asChild variant="outline">
        <Link to="/dashboard">{t('nav.dashboard')}</Link>
      </Button>
    </div>
  )
}
