/** Notification service endpoints. / Bildirim servisi uçları. */
import { api } from '../client'
import type { AppNotification, PageParams, Paginated } from '../types'

export const notificationsApi = {
  list: (params: PageParams = {}) => api.get<Paginated<AppNotification>>('/notifications', { ...params }),
  markRead: (id: string) => api.post<AppNotification>(`/notifications/${encodeURIComponent(id)}/read`),
  unreadCount: () => api.get<{ count: number }>('/notifications/unread-count'),
}
