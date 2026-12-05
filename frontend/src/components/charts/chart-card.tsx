import { BarChart3, Table2 } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/button'
import { Card, CardAction, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'

/** Card with a chart/table toggle (every chart has an accessible table view). */
export function ChartCard({ title, description, chart, table, actions }: { title: string; description?: string; chart: ReactNode; table: ReactNode; actions?: ReactNode }) {
  const { t } = useTranslation()
  const [showTable, setShowTable] = useState(false)
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">{title}</CardTitle>
        {description ? <CardDescription>{description}</CardDescription> : null}
        <CardAction className="flex items-center gap-1">
          {actions}
          <Button variant="ghost" size="icon-sm" onClick={() => setShowTable((v) => !v)} aria-pressed={showTable} aria-label={showTable ? t('common.showChart') : t('common.showTable')} title={showTable ? t('common.showChart') : t('common.showTable')}>
            {showTable ? <BarChart3 /> : <Table2 />}
          </Button>
        </CardAction>
      </CardHeader>
      <CardContent>{showTable ? <div className="max-h-64 overflow-auto">{table}</div> : chart}</CardContent>
    </Card>
  )
}
