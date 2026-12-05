/**
 * Simulated deposit / withdrawal (POST /payments/deposits | /payments/withdrawals).
 * Simüle para yatırma / çekme.
 *
 * Customers pick one of their own active accounts; OPERATOR/ADMIN may deposit into any account
 * (searched via GET /accounts). Customer deposits are capped at 50,000.00.
 */
import { useQuery } from '@tanstack/react-query'
import { Loader2, PiggyBank, Wallet } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { accountsApi } from '@/api/services/accounts'
import { paymentsApi } from '@/api/services/payments'
import type { CashOperationRequest } from '@/api/types'
import { FormField } from '@/components/common/form-field'
import { MoneyText } from '@/components/common/money'
import { EmptyState, ErrorState, TableSkeleton } from '@/components/common/states'
import { IdempotencyKeyBox } from '@/components/payments/idempotency-key-box'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Textarea } from '@/components/ui/textarea'
import { useDebouncedValue } from '@/hooks/use-debounced-value'
import { useIdempotentSubmit } from '@/hooks/use-idempotent-submit'
import { MAX_AMOUNT, MAX_CUSTOMER_DEPOSIT, compareAmounts, normalizeAmount, validateAmount } from '@/lib/money'
import { toastSuccess } from '@/lib/toast'
import { AccountOption } from './transfer-form'

export function CashForm({ kind, anyAccount, defaultAccountId }: { kind: 'deposit' | 'withdrawal'; anyAccount?: boolean; defaultAccountId?: string }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const [accountId, setAccountId] = useState(defaultAccountId ?? '')
  const [search, setSearch] = useState('')
  const [amount, setAmount] = useState('')
  const [description, setDescription] = useState('')
  const [touched, setTouched] = useState(false)
  const debouncedSearch = useDebouncedValue(search, 350)

  const filters = { status: 'ACTIVE' as const, page_size: anyAccount ? 20 : 100, search: anyAccount ? debouncedSearch : undefined }
  const accounts = useQuery({ queryKey: ['accounts', 'list', filters], queryFn: () => accountsApi.list(filters), placeholderData: (p) => p })
  const preset = useQuery({ queryKey: ['accounts', defaultAccountId], queryFn: () => accountsApi.get(defaultAccountId as string), enabled: !!anyAccount && !!defaultAccountId })
  const list = [...(accounts.data?.items ?? [])]
  if (preset.data && !list.some((a) => a.id === preset.data.id)) list.unshift(preset.data)
  const account = list.find((a) => a.id === accountId)

  const max = kind === 'deposit' && !anyAccount ? MAX_CUSTOMER_DEPOSIT : MAX_AMOUNT
  const amountError = validateAmount(amount, max)
  const submitFn = kind === 'deposit' ? paymentsApi.deposit : paymentsApi.withdraw
  const { mutation, info } = useIdempotentSubmit((payload: CashOperationRequest, key: string) => submitFn(payload, key), {
    onSuccess: (res) => {
      toastSuccess(t('transfer.accepted'), res.replayed ? t('idempotency.replayed') : t('transfer.acceptedHint'))
      void navigate(`/payments/${res.data.id}`)
    },
  })

  if (accounts.isPending && !accounts.data) return <TableSkeleton rows={4} cols={1} />
  if (accounts.isError && !accounts.data) return <ErrorState error={accounts.error} onRetry={() => void accounts.refetch()} compact />
  if (!anyAccount && list.length === 0) return <EmptyState title={t('transfer.noActiveAccounts')} />

  const exceeds = kind === 'withdrawal' && account && !amountError && compareAmounts(normalizeAmount(amount), account.available_balance) > 0

  return (
    <form
      className="grid gap-6 lg:grid-cols-[1fr_320px]"
      noValidate
      onSubmit={(e) => {
        e.preventDefault()
        setTouched(true)
        if (!account || amountError) return
        mutation.mutate({ account_id: account.id, amount: normalizeAmount(amount), currency: account.currency, description: description.trim() })
      }}
    >
      <div className="space-y-5">
        {anyAccount ? (
          <FormField id={`${kind}-search`} label={t('transfer.searchAccount')} hint={t('transfer.searchAccountHint')}>
            <Input id={`${kind}-search`} value={search} onChange={(e) => setSearch(e.target.value)} placeholder={t('common.searchPlaceholder')} />
          </FormField>
        ) : null}
        <FormField id={`${kind}-account`} label={t('transfer.account')} error={touched && !account ? t('validation.required') : undefined} required>
          <Select value={accountId} onValueChange={setAccountId}>
            <SelectTrigger id={`${kind}-account`} className="w-full" aria-invalid={touched && !account}>
              <SelectValue placeholder={t('transfer.selectAccount')} />
            </SelectTrigger>
            <SelectContent>
              {list.length === 0 ? (
                <div className="px-2 py-1.5 text-sm text-muted-foreground">{t('common.noResults')}</div>
              ) : (
                list.map((a) => (
                  <SelectItem key={a.id} value={a.id}>
                    <AccountOption account={a} />
                  </SelectItem>
                ))
              )}
            </SelectContent>
          </Select>
        </FormField>
        <FormField
          id={`${kind}-amount`}
          label={account ? t('transfer.amountIn', { currency: account.currency }) : t('payment.amount')}
          error={touched && amountError ? t(`validation.amount.${amountError}`, { max }) : undefined}
          hint={kind === 'deposit' && !anyAccount ? t('transfer.depositLimit', { max: '50,000.00' }) : account ? <span>{t('transfer.available')}: <MoneyText amount={account.available_balance} currency={account.currency} /></span> : undefined}
          required
        >
          <Input id={`${kind}-amount`} inputMode="decimal" placeholder="0.00" className="tabular" value={amount} onChange={(e) => setAmount(e.target.value)} onBlur={() => setTouched(true)} aria-invalid={touched && !!amountError} />
        </FormField>
        {exceeds ? <p className="-mt-3 text-xs text-amber-700 dark:text-amber-400">{t('transfer.warnings.exceedsAvailable')}</p> : null}
        <FormField id={`${kind}-description`} label={t('payment.description')}>
          <Textarea id={`${kind}-description`} rows={2} maxLength={140} value={description} onChange={(e) => setDescription(e.target.value)} />
        </FormField>
        <Button type="submit" disabled={mutation.isPending}>
          {mutation.isPending ? <Loader2 className="animate-spin" /> : kind === 'deposit' ? <PiggyBank /> : <Wallet />}
          {info.pendingRetry ? t('idempotency.retrySubmit') : t(`transfer.${kind}Submit`)}
        </Button>
      </div>
      <aside className="space-y-4">
        <IdempotencyKeyBox info={info} />
        <div className="rounded-md border p-3 text-xs text-muted-foreground">{t(`transfer.${kind}Explainer`)}</div>
      </aside>
    </form>
  )
}
