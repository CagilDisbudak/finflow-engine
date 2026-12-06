/**
 * Account-to-account / wallet-to-wallet transfer form (POST /payments/transfers).
 * Hesaptan hesaba / cüzdandan cüzdana transfer formu.
 *
 * - destination by own account or by account number with /accounts/lookup preview
 * - amount validated as a decimal string (^\d{1,10}(\.\d{1,2})?$), never as a float
 * - optional schedule (scheduled_for, ISO-8601 UTC)
 * - Idempotency-Key generated per submission and reused for safe retries
 * - destination in another currency → live FX quote (single-use, short-lived), sent as fx_quote_id
 * - on 202 → navigates to the payment details page
 */
import { zodResolver } from '@hookform/resolvers/zod'
import { useQuery } from '@tanstack/react-query'
import { CalendarClock, Loader2, Send } from 'lucide-react'
import { useEffect, useId } from 'react'
import { Controller, useForm, useWatch } from 'react-hook-form'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { z } from 'zod'
import { isApiError } from '@/api/errors'
import { accountsApi, normalizeAccountNumber } from '@/api/services/accounts'
import { paymentsApi } from '@/api/services/payments'
import type { Account, TransferRequest } from '@/api/types'
import { FormField } from '@/components/common/form-field'
import { MoneyText } from '@/components/common/money'
import { EmptyState, ErrorState, TableSkeleton } from '@/components/common/states'
import { IdempotencyKeyBox } from '@/components/payments/idempotency-key-box'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Textarea } from '@/components/ui/textarea'
import { useDebouncedValue } from '@/hooks/use-debounced-value'
import { useFxQuote } from '@/hooks/use-fx-quote'
import { useIdempotentSubmit } from '@/hooks/use-idempotent-submit'
import { localDateTimeToIso } from '@/lib/format'
import { isQuoteExpired } from '@/lib/fx'
import { compareAmounts, normalizeAmount, validateAmount } from '@/lib/money'
import { toastSuccess } from '@/lib/toast'
import { AccountLookupPreview } from './account-lookup-preview'
import { FxQuotePanel } from './fx-quote-panel'

const schema = z
  .object({
    source_account_id: z.string().min(1, 'validation.required'),
    destination_mode: z.enum(['own', 'number']),
    destination_account_id: z.string(),
    destination_account_number: z.string(),
    amount: z.string(),
    description: z.string().trim().max(140, 'validation.tooLong'),
    schedule: z.boolean(),
    scheduled_for: z.string(),
  })
  .superRefine((v, ctx) => {
    const amountError = validateAmount(v.amount)
    if (amountError) ctx.addIssue({ code: 'custom', path: ['amount'], message: `validation.amount.${amountError}` })
    if (v.destination_mode === 'own') {
      if (!v.destination_account_id) ctx.addIssue({ code: 'custom', path: ['destination_account_id'], message: 'validation.required' })
      else if (v.destination_account_id === v.source_account_id) ctx.addIssue({ code: 'custom', path: ['destination_account_id'], message: 'transfer.warnings.sameAccount' })
    } else if (normalizeAccountNumber(v.destination_account_number).length < 6) {
      ctx.addIssue({ code: 'custom', path: ['destination_account_number'], message: 'validation.accountNumber' })
    }
    if (v.schedule) {
      const iso = localDateTimeToIso(v.scheduled_for)
      if (!iso || new Date(iso).getTime() <= Date.now()) ctx.addIssue({ code: 'custom', path: ['scheduled_for'], message: 'validation.futureDate' })
    }
  })

type FormValues = z.infer<typeof schema>

function useOwnActiveAccounts(walletOnly?: boolean) {
  const filters = { status: 'ACTIVE' as const, page_size: 100, account_type: walletOnly ? ('WALLET' as const) : undefined }
  return useQuery({ queryKey: ['accounts', 'list', filters], queryFn: () => accountsApi.list(filters) })
}

export function AccountOption({ account }: { account: Account }) {
  const { t } = useTranslation()
  return (
    <span className="flex w-full items-center justify-between gap-3">
      <span className="truncate">
        {account.nickname || t(`accountType.${account.account_type}`)} <span className="font-mono text-xs text-muted-foreground">…{account.account_number.replace(/\s+/g, '').slice(-4)}</span>
      </span>
      <MoneyText amount={account.available_balance} currency={account.currency} className="text-xs text-muted-foreground" />
    </span>
  )
}

