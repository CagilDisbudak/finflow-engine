/** Header bell: unread badge (polled) + latest notifications popover. / Bildirim zili. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Bell, CheckCheck } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { notificationsApi } from '@/api/services/notifications'
import { Button } from '@/components/ui/button'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { Skeleton } from '@/components/ui/skeleton'
import { formatRelative } from '@/lib/format'
import { notificationText } from '@/lib/notifications'
import { cn } from '@/lib/utils'

export function NotificationsBell() {
  const { t, i18n } = useTranslation()
  const qc = useQueryClient()
  const [open, setOpen] = useState(false)
  const unread = useQuery({ queryKey: ['notifications', 'unread'], queryFn: notificationsApi.unreadCount, refetchInterval: 30_000 })
  const latest = useQuery({ queryKey: ['notifications', 'list', { page: 1, page_size: 6 }], queryFn: () => notificationsApi.list({ page: 1, page_size: 6 }), enabled: open })
  const markRead = useMutation({
    mutationFn: notificationsApi.markRead,
    onSuccess: () => qc.invalidateQueries({ queryKey: ['notifications'] }),
  })
  const count = unread.data?.count ?? 0

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button variant="ghost" size="icon-sm" className="relative" aria-label={t('notifications.bellLabel', { count })}>
          <Bell />
          {count > 0 ? (
            <span className="absolute -top-0.5 -right-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-rose-600 px-1 text-[10px] font-semibold text-white" aria-hidden>
              {count > 99 ? '99+' : count}
            </span>
          ) : null}
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-80 p-0">
        <div className="flex items-center justify-between border-b px-4 py-3">
          <p className="text-sm font-semibold">{t('notifications.title')}</p>
          <span className="text-xs text-muted-foreground">{t('notifications.unreadCount', { count })}</span>
        </div>
        <div className="max-h-80 overflow-y-auto">
          {latest.isPending ? (
            <div className="space-y-2 p-4">
              <Skeleton className="h-10" />
              <Skeleton className="h-10" />
            </div>
          ) : latest.isError ? (
            <p className="p-4 text-sm text-muted-foreground">{t('errors.loadFailed')}</p>
          ) : latest.data.items.length === 0 ? (
            <p className="p-4 text-sm text-muted-foreground">{t('notifications.empty')}</p>
          ) : (
            <ul>
              {latest.data.items.map((n) => {
                const txt = notificationText(n, i18n.language)
                return (
                  <li key={n.id} className={cn('border-b px-4 py-3 last:border-0', !n.read_at && 'bg-primary/5')}>
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <p className="truncate text-sm font-medium">{txt.subject}</p>
                        <p className="line-clamp-2 text-xs text-muted-foreground">{txt.body}</p>
                        <p className="mt-1 text-[11px] text-muted-foreground">{formatRelative(n.created_at, i18n.language)}</p>
                      </div>
                      {!n.read_at ? (
                        <Button variant="ghost" size="icon-xs" aria-label={t('notifications.markRead')} title={t('notifications.markRead')} onClick={() => markRead.mutate(n.id)} disabled={markRead.isPending}>
                          <CheckCheck />
                        </Button>
                      ) : null}
                    </div>
                    {n.payment_id ? (
                      <Link to={`/payments/${n.payment_id}`} onClick={() => setOpen(false)} className="mt-1 inline-block text-xs text-primary hover:underline">
                        {t('notifications.viewPayment')}
                      </Link>
                    ) : null}
                  </li>
                )
              })}
            </ul>
          )}
        </div>
        <div className="border-t p-2">
          <Button asChild variant="ghost" size="sm" className="w-full">
            <Link to="/notifications" onClick={() => setOpen(false)}>
              {t('notifications.viewAll')}
            </Link>
          </Button>
        </div>
      </PopoverContent>
    </Popover>
  )
}
