import type { ReactNode } from 'react'
import { Card, CardContent } from '@/components/ui/card'
import { cn } from '@/lib/utils'

/** KPI stat tile: label, headline value, optional hint and icon. */
export function KpiCard({ label, value, hint, icon, tone, className }: { label: string; value: ReactNode; hint?: ReactNode; icon?: ReactNode; tone?: 'good' | 'bad' | 'warn'; className?: string }) {
  return (
    <Card className={cn('gap-0 py-4', className)}>
      <CardContent className="px-4">
        <div className="flex items-start justify-between gap-2">
          <p className="text-sm font-medium text-muted-foreground">{label}</p>
          {icon ? (
            <span
              className={cn(
                'rounded-md p-1.5 [&_svg]:size-4',
                tone === 'good' && 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400',
                tone === 'bad' && 'bg-red-500/10 text-red-600 dark:text-red-400',
                tone === 'warn' && 'bg-amber-500/10 text-amber-600 dark:text-amber-400',
                !tone && 'bg-primary/10 text-primary',
              )}
              aria-hidden
            >
              {icon}
            </span>
          ) : null}
        </div>
        <div className="tabular mt-2 text-2xl font-semibold tracking-tight">{value}</div>
        {hint ? <div className="mt-1 text-xs text-muted-foreground">{hint}</div> : null}
      </CardContent>
    </Card>
  )
}
