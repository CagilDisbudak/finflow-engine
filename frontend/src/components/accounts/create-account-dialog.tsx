/** Open a new account or wallet (POST /accounts, CUSTOMER). / Yeni hesap veya cüzdan açma. */
import { zodResolver } from '@hookform/resolvers/zod'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Loader2, Plus } from 'lucide-react'
import { useState } from 'react'
import { Controller, useForm } from 'react-hook-form'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { z } from 'zod'
import { accountsApi } from '@/api/services/accounts'
import { ACCOUNT_TYPES, CURRENCIES, type AccountType } from '@/api/types'
import { FormField } from '@/components/common/form-field'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { toastSuccess } from '@/lib/toast'

const schema = z.object({
  account_type: z.enum(ACCOUNT_TYPES),
  currency: z.enum(CURRENCIES),
  nickname: z.string().trim().max(50, 'validation.tooLong'),
  tenant: z.string().optional(),
})
type FormValues = z.infer<typeof schema>

export function CreateAccountDialog({ fixedType, triggerLabel }: { fixedType?: AccountType; triggerLabel?: string }) {
  const { t } = useTranslation()
  const qc = useQueryClient()
  const navigate = useNavigate()
  const [open, setOpen] = useState(false)
  const form = useForm<FormValues>({ resolver: zodResolver(schema), defaultValues: { account_type: fixedType ?? 'CHECKING', currency: 'USD', nickname: '' } })
  // Shown only when the group has more than one entity (ADR-0015). / Grupta birden çok şirket varsa gösterilir.
  const tenants = useQuery({ queryKey: ['accounts', 'tenants'], queryFn: accountsApi.tenants, enabled: open, staleTime: 300_000 })
  const mutation = useMutation({
    mutationFn: (v: FormValues) =>
      accountsApi.create({ account_type: v.account_type, currency: v.currency, nickname: v.nickname || undefined, tenant: v.tenant || undefined }),
    onSuccess: (account) => {
      toastSuccess(t('accounts.created'), account.account_number)
      void qc.invalidateQueries({ queryKey: ['accounts'] })
      setOpen(false)
      form.reset()
      void navigate(`/accounts/${account.id}`)
    },
  })
  const nicknameError = form.formState.errors.nickname?.message
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button>
          <Plus /> {triggerLabel ?? t('accounts.create')}
        </Button>
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{fixedType === 'WALLET' ? t('wallets.create') : t('accounts.create')}</DialogTitle>
          <DialogDescription>{t('accounts.createHint')}</DialogDescription>
        </DialogHeader>
        <form className="space-y-4" onSubmit={form.handleSubmit((v) => mutation.mutate(v))} noValidate>
          {!fixedType ? (
            <FormField id="account_type" label={t('accounts.type')}>
              <Controller
                control={form.control}
                name="account_type"
                render={({ field }) => (
                  <Select value={field.value} onValueChange={field.onChange}>
                    <SelectTrigger id="account_type" className="w-full">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {ACCOUNT_TYPES.map((a) => (
                        <SelectItem key={a} value={a}>
                          {t(`accountType.${a}`)}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                )}
              />
            </FormField>
          ) : null}
          <FormField id="currency" label={t('common.currency')}>
            <Controller
              control={form.control}
              name="currency"
              render={({ field }) => (
                <Select value={field.value} onValueChange={field.onChange}>
                  <SelectTrigger id="currency" className="w-full">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {CURRENCIES.map((c) => (
                      <SelectItem key={c} value={c}>
                        {c} – {t(`currencies.${c}`)}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              )}
            />
          </FormField>
          {tenants.data && tenants.data.items.length > 1 ? (
            <FormField id="tenant" label={t('accounts.tenant')} hint={t('accounts.tenantHint')}>
              <Controller
                control={form.control}
                name="tenant"
                render={({ field }) => (
                  <Select value={field.value ?? tenants.data.default} onValueChange={field.onChange}>
                    <SelectTrigger id="tenant" className="w-full">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {tenants.data.items.map((tn) => (
                        <SelectItem key={tn} value={tn}>
                          {tn}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                )}
              />
            </FormField>
          ) : null}
          <FormField id="nickname" label={t('accounts.nickname')} error={nicknameError && t(nicknameError)}>
            <Input id="nickname" maxLength={50} {...form.register('nickname')} />
          </FormField>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => setOpen(false)}>
              {t('common.cancel')}
            </Button>
            <Button type="submit" disabled={mutation.isPending}>
              {mutation.isPending ? <Loader2 className="animate-spin" /> : <Plus />} {t('common.create')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
