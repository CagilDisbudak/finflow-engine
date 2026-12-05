/** CSV / PDF export buttons backed by blob downloads. / CSV / PDF dışa aktarma düğmeleri. */
import { useMutation } from '@tanstack/react-query'
import { FileDown, FileSpreadsheet, Loader2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import type { DownloadResult } from '@/api/client'
import type { ReportFormat } from '@/api/types'
import { Button } from '@/components/ui/button'
import { saveBlob } from '@/lib/download'
import { toastSuccess } from '@/lib/toast'

export function DownloadButtons({ fetcher, size = 'sm', label }: { fetcher: (format: ReportFormat) => Promise<DownloadResult>; size?: 'sm' | 'default'; label?: string }) {
  const { t } = useTranslation()
  const mutation = useMutation({
    mutationFn: fetcher,
    onSuccess: (res) => {
      saveBlob(res.blob, res.filename)
      toastSuccess(t('reports.downloaded', { file: res.filename }))
    },
  })
  const busy = (f: ReportFormat) => mutation.isPending && mutation.variables === f
  return (
    <div className="flex items-center gap-2" role="group" aria-label={label ?? t('reports.export')}>
      <Button variant="outline" size={size} onClick={() => mutation.mutate('csv')} disabled={mutation.isPending}>
        {busy('csv') ? <Loader2 className="animate-spin" /> : <FileSpreadsheet />} {t('reports.formats.csv')}
      </Button>
      <Button variant="outline" size={size} onClick={() => mutation.mutate('pdf')} disabled={mutation.isPending}>
        {busy('pdf') ? <Loader2 className="animate-spin" /> : <FileDown />} {t('reports.formats.pdf')}
      </Button>
    </div>
  )
}
