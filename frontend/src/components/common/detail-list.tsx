import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'

/** Key/value description list. */
export function DetailList({ items, columns = 2, className }: { items: Array<{ label: string; value: ReactNode; hidden?: boolean }>; columns?: 1 | 2 | 3; className?: string }) {
  return (
    <dl className={cn('grid gap-x-6 gap-y-3 text-sm', columns === 2 && 'sm:grid-cols-2', columns === 3 && 'sm:grid-cols-2 lg:grid-cols-3', className)}>
      {items
        .filter((i) => !i.hidden)
        .map((i) => (
          <div key={i.label} className="min-w-0">
            <dt className="text-xs text-muted-foreground">{i.label}</dt>
            <dd className="mt-0.5 break-words">{i.value}</dd>
          </div>
        ))}
    </dl>
  )
}
