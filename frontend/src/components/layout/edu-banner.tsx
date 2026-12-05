import { FlaskConical } from 'lucide-react'
import { useTranslation } from 'react-i18next'

/**
 * Always-visible notice, shown in both languages on purpose.
 * Her zaman görünen uyarı; bilerek iki dilde gösterilir.
 */
export function EduBanner({ className }: { className?: string }) {
  const { t } = useTranslation()
  return (
    <p className={`flex items-center justify-center gap-2 text-center text-xs font-medium ${className ?? ''}`} role="note">
      <FlaskConical className="size-3.5 shrink-0" aria-hidden />
      <span>
        {t('banner.educational', { lng: 'en' })} / <span lang="tr">{t('banner.educational', { lng: 'tr' })}</span>
      </span>
    </p>
  )
}
