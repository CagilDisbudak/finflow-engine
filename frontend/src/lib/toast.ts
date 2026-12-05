/**
 * Toast helpers: translated API errors with the correlation id (copyable) for debugging.
 * Bildirim yardımcıları: hata mesajı + hata ayıklama için kopyalanabilir korelasyon kimliği.
 */
import { toast } from 'sonner'
import { describeError } from '@/api/errors'
import i18n from '@/i18n'

export function toastError(err: unknown, title?: string): void {
  const t = (key: string): string => i18n.t(key)
  const d = describeError(err, t)
  const fieldLines = d.fieldErrors.map((f) => `${f.field}: ${f.message}`).join('\n')
  const parts = [title ? d.message : null, fieldLines || null, d.correlationId ? `${t('errors.correlationId')}: ${d.correlationId}` : null]
    .filter(Boolean)
    .join('\n')
  toast.error(title ?? d.message, {
    description: parts || undefined,
    duration: 8000,
    action: d.correlationId
      ? {
          label: t('common.copyId'),
          onClick: () => {
            void navigator.clipboard?.writeText(d.correlationId ?? '')
          },
        }
      : undefined,
  })
}

export function toastSuccess(message: string, description?: string): void {
  toast.success(message, { description })
}
