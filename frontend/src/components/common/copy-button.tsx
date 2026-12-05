import { Check, Copy } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/button'

export function CopyButton({ value, label }: { value: string; label?: string }) {
  const { t } = useTranslation()
  const [copied, setCopied] = useState(false)
  return (
    <Button
      type="button"
      variant="ghost"
      size="icon-xs"
      aria-label={label ?? t('common.copy')}
      title={label ?? t('common.copy')}
      onClick={() => {
        void navigator.clipboard?.writeText(value).then(() => {
          setCopied(true)
          setTimeout(() => setCopied(false), 1500)
        })
      }}
    >
      {copied ? <Check className="text-emerald-600" /> : <Copy />}
    </Button>
  )
}

/** Monospace id with copy action. */
export function IdText({ value, short = true }: { value: string | null | undefined; short?: boolean }) {
  if (!value) return <span className="text-muted-foreground">—</span>
  return (
    <span className="inline-flex items-center gap-1 font-mono text-xs">
      <span title={value}>{short && value.length > 12 ? `${value.slice(0, 8)}…` : value}</span>
      <CopyButton value={value} />
    </span>
  )
}
