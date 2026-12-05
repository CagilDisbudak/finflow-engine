/** Notifications inbox (GET /notifications, POST /notifications/{id}/read). / Bildirim kutusu. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Bell, CheckCheck, Mail, MonitorSmartphone } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { notificationsApi } from '@/api/services/notifications'
import { PageHeader } from '@/components/common/page-header'
import { Pagination } from '@/components/common/pagination'
import { EmptyState, QueryState } from '@/components/common/states'
import { StatusBadge } from '@/components/common/status-badge'
import { notificationText } from '@/lib/notifications'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { formatDateTime } from '@/lib/format'
import { cn } from '@/lib/utils'

export default function NotificationsPage() {
  const { t, i18n } = useTranslation()
  const qc = useQueryClient()
  const [page, setPage] = useState(1)
  const query = useQuery({ queryKey: ['notifications', 'list', { page, page_size: 20 }], queryFn: () => notificationsApi.list({ page, page_size: 20 }), placeholderData: (p) => p })
  const unread = useQuery({ queryKey: ['notifications', 'unread'], queryFn: notificationsApi.unreadCount })
  const markRead = useMutation({
    mutationFn: notificationsApi.markRead,
    onSuccess: () => qc.invalidateQueries({ queryKey: ['notifications'] }),
  })
  return (
    <div>
      <PageHeader icon={<Bell />} title={t('notifications.title')} description={t('notifications.unreadCount', { count: unread.data?.count ?? 0 })} />
      <Card>
        <CardContent>
          <QueryState query={query} isEmpty={(d) => d.items.length === 0} empty={<EmptyState icon={<Bell />} title={t('notifications.empty')} />}>
            {(d) => (
              <>
                <ul className="divide-y">
                  {d.items.map((n) => {
                    const txt = notificationText(n, i18n.language)
                    return (
                      <li key={n.id} className={cn('flex flex-col gap-2 py-4 sm:flex-row sm:items-start sm:justify-between', !n.read_at && 'bg-primary/5 -mx-6 px-6')}>
                        <div className="flex min-w-0 gap-3">
                          <span className="mt-0.5 rounded-md bg-muted p-2 text-muted-foreground">{n.channel === 'EMAIL' ? <Mail className="size-4" /> : <MonitorSmartphone className="size-4" />}</span>
                          <div className="min-w-0">
                            <p className="font-medium">
                              {!n.read_at ? <span className="mr-2 inline-block size-2 rounded-full bg-primary" aria-label={t('notifications.unread')} /> : null}
                              {txt.subject}
                            </p>
                            <p className="text-sm whitespace-pre-line text-muted-foreground">{txt.body}</p>
                            <p className="mt-1 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                              {formatDateTime(n.created_at, i18n.language)} · {t(`notifications.channels.${n.channel}`, { defaultValue: n.channel })}
                              <StatusBadge kind="notification" value={n.status} dot={false} />
                              {n.payment_id ? (
                                <Link to={`/payments/${n.payment_id}`} className="text-primary hover:underline">
                                  {t('notifications.viewPayment')}
                                </Link>
                              ) : null}
                            </p>
                          </div>
                        </div>
                        {!n.read_at ? (
                          <Button variant="outline" size="sm" onClick={() => markRead.mutate(n.id)} disabled={markRead.isPending && markRead.variables === n.id}>
                            <CheckCheck /> {t('notifications.markRead')}
                          </Button>
                        ) : null}
                      </li>
                    )
                  })}
                </ul>
                <Pagination page={d.page} pageSize={d.page_size} total={d.total} totalPages={d.total_pages} onPageChange={setPage} />
              </>
            )}
          </QueryState>
        </CardContent>
      </Card>
    </div>
  )
}
