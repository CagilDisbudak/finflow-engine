import { useTranslation } from 'react-i18next'
import type { StatusHistoryEntry } from '@/api/types'
import { StatusBadge } from '@/components/common/status-badge'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { formatDateTime } from '@/lib/format'

export function StatusHistoryTable({ history }: { history: StatusHistoryEntry[] }) {
  const { t, i18n } = useTranslation()
  const rows = [...history].sort((a, b) => a.created_at.localeCompare(b.created_at))
  if (rows.length === 0) return <p className="text-sm text-muted-foreground">{t('payment.noHistory')}</p>
  return (
    <div className="overflow-x-auto rounded-lg border [&_th]:rounded-none">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>{t('payment.history.time')}</TableHead>
            <TableHead>{t('payment.history.from')}</TableHead>
            <TableHead>{t('payment.history.to')}</TableHead>
            <TableHead>{t('payment.history.reason')}</TableHead>
            <TableHead>{t('payment.history.actor')}</TableHead>
            <TableHead>{t('payment.history.sagaStep')}</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((h, i) => (
            <TableRow key={`${h.created_at}-${i}`}>
              <TableCell className="text-xs whitespace-nowrap tabular">{formatDateTime(h.created_at, i18n.language, true)}</TableCell>
              <TableCell>{h.from_status ? <StatusBadge kind="payment" value={h.from_status} /> : <span className="text-muted-foreground">—</span>}</TableCell>
              <TableCell>
                <StatusBadge kind="payment" value={h.to_status} />
              </TableCell>
              <TableCell className="max-w-xs text-xs">
                {h.reason_code ? <span className="font-mono">{h.reason_code}</span> : null}
                {h.reason ? <span className="block text-muted-foreground">{h.reason}</span> : null}
                {!h.reason && !h.reason_code ? '—' : null}
              </TableCell>
              <TableCell className="font-mono text-xs">{h.actor ?? '—'}</TableCell>
              <TableCell className="text-xs">{h.saga_step ? t(`saga.steps.${h.saga_step}`, { defaultValue: h.saga_step }) : '—'}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  )
}
