import type { ReactNode } from 'react'
import { Label } from '@/components/ui/label'

/** Label + control + hint + error, wired for accessibility. */
export function FormField({ id, label, error, hint, children, required }: { id: string; label: string; error?: string; hint?: ReactNode; children: ReactNode; required?: boolean }) {
  return (
    <div className="space-y-1.5">
      <Label htmlFor={id}>
        {label}
        {required ? <span className="text-destructive" aria-hidden> *</span> : null}
      </Label>
      {children}
      {hint && !error ? (
        <div id={`${id}-hint`} className="text-xs text-muted-foreground">
          {hint}
        </div>
      ) : null}
      {error ? (
        <p id={`${id}-error`} className="text-xs text-destructive" role="alert">
          {error}
        </p>
      ) : null}
    </div>
  )
}
