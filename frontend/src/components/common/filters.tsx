/** Filter controls: search box, select with "all", date range. / Filtre bileşenleri. */
import { Search, X } from 'lucide-react'
import { useEffect, useId, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'

const ALL = '__all__'

export function FilterBar({ children, onReset }: { children: ReactNode; onReset?: () => void }) {
  const { t } = useTranslation()
  return (
    <div className="mb-5 flex flex-wrap items-end gap-3 rounded-xl border bg-card p-4 shadow-card">
      {children}
      {onReset ? (
        <Button variant="ghost" size="sm" onClick={onReset} className="ml-auto">
          <X /> {t('common.resetFilters')}
        </Button>
      ) : null}
    </div>
  )
}

export function FilterField({ label, children, htmlFor }: { label: string; children: ReactNode; htmlFor?: string }) {
  return (
    <div className="flex min-w-[140px] flex-col gap-1.5">
      <Label htmlFor={htmlFor} className="text-xs text-muted-foreground">
        {label}
      </Label>
      {children}
    </div>
  )
}

/** Debounced search input (300 ms). */
export function SearchInput({ value, onChange, placeholder, label }: { value: string; onChange: (v: string) => void; placeholder?: string; label?: string }) {
  const { t } = useTranslation()
  const id = useId()
  const [local, setLocal] = useState(value)
  const [prevValue, setPrevValue] = useState(value)
  if (value !== prevValue) {
    // external reset → sync local state
    setPrevValue(value)
    setLocal(value)
  }
  useEffect(() => {
    if (local === value) return
    const h = setTimeout(() => onChange(local), 300)
    return () => clearTimeout(h)
  }, [local, value, onChange])
  return (
    <FilterField label={label ?? t('common.search')} htmlFor={id}>
      <div className="relative">
        <Search className="pointer-events-none absolute z-10 top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
        <Input id={id} value={local} onChange={(e) => setLocal(e.target.value)} placeholder={placeholder ?? t('common.searchPlaceholder')} className="w-56 pl-8" />
      </div>
    </FilterField>
  )
}

/** Text filter applied on blur/Enter (exact ids, references…). */
export function TextFilter({ label, value, onChange, placeholder, className }: { label: string; value: string; onChange: (v: string) => void; placeholder?: string; className?: string }) {
  const id = useId()
  const [local, setLocal] = useState(value)
  const [prevValue, setPrevValue] = useState(value)
  if (value !== prevValue) {
    setPrevValue(value)
    setLocal(value)
  }
  return (
    <FilterField label={label} htmlFor={id}>
      <Input
        id={id}
        value={local}
        placeholder={placeholder}
        className={className ?? 'w-48'}
        onChange={(e) => setLocal(e.target.value)}
        onBlur={() => local !== value && onChange(local.trim())}
        onKeyDown={(e) => {
          if (e.key === 'Enter') onChange(local.trim())
        }}
      />
    </FilterField>
  )
}

export interface Option {
  value: string
  label: string
}

export function SelectFilter({ label, value, onChange, options, allLabel, className }: { label: string; value: string; onChange: (v: string) => void; options: Option[]; allLabel?: string; className?: string }) {
  const { t } = useTranslation()
  const id = useId()
  return (
    <FilterField label={label} htmlFor={id}>
      <Select value={value || ALL} onValueChange={(v) => onChange(v === ALL ? '' : v)}>
        <SelectTrigger id={id} className={className ?? 'w-44'}>
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value={ALL}>{allLabel ?? t('common.all')}</SelectItem>
          {options.map((o) => (
            <SelectItem key={o.value} value={o.value}>
              {o.label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </FilterField>
  )
}

/** Local-day date range; values are YYYY-MM-DD strings. */
export function DateRangeFilter({ from, to, onChange }: { from: string; to: string; onChange: (range: { from: string; to: string }) => void }) {
  const { t } = useTranslation()
  const idFrom = useId()
  const idTo = useId()
  return (
    <>
      <FilterField label={t('common.dateFrom')} htmlFor={idFrom}>
        <Input id={idFrom} type="date" value={from} max={to || undefined} onChange={(e) => onChange({ from: e.target.value, to })} className="w-40" />
      </FilterField>
      <FilterField label={t('common.dateTo')} htmlFor={idTo}>
        <Input id={idTo} type="date" value={to} min={from || undefined} onChange={(e) => onChange({ from, to: e.target.value })} className="w-40" />
      </FilterField>
    </>
  )
}
