import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/utils'
import { TONE_CLASSES, TONE_DOT, toneFor, type StatusKind } from '@/lib/status'

/**
 * Status pill with a consistent colour per status family and a translated label.
 * Her durum ailesi için tutarlı renk ve çevrilmiş etiket.
 */
export function StatusBadge({ kind, value, className, dot = true }: { kind: StatusKind; value: string | null | undefined; className?: string; dot?: boolean }) {
  const { t } = useTranslation()
  if (!value) return <span className="text-muted-foreground">—</span>
  const tone = toneFor(kind, value)
  return (
    <span
      className={cn('inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-xs font-medium whitespace-nowrap', TONE_CLASSES[tone], className)}
      data-status={value}
    >
      {dot ? <span className={cn('size-1.5 rounded-full', TONE_DOT[tone])} aria-hidden /> : null}
      {t(`status.${kind}.${value}`, { defaultValue: value })}
    </span>
  )
}
