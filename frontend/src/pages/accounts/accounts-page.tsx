/** Accounts list (GET /accounts) + create (POST /accounts). / Hesap listesi ve hesap açma. */
import { useQuery } from '@tanstack/react-query'
import { Landmark } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { accountsApi } from '@/api/services/accounts'
import { ACCOUNT_STATUSES, ACCOUNT_TYPES, CURRENCIES, type AccountFilters } from '@/api/types'
import { AccountsTable } from '@/components/accounts/accounts-table'
import { CreateAccountDialog } from '@/components/accounts/create-account-dialog'
import { FilterBar, SearchInput, SelectFilter, TextFilter } from '@/components/common/filters'
import { PageHeader } from '@/components/common/page-header'
import { Pagination } from '@/components/common/pagination'
import { EmptyState, QueryState } from '@/components/common/states'
import { Card, CardContent } from '@/components/ui/card'
import { useListParams } from '@/hooks/use-list-params'
import { useCan } from '@/providers/auth-context'

const KEYS = ['search', 'account_type', 'currency', 'status', 'customer_id'] as const

export default function AccountsPage() {
  const { t } = useTranslation()
  const canCreate = useCan('createAccount')
  const staff = useCan('viewAnyAccount')
  const { values, page, pageSize, set, setPage, setPageSize, reset } = useListParams(KEYS)
  const filters: AccountFilters = {
    page,
    page_size: pageSize,
    search: values.search,
    account_type: values.account_type as AccountFilters['account_type'],
    currency: values.currency as AccountFilters['currency'],
    status: values.status as AccountFilters['status'],
    customer_id: staff ? values.customer_id : undefined,
  }
  const query = useQuery({ queryKey: ['accounts', 'list', filters], queryFn: () => accountsApi.list(filters), placeholderData: (prev) => prev })

  return (
    <div>
      <PageHeader icon={<Landmark />} title={t('accounts.title')} description={staff ? t('accounts.subtitleStaff') : t('accounts.subtitle')} actions={canCreate ? <CreateAccountDialog /> : null} />
      <FilterBar onReset={reset}>
        <SearchInput value={values.search} onChange={(v) => set({ search: v })} />
        <SelectFilter label={t('accounts.type')} value={values.account_type} onChange={(v) => set({ account_type: v })} options={ACCOUNT_TYPES.map((v) => ({ value: v, label: t(`accountType.${v}`) }))} />
        <SelectFilter label={t('common.currency')} value={values.currency} onChange={(v) => set({ currency: v })} options={CURRENCIES.map((v) => ({ value: v, label: v }))} className="w-32" />
        <SelectFilter label={t('common.status')} value={values.status} onChange={(v) => set({ status: v })} options={ACCOUNT_STATUSES.map((v) => ({ value: v, label: t(`status.account.${v}`) }))} className="w-36" />
        {staff ? <TextFilter label={t('accounts.customerId')} value={values.customer_id} onChange={(v) => set({ customer_id: v })} placeholder="UUID" className="w-72" /> : null}
      </FilterBar>
      <Card>
        <CardContent>
          <QueryState query={query} isEmpty={(d) => d.items.length === 0} empty={<EmptyState title={t('accounts.empty')} description={canCreate ? t('accounts.emptyHint') : undefined} action={canCreate ? <CreateAccountDialog /> : undefined} />}>
            {(d) => (
              <>
                <AccountsTable accounts={d.items} showCustomer={staff} />
                <Pagination page={d.page} pageSize={d.page_size} total={d.total} totalPages={d.total_pages} onPageChange={setPage} onPageSizeChange={setPageSize} />
              </>
            )}
          </QueryState>
        </CardContent>
      </Card>
    </div>
  )
}
