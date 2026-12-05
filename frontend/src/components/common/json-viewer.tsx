/** Collapsible JSON tree with copy. / Katlanabilir JSON görüntüleyici. */
import { ChevronRight } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/utils'
import { CopyButton } from './copy-button'

function Primitive({ value }: { value: unknown }) {
  if (value === null) return <span className="text-zinc-500">null</span>
  if (typeof value === 'string') return <span className="break-all text-emerald-700 dark:text-emerald-400">"{value}"</span>
  if (typeof value === 'number') return <span className="text-blue-700 dark:text-blue-400">{value}</span>
  if (typeof value === 'boolean') return <span className="text-violet-700 dark:text-violet-400">{String(value)}</span>
  return <span className="text-zinc-500">{String(value)}</span>
}

function Node({ name, value, depth, defaultOpenDepth }: { name?: string; value: unknown; depth: number; defaultOpenDepth: number }) {
  const [open, setOpen] = useState(depth < defaultOpenDepth)
  const isObj = typeof value === 'object' && value !== null
  const label = name !== undefined ? <span className="text-sky-800 dark:text-sky-300">"{name}": </span> : null
  if (!isObj) {
    return (
      <div className="pl-4">
        {label}
        <Primitive value={value} />
      </div>
    )
  }
  const entries = Array.isArray(value) ? value.map((v, i) => [String(i), v] as const) : Object.entries(value as Record<string, unknown>)
  const [openBr, closeBr] = Array.isArray(value) ? ['[', ']'] : ['{', '}']
  return (
    <div className={cn(depth > 0 && 'pl-4')}>
      <button
        type="button"
        className="inline-flex items-center rounded-sm text-left hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
      >
        <ChevronRight className={cn('size-3 transition-transform', open && 'rotate-90')} aria-hidden />
        {label}
        <span className="text-muted-foreground">
          {openBr}
          {!open ? ` … ${entries.length} ${closeBr}` : ''}
        </span>
      </button>
      {open ? (
        <>
          {entries.map(([k, v]) => (
            <Node key={k} name={Array.isArray(value) ? undefined : k} value={v} depth={depth + 1} defaultOpenDepth={defaultOpenDepth} />
          ))}
          <div className="pl-4 text-muted-foreground">{closeBr}</div>
        </>
      ) : null}
    </div>
  )
}

export function JsonViewer({ value, defaultOpenDepth = 2, className }: { value: unknown; defaultOpenDepth?: number; className?: string }) {
  const { t } = useTranslation()
  const text = JSON.stringify(value, null, 2) ?? 'undefined'
  return (
    <div className={cn('relative rounded-md border bg-muted/40 p-3 font-mono text-xs leading-relaxed', className)}>
      <div className="absolute top-1.5 right-1.5">
        <CopyButton value={text} label={t('common.copyJson')} />
      </div>
      <div className="overflow-x-auto pr-8">
        <Node value={value} depth={0} defaultOpenDepth={defaultOpenDepth} />
      </div>
    </div>
  )
}