export function TransferForm({ walletOnly, defaultSourceId }: { walletOnly?: boolean; defaultSourceId?: string }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const scheduleId = useId()
  const accounts = useOwnActiveAccounts(walletOnly)
  const list = accounts.data?.items ?? []

  const form = useForm<FormValues>({
    resolver: zodResolver(schema),
    defaultValues: {
      source_account_id: defaultSourceId ?? '',
      destination_mode: 'number',
      destination_account_id: '',
      destination_account_number: '',
      amount: '',
      description: '',
      schedule: false,
      scheduled_for: '',
    },
  })
  const [sourceId, mode, destNumber, amount, schedule, destId] = useWatch({
    control: form.control,
    name: ['source_account_id', 'destination_mode', 'destination_account_number', 'amount', 'schedule', 'destination_account_id'],
  })
  const source = list.find((a) => a.id === sourceId)
  const normalized = normalizeAccountNumber(destNumber ?? '')
  const debouncedNumber = useDebouncedValue(normalized, 450)
  const lookup = useQuery({
    queryKey: ['accounts', 'lookup', debouncedNumber],
    queryFn: ({ signal }) => accountsApi.lookup(debouncedNumber, signal),
    enabled: mode === 'number' && debouncedNumber.length >= 6,
    retry: false,
    staleTime: 60_000,
  })

  // Destination currency: own account or the looked-up beneficiary. / Hedef para birimi.
  const destCurrency = mode === 'own' ? list.find((a) => a.id === destId)?.currency : lookup.data && debouncedNumber === normalized ? lookup.data.currency : undefined
  const fxNeeded = !!source && !!destCurrency && destCurrency !== source.currency
  const amountOk = !!amount && !validateAmount(amount)
  const fx = useFxQuote(source?.currency, destCurrency, amountOk ? normalizeAmount(amount) : undefined, fxNeeded && !schedule)

  const { mutation, info } = useIdempotentSubmit((payload: TransferRequest, key: string) => paymentsApi.transfer(payload, key), {
    onSuccess: (res) => {
      toastSuccess(t('transfer.accepted'), res.replayed ? t('idempotency.replayed') : t('transfer.acceptedHint'))
      void navigate(`/payments/${res.data.id}`)
    },
  })

  const toPayload = (v: FormValues): TransferRequest | null => {
    const src = list.find((a) => a.id === v.source_account_id)
    if (!src) return null
    const base = {
      source_account_id: src.id,
      amount: normalizeAmount(v.amount),
      currency: src.currency,
      description: v.description,
      scheduled_for: v.schedule ? localDateTimeToIso(v.scheduled_for) : null,
      ...(fxNeeded && fx.quote ? { fx_quote_id: fx.quote.id } : {}),
    }
    if (v.destination_mode === 'own') return { ...base, destination_account_id: v.destination_account_id }
    // Prefer the resolved id when the lookup matches the typed number; otherwise let the server resolve it.
    if (lookup.data && debouncedNumber === normalizeAccountNumber(v.destination_account_number)) return { ...base, destination_account_id: lookup.data.account_id }
    return { ...base, destination_account_number: normalizeAccountNumber(v.destination_account_number) }
  }

  // A rejected quote (used / expired / mismatch) is replaced right away. / Reddedilen teklif hemen yenilenir.
  const errorCode = isApiError(mutation.error) ? mutation.error.code : undefined
  const { refresh: refreshQuote } = fx
  useEffect(() => {
    if (errorCode === 'FX_QUOTE_EXPIRED' || errorCode === 'FX_QUOTE_INVALID') refreshQuote()
  }, [errorCode, refreshQuote])

  if (accounts.isPending) return <TableSkeleton rows={4} cols={1} />
  if (accounts.isError) return <ErrorState error={accounts.error} onRetry={() => void accounts.refetch()} compact />
  if (list.length === 0) return <EmptyState title={walletOnly ? t('wallets.noActive') : t('transfer.noActiveAccounts')} />

  const { errors } = form.formState
  const msg = (m?: string) => (m ? t(m) : undefined)
  const exceeds = source && amount && !validateAmount(amount) && compareAmounts(normalizeAmount(amount), source.available_balance) > 0
  const ownDestinations = list.filter((a) => a.id !== sourceId)
  const fxBlocked = fxNeeded && (schedule || isQuoteExpired(fx.quote))

  return (
    <form
      className="grid gap-6 lg:grid-cols-[1fr_320px]"
      noValidate
      onSubmit={form.handleSubmit((v) => {
        if (fxBlocked) {
          if (!schedule) fx.refresh()
          return
        }
        const payload = toPayload(v)
        if (payload) mutation.mutate(payload)
      })}
    >
      <div className="space-y-5">
        <FormField id="source" label={t('transfer.source')} error={msg(errors.source_account_id?.message)} required>
          <Controller
            control={form.control}
            name="source_account_id"
            render={({ field }) => (
              <Select value={field.value} onValueChange={field.onChange}>
                <SelectTrigger id="source" className="w-full" aria-invalid={!!errors.source_account_id}>
                  <SelectValue placeholder={t('transfer.selectAccount')} />
                </SelectTrigger>
                <SelectContent>
                  {list.map((a) => (
                    <SelectItem key={a.id} value={a.id}>
                      <AccountOption account={a} />
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            )}
          />
        </FormField>

        <div className="space-y-2">
          <Label>{t('transfer.destination')}</Label>
          <Controller
            control={form.control}
            name="destination_mode"
            render={({ field }) => (
              <Tabs value={field.value} onValueChange={field.onChange}>
                <TabsList>
                  <TabsTrigger value="number">{t('transfer.byNumber')}</TabsTrigger>
                  <TabsTrigger value="own">{walletOnly ? t('transfer.ownWallet') : t('transfer.ownAccount')}</TabsTrigger>
                </TabsList>
              </Tabs>
            )}
          />
          {mode === 'number' ? (
            <div className="space-y-2">
              <Input
                id="destination_number"
                aria-label={t('transfer.accountNumber')}
                placeholder="FF12 3456 7890 1234 56"
                className="font-mono"
                autoComplete="off"
                aria-invalid={!!errors.destination_account_number}
                {...form.register('destination_account_number')}
              />
              {errors.destination_account_number ? <p className="text-xs text-destructive">{msg(errors.destination_account_number.message)}</p> : null}
              {debouncedNumber.length >= 6 ? <AccountLookupPreview lookup={lookup.data} loading={lookup.isFetching} error={lookup.error} currency={source?.currency} sourceId={sourceId} walletOnly={walletOnly} /> : null}
            </div>
          ) : (
            <Controller
              control={form.control}
              name="destination_account_id"
              render={({ field }) => (
                <div className="space-y-1">
                  <Select value={field.value} onValueChange={field.onChange}>
                    <SelectTrigger className="w-full" aria-label={t('transfer.destination')} aria-invalid={!!errors.destination_account_id}>
                      <SelectValue placeholder={t('transfer.selectAccount')} />
                    </SelectTrigger>
                    <SelectContent>
                      {ownDestinations.map((a) => (
                        <SelectItem key={a.id} value={a.id}>
                          <AccountOption account={a} />
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  {ownDestinations.length === 0 ? <p className="text-xs text-muted-foreground">{t('transfer.noOtherSameCurrency')}</p> : null}
                  {errors.destination_account_id ? <p className="text-xs text-destructive">{msg(errors.destination_account_id.message)}</p> : null}
                </div>
              )}
            />
          )}
        </div>

        <FormField
          id="amount"
          label={source ? t('transfer.amountIn', { currency: source.currency }) : t('payment.amount')}
          error={msg(errors.amount?.message)}
          hint={source ? <span>{t('transfer.available')}: <MoneyText amount={source.available_balance} currency={source.currency} /></span> : t('transfer.amountHint')}
          required
        >
          <Input id="amount" inputMode="decimal" placeholder="0.00" autoComplete="off" className="tabular" aria-invalid={!!errors.amount} {...form.register('amount')} />
        </FormField>
        {exceeds ? <p className="-mt-3 text-xs text-amber-700 dark:text-amber-400">{t('transfer.warnings.exceedsAvailable')}</p> : null}
        {fxNeeded ? (
          schedule ? (
            <p className="rounded-lg border border-amber-300/60 bg-amber-50 p-3 text-xs text-amber-900 dark:border-amber-500/20 dark:bg-amber-500/10 dark:text-amber-200" role="alert">{t('fx.noSchedule')}</p>
          ) : (
            <FxQuotePanel quote={fx.quote} loading={fx.query.isFetching} error={fx.query.error} onRefresh={fx.refresh} hasAmount={amountOk} />
          )
        ) : null}

        <FormField id="description" label={t('payment.description')} error={msg(errors.description?.message)}>
          <Textarea id="description" rows={2} maxLength={140} {...form.register('description')} />
        </FormField>

        <div className="space-y-2 rounded-lg border p-3">
          <div className="flex items-center gap-2">
            <Controller control={form.control} name="schedule" render={({ field }) => <Switch id={scheduleId} checked={field.value} onCheckedChange={field.onChange} />} />
            <Label htmlFor={scheduleId} className="flex items-center gap-1.5">
              <CalendarClock className="size-4" /> {t('transfer.schedule')}
            </Label>
          </div>
          {schedule ? (
            <FormField id="scheduled_for" label={t('transfer.scheduledFor')} error={msg(errors.scheduled_for?.message)} hint={t('transfer.scheduleHint')}>
              <Input id="scheduled_for" type="datetime-local" className="w-64" {...form.register('scheduled_for')} />
            </FormField>
          ) : null}
        </div>

        <div className="flex items-center gap-3">
          <Button type="submit" disabled={mutation.isPending || (fxNeeded && !!schedule)}>
            {mutation.isPending ? <Loader2 className="animate-spin" /> : <Send />}
            {info.pendingRetry ? t('idempotency.retrySubmit') : schedule ? t('transfer.scheduleSubmit') : t('transfer.submit')}
          </Button>
        </div>
      </div>
      <aside className="space-y-4">
        <IdempotencyKeyBox info={info} />
        <div className="rounded-lg border p-3 text-xs text-muted-foreground">
          <p className="mb-1 font-medium text-foreground">{t('transfer.whatHappens')}</p>
          <p>{t('transfer.whatHappensBody')}</p>
        </div>
      </aside>
    </form>
  )
}
