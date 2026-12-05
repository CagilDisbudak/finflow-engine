import { RefreshCw } from 'lucide-react'
import { useId } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'

/** Auto-refresh toggle + manual refresh button. */
export function AutoRefreshControl({ enabled, onEnabledChange, onRefresh, refreshing, intervalSeconds }: { enabled: boolean; onEnabledChange: (v: boolean) => void; onRefresh: () => void; refreshing?: boolean; intervalSeconds: number }) {
  const { t } = useTranslation()
  const id = useId()
  return (
    <div className="flex items-center gap-3">
      <div className="flex items-center gap-2">
        <Switch id={id} checked={enabled} onCheckedChange={onEnabledChange} />
        <Label htmlFor={id} className="text-sm">
          {t('common.autoRefresh', { seconds: intervalSeconds })}
        </Label>
      </div>
      <Button variant="outline" size="sm" onClick={onRefresh} disabled={refreshing}>
        <RefreshCw className={refreshing ? 'animate-spin' : undefined} /> {t('common.refresh')}
      </Button>
    </div>
  )
}
