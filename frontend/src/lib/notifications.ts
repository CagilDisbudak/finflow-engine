/** Picks the notification subject/body in the UI language. / Bildirim metnini arayüz dilinde seçer. */
import type { AppNotification } from '@/api/types'

export function notificationText(n: AppNotification, language: string) {
  const tr = language.startsWith('tr')
  return { subject: (tr && n.subject_tr) || n.subject, body: (tr && n.body_tr) || n.body }
}
