import { ChevronLeft, ChevronRight, ChevronsLeft, ChevronsRight } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/button'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'

const SIZES = [10, 20, 50, 100]

/** Pagination for the standard {items, page, page_size, total, total_pages} envelope. */
export function Pagination({
  page,
  pageSize,
  total,
  totalPages,
  onPageChange,
  onPageSizeChange,
}: {
  page: number
  pageSize: number
  total: number
  totalPages: number
  onPageChange: (page: number) => void
  onPageSizeChange?: (size: number) => void
}) {
  const { t } = useTranslation()
  const last = Math.max(1, totalPages)
  return (
    <nav className="flex flex-col items-center justify-between gap-3 pt-4 text-sm sm:flex-row" aria-label={t('pagination.label')}>
      <p className="text-muted-foreground">{t('pagination.summary', { page, pages: last, total })}</p>
      <div className="flex items-center gap-2">
        {onPageSizeChange ? (
          <Select value={String(pageSize)} onValueChange={(v) => onPageSizeChange(Number(v))}>
            <SelectTrigger size="sm" className="w-[110px]" aria-label={t('pagination.pageSize')}>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {SIZES.map((s) => (
                <SelectItem key={s} value={String(s)}>
                  {t('pagination.perPage', { count: s })}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        ) : null}
        <Button variant="outline" size="icon-sm" onClick={() => onPageChange(1)} disabled={page <= 1} aria-label={t('pagination.first')}>
          <ChevronsLeft />
        </Button>
        <Button variant="outline" size="icon-sm" onClick={() => onPageChange(page - 1)} disabled={page <= 1} aria-label={t('pagination.previous')}>
          <ChevronLeft />
        </Button>
        <Button variant="outline" size="icon-sm" onClick={() => onPageChange(page + 1)} disabled={page >= last} aria-label={t('pagination.next')}>
          <ChevronRight />
        </Button>
        <Button variant="outline" size="icon-sm" onClick={() => onPageChange(last)} disabled={page >= last} aria-label={t('pagination.last')}>
          <ChevronsRight />
        </Button>
      </div>
    </nav>
  )
}
