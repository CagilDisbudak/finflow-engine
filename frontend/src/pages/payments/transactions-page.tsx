/**
 * Transaction history: filters, search, date range, pagination, CSV/PDF export.
 * İşlem geçmişi: filtreler, arama, tarih aralığı, sayfalama, CSV/PDF dışa aktarma.
 *
 * Data: GET /payments, GET /accounts (customer account filter), GET /reports/transactions?format=csv|pdf
 */
import { useQuery } from '@tanstack/react-query'
import { History } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { accountsApi } from '@/api/services/accounts'
import { paymentsApi } from '@/api/services/payments'
import { reportsApi } from '@/api/services/reporting'
import { PAYMENT_STATUSES, PAYMENT_TYPES, type PaymentFilters } from '@/api/types'
import { DownloadButtons } from '@/components/common/download-buttons'
import { DateRangeFilter, FilterBar, SearchInput, SelectFilter, TextFilter } from '@/components/common/filters'
import { PageHeader } from '@/components/common/page-header'
import { Pagination } from '@/components/common/pagination'
import { EmptyState, QueryState } from '@/components/common/states'
import { PaymentsTable } from '@/components/payments/payments-table'
import { Card, CardContent } from '@/components/ui/card'
import { useListParams } from '@/hooks/use-list-params'
import { dayEndIso, dayStartIso } from '@/lib/format'
import { useCan } from '@/providers/auth-context'

const KEYS = ['search', 'status', 'payment_type', 'account_id', 'from', 'to', 'ordering'] as const
const ORDERINGS = ['-created_at', 'created_at', '-amount', 'amount'] as const

export default function TransactionsPage() {
  const { t } = useTranslation()
  const customer = useCan('ownBanking')
  const { values, page, pageSize, set, setPage, setPageSize, reset } = useListParams(KEYS)
  const accounts = useQuery({ queryKey: ['accounts', 'list', { page_size: 100 }], queryFn: () => accountsApi.list({ page_size: 100 }), enabled: customer })

  const filters: PaymentFilters = {
    page,
    page_size: pageSize,
    search: values.search,
    status: values.status as PaymentFilters['status'],
    payment_type: values.payment_type as PaymentFilters['payment_type'],
    account_id: values.account_id,
    date_from: dayStartIso(values.from),
    date_to: dayEndIso(values.to),
    ordering: values.ordering || '-created_at',
  }
  const query = useQuery({ queryKey: ['payments', 'list', filters], queryFn: () => paymentsApi.list(filters), placeholderData: (p) => p, refetchInterval: 20_000 })
  const own = customer ? new Set((accounts.data?.items ?? []).map((a) => a.id)) : undefined

  return (
    <div>
      <PageHeader icon={<History />} title={t('payments.title')} description={t('payments.subtitle')} actions={<DownloadButtons fetcher={(f) => reportsApi.exportTransactions(filters, f)} />} />
      <FilterBar onReset={reset}>
        <SearchInput value={values.search} onChange={(v) => set({ search: v })} placeholder={t('payments.searchPlaceholder')} />
        <SelectFilter label={t('common.status')} value={values.status} onChange={(v) => set({ status: v })} options={PAYMENT_STATUSES.map((s) => ({ value: s, label: t(`status.payment.${s}`) }))} />
        <SelectFilter label={t('payment.type')} value={values.payment_type} onChange={(v) => set({ payment_type: v })} options={PAYMENT_TYPES.map((s) => ({ value: s, label: t(`paymentType.${s}`) }))} />
        {customer ? (
          <SelectFilter
            label={t('transfer.account')}
            value={values.account_id}
            onChange={(v) => set({ account_id: v })}
            options={(accounts.data?.items ?? []).map((a) => ({ value: a.id, label: `${a.nickname || t(`accountType.${a.account_type}`)} ··${a.account_number.replace(/\s+/g, '').slice(-4)}` }))}
            className="w-56"
          />
        ) : (
          <TextFilter label={t('payments.accountId')} value={values.account_id} onChange={(v) => set({ account_id: v })} placeholder="UUID" className="w-72" />
        )}
        <DateRangeFilter from={values.from} to={values.to} onChange={(r) => set({ from: r.from, to: r.to })} />
        <SelectFilter
          label={t('payments.ordering')}
          value={values.ordering}
          onChange={(v) => set({ ordering: v })}
          allLabel={t('payments.orderings.-created_at')}
          options={ORDERINGS.filter((o) => o !== '-created_at').map((o) => ({ value: o, label: t(`payments.orderings.${o}`) }))}
        />
      </FilterBar>
      <Card>
        <CardContent>
          <QueryState query={query} isEmpty={(d) => d.items.length === 0} empty={<EmptyState title={t('payments.empty')} description={t('payments.emptyHint')} />}>
            {(d) => (
              <>
                <PaymentsTable payments={d.items} ownAccountIds={own} />
                <Pagination page={d.page} pageSize={d.page_size} total={d.total} totalPages={d.total_pages} onPageChange={setPage} onPageSizeChange={setPageSize} />
              </>
            )}
          </QueryState>
        </CardContent>
      </Card>
    </div>
  )
}
