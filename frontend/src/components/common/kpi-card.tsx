import type { ReactNode } from 'react'
import { Card } from '@/components/ui/card'
import { cn } from '@/lib/utils'

/** KPI stat tile: label, headline value, optional hint and icon. */
export function KpiCard({ label, value, hint, icon, tone, className }: { label: string; value: ReactNode; hint?: ReactNode; icon?: ReactNode; tone?: 'good' | 'bad' | 'warn'; className?: string }) {
  return (
    <Card className={cn('gap-0 px-5 py-4', className)}>
      <div className="flex items-center justify-between gap-2">
        <p className="text-[13px] font-medium text-muted-foreground">{label}</p>
        {icon ? (
          <span
            className={cn(
              'flex size-8 items-center justify-center rounded-lg [&_svg]:size-4',
              tone === 'good' && 'bg-emerald-50 text-emerald-600 dark:bg-emerald-500/10 dark:text-emerald-400',
              tone === 'bad' && 'bg-rose-50 text-rose-600 dark:bg-rose-500/10 dark:text-rose-400',
              tone === 'warn' && 'bg-amber-50 text-amber-600 dark:bg-amber-500/10 dark:text-amber-400',
              !tone && 'bg-primary-soft text-primary',
            )}
            aria-hidden
          >
            {icon}
          </span>
        ) : null}
      </div>
      <div className="tabular mt-2.5 text-[26px] leading-tight font-semibold tracking-tight">{value}</div>
      {hint ? <div className="mt-1 text-xs text-muted-foreground">{hint}</div> : null}
    </Card>
  )
}
