/** Loading / empty / error states used across pages. / Yükleniyor, boş ve hata durumları. */
import { AlertTriangle, Inbox, RefreshCw } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { describeError } from '@/api/errors'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { CopyButton } from './copy-button'

export function EmptyState({ title, description, action, icon }: { title?: ReactNode; description?: ReactNode; action?: ReactNode; icon?: ReactNode }) {
  const { t } = useTranslation()
  return (
    <div className="flex flex-col items-center justify-center gap-2 rounded-xl border border-dashed bg-muted/30 px-6 py-12 text-center">
      <div className="mb-1 flex size-12 items-center justify-center rounded-full bg-card text-muted-foreground shadow-card ring-1 ring-border [&_svg]:size-5">{icon ?? <Inbox aria-hidden />}</div>
      <p className="font-medium">{title ?? t('common.emptyTitle')}</p>
      {description ? <p className="max-w-md text-sm text-muted-foreground">{description}</p> : null}
      {action}
    </div>
  )
}

export function ErrorState({ error, onRetry, compact }: { error: unknown; onRetry?: () => void; compact?: boolean }) {
  const { t } = useTranslation()
  const d = describeError(error, t)
  return (
    <div
      role="alert"
      className={`flex flex-col items-center justify-center gap-2 rounded-xl border border-rose-200 bg-rose-50/60 px-6 text-center dark:border-rose-900 dark:bg-rose-950/30 ${compact ? 'py-4' : 'py-10'}`}
    >
      <AlertTriangle className="size-7 text-rose-500" aria-hidden />
      <p className="font-medium">{t('errors.loadFailed')}</p>
      <p className="max-w-lg text-sm text-muted-foreground">{d.message}</p>
      {d.correlationId ? (
        <p className="flex items-center gap-1 font-mono text-xs text-muted-foreground">
          {t('errors.correlationId')}: {d.correlationId}
          <CopyButton value={d.correlationId} />
        </p>
      ) : null}
      {onRetry ? (
        <Button variant="outline" size="sm" onClick={onRetry}>
          <RefreshCw /> {t('common.retry')}
        </Button>
      ) : null}
    </div>
  )
}

export function TableSkeleton({ rows = 6, cols = 5 }: { rows?: number; cols?: number }) {
  const { t } = useTranslation()
  return (
    <div className="space-y-2" role="status" aria-label={t('common.loading')}>
      {Array.from({ length: rows }).map((_, r) => (
        <div key={r} className="flex gap-3">
          {Array.from({ length: cols }).map((__, c) => (
            <Skeleton key={c} className="h-9 flex-1 rounded-lg" />
          ))}
        </div>
      ))}
    </div>
  )
}

export function CardsSkeleton({ count = 4 }: { count?: number }) {
  return (
    <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
      {Array.from({ length: count }).map((_, i) => (
        <Skeleton key={i} className="h-[118px] rounded-xl" />
      ))}
    </div>
  )
}

interface QueryLike<T> {
  data: T | undefined
  isPending: boolean
  isError: boolean
  error: unknown
  refetch: () => unknown
}

/**
 * Renders loading → error (with retry) → empty → content for a TanStack query.
 * Bir sorgu için yükleniyor → hata → boş → içerik akışını yönetir.
 */
export function QueryState<T>({
  query,
  children,
  isEmpty,
  empty,
  loading,
}: {
  query: QueryLike<T>
  children: (data: T) => ReactNode
  isEmpty?: (data: T) => boolean
  empty?: ReactNode
  loading?: ReactNode
}) {
  if (query.isPending) return <>{loading ?? <TableSkeleton />}</>
  if (query.isError || query.data === undefined) return <ErrorState error={query.error} onRetry={() => void query.refetch()} />
  if (isEmpty?.(query.data)) return <>{empty ?? <EmptyState />}</>
  return <>{children(query.data)}</>
}
