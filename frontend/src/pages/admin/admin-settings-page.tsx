/**
 * Admin settings: users & roles, system settings, fraud thresholds (ADMIN only).
 * Yönetici ayarları: kullanıcılar ve roller, sistem ayarları, dolandırıcılık eşikleri.
 *
 * Data: GET/POST /users, PATCH /users/{id}; GET /admin/settings, PUT /admin/settings/{key};
 * GET/PUT /fraud/settings
 */
import { zodResolver } from '@hookform/resolvers/zod'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Loader2, Save, Settings, UserPlus } from 'lucide-react'
import { useId, useState } from 'react'
import { Controller, useForm } from 'react-hook-form'
import { useTranslation } from 'react-i18next'
import { z } from 'zod'
import { fraudApi } from '@/api/services/fraud'
import { adminSettingsApi, usersApi } from '@/api/services/identity'
import { ROLES, type AdminSetting, type FraudSettings, type Role, type User } from '@/api/types'
import { FilterBar, SearchInput, SelectFilter } from '@/components/common/filters'
import { FormField } from '@/components/common/form-field'
import { FxPositionCard, FxRatesCard } from '@/components/fx/fx-admin'
import { PageHeader } from '@/components/common/page-header'
import { Pagination } from '@/components/common/pagination'
import { EmptyState, QueryState, TableSkeleton } from '@/components/common/states'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Textarea } from '@/components/ui/textarea'
import { useListParams } from '@/hooks/use-list-params'
import { formatDateTime } from '@/lib/format'
import { normalizeAmount, validateAmount } from '@/lib/money'
import { isStrongPassword } from '@/lib/password'
import { toastSuccess } from '@/lib/toast'
import { useAuth } from '@/providers/auth-context'

const STAFF_CREATABLE: Role[] = ['OPERATOR', 'FRAUD_ANALYST', 'AUDITOR', 'ADMIN']

const staffSchema = z.object({
  first_name: z.string().trim().min(1, 'validation.required'),
  last_name: z.string().trim().min(1, 'validation.required'),
  email: z.string().trim().min(1, 'validation.required').email('validation.email'),
  password: z.string().refine(isStrongPassword, 'validation.passwordPolicy'),
  role: z.enum(['OPERATOR', 'FRAUD_ANALYST', 'AUDITOR', 'ADMIN']),
})
type StaffValues = z.infer<typeof staffSchema>

function CreateStaffDialog() {
  const { t } = useTranslation()
  const qc = useQueryClient()
  const [open, setOpen] = useState(false)
  const form = useForm<StaffValues>({ resolver: zodResolver(staffSchema), defaultValues: { first_name: '', last_name: '', email: '', password: '', role: 'OPERATOR' } })
  const create = useMutation({
    mutationFn: usersApi.create,
    onSuccess: (u) => {
      toastSuccess(t('admin.userCreated'), u.email)
      void qc.invalidateQueries({ queryKey: ['users'] })
      setOpen(false)
      form.reset()
    },
  })
  const e = form.formState.errors
  const msg = (m?: string) => (m ? t(m) : undefined)
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button>
          <UserPlus /> {t('admin.createStaff')}
        </Button>
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t('admin.createStaff')}</DialogTitle>
          <DialogDescription>{t('admin.createStaffHint')}</DialogDescription>
        </DialogHeader>
        <form className="space-y-4" noValidate onSubmit={form.handleSubmit((v) => create.mutate(v))}>
          <div className="grid gap-4 sm:grid-cols-2">
            <FormField id="s-first" label={t('auth.firstName')} error={msg(e.first_name?.message)} required>
              <Input id="s-first" {...form.register('first_name')} />
            </FormField>
            <FormField id="s-last" label={t('auth.lastName')} error={msg(e.last_name?.message)} required>
              <Input id="s-last" {...form.register('last_name')} />
            </FormField>
          </div>
          <FormField id="s-email" label={t('auth.email')} error={msg(e.email?.message)} required>
            <Input id="s-email" type="email" autoComplete="off" {...form.register('email')} />
          </FormField>
          <FormField id="s-password" label={t('auth.password')} error={msg(e.password?.message)} hint={t('auth.passwordPolicyShort')} required>
            <Input id="s-password" type="password" autoComplete="new-password" {...form.register('password')} />
          </FormField>
          <FormField id="s-role" label={t('admin.role')} required>
            <Controller
              control={form.control}
              name="role"
              render={({ field }) => (
                <Select value={field.value} onValueChange={field.onChange}>
                  <SelectTrigger id="s-role" className="w-full">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {STAFF_CREATABLE.map((r) => (
                      <SelectItem key={r} value={r}>
                        {t(`roles.${r}`)}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              )}
            />
          </FormField>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => setOpen(false)}>
              {t('common.cancel')}
            </Button>
            <Button type="submit" disabled={create.isPending}>
              {create.isPending ? <Loader2 className="animate-spin" /> : <UserPlus />} {t('common.create')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

function UsersTab() {
  const { t, i18n } = useTranslation()
  const qc = useQueryClient()
  const { user: me } = useAuth()
  const { values, page, pageSize, set, setPage, setPageSize, reset } = useListParams(['search', 'role', 'tab'] as const)
  const filters = { page, page_size: pageSize, search: values.search, role: (values.role || undefined) as Role | undefined }
  const query = useQuery({ queryKey: ['users', filters], queryFn: () => usersApi.list(filters), placeholderData: (p) => p })
  const update = useMutation({
    mutationFn: ({ id, body }: { id: string; body: { role?: Role; is_active?: boolean } }) => usersApi.update(id, body),
    onSuccess: () => {
      toastSuccess(t('admin.userUpdated'))
      void qc.invalidateQueries({ queryKey: ['users'] })
    },
  })
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">{t('admin.users')}</CardTitle>
        <CardDescription>{t('admin.usersHint')}</CardDescription>
      </CardHeader>
      <CardContent>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <FilterBar onReset={() => reset()}>
            <SearchInput value={values.search} onChange={(v) => set({ search: v })} />
            <SelectFilter label={t('admin.role')} value={values.role} onChange={(v) => set({ role: v })} options={ROLES.map((r) => ({ value: r, label: t(`roles.${r}`) }))} />
          </FilterBar>
          <CreateStaffDialog />
        </div>
        <QueryState query={query} isEmpty={(d) => d.items.length === 0} empty={<EmptyState title={t('admin.noUsers')} />}>
          {(d) => (
            <>
              <div className="overflow-x-auto">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>{t('admin.name')}</TableHead>
                      <TableHead>{t('auth.email')}</TableHead>
                      <TableHead>{t('admin.role')}</TableHead>
                      <TableHead>{t('admin.active')}</TableHead>
                      <TableHead>{t('common.createdAt')}</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {d.items.map((u: User) => {
                      const self = u.id === me?.id
                      return (
                        <TableRow key={u.id}>
                          <TableCell className="font-medium">
                            {u.first_name} {u.last_name} {self ? <Badge variant="secondary">{t('admin.you')}</Badge> : null}
                          </TableCell>
                          <TableCell className="text-sm">{u.email}</TableCell>
                          <TableCell>
                            <Select value={u.role} disabled={self || update.isPending} onValueChange={(v) => update.mutate({ id: u.id, body: { role: v as Role } })}>
                              <SelectTrigger size="sm" className="w-40" aria-label={t('admin.changeRole', { email: u.email })}>
                                <SelectValue />
                              </SelectTrigger>
                              <SelectContent>
                                {ROLES.map((r) => (
                                  <SelectItem key={r} value={r}>
                                    {t(`roles.${r}`)}
                                  </SelectItem>
                                ))}
                              </SelectContent>
                            </Select>
                          </TableCell>
                          <TableCell>
                            <Switch checked={u.is_active !== false} disabled={self || update.isPending} onCheckedChange={(v) => update.mutate({ id: u.id, body: { is_active: v } })} aria-label={t('admin.toggleActive', { email: u.email })} />
                          </TableCell>
                          <TableCell className="text-xs tabular">{formatDateTime(u.created_at, i18n.language)}</TableCell>
                        </TableRow>
                      )
                    })}
                  </TableBody>
                </Table>
              </div>
              <Pagination page={d.page} pageSize={d.page_size} total={d.total} totalPages={d.total_pages} onPageChange={setPage} onPageSizeChange={setPageSize} />
            </>
          )}
        </QueryState>
      </CardContent>
    </Card>
  )
}

function SettingEditor({ setting }: { setting: AdminSetting }) {
  const { t, i18n } = useTranslation()
  const qc = useQueryClient()
  const id = useId()
  const [text, setText] = useState(() => JSON.stringify(setting.value, null, 2))
  let parseError: string | null = null
  try {
    JSON.parse(text)
  } catch (e) {
    parseError = e instanceof Error ? e.message : String(e)
  }
  const save = useMutation({
    mutationFn: () => adminSettingsApi.update(setting.key, JSON.parse(text) as unknown),
    onSuccess: () => {
      toastSuccess(t('admin.settingSaved', { key: setting.key }))
      void qc.invalidateQueries({ queryKey: ['admin', 'settings'] })
    },
  })
  const dirty = text !== JSON.stringify(setting.value, null, 2)
  return (
    <div className="space-y-2 rounded-lg border p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <Label htmlFor={id} className="font-mono text-sm">
            {setting.key}
          </Label>
          <p className="text-xs text-muted-foreground">{setting.description}</p>
        </div>
        <p className="text-xs text-muted-foreground">
          {setting.updated_at ? t('admin.lastUpdated', { time: formatDateTime(setting.updated_at, i18n.language), by: setting.updated_by ?? '—' }) : null}
        </p>
      </div>
      <Textarea id={id} value={text} onChange={(e) => setText(e.target.value)} rows={Math.min(10, Math.max(3, text.split('\n').length))} className="font-mono text-xs" aria-invalid={!!parseError} spellCheck={false} />
      {parseError ? <p className="text-xs text-destructive">{t('admin.invalidJson', { error: parseError })}</p> : null}
      <div className="flex justify-end">
        <Button size="sm" onClick={() => save.mutate()} disabled={!!parseError || !dirty || save.isPending}>
          {save.isPending ? <Loader2 className="animate-spin" /> : <Save />} {t('common.save')}
        </Button>
      </div>
    </div>
  )
}

function SystemSettingsTab() {
  const { t } = useTranslation()
  const query = useQuery({ queryKey: ['admin', 'settings'], queryFn: adminSettingsApi.list })
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">{t('admin.systemSettings')}</CardTitle>
        <CardDescription>{t('admin.systemSettingsHint')}</CardDescription>
      </CardHeader>
      <CardContent>
        <QueryState query={query} isEmpty={(d) => d.items.length === 0} empty={<EmptyState title={t('admin.noSettings')} />}>
          {(d) => (
            <div className="space-y-4">
              {d.items.map((s) => (
                <SettingEditor key={`${s.key}-${s.updated_at ?? ''}`} setting={s} />
              ))}
            </div>
          )}
        </QueryState>
      </CardContent>
    </Card>
  )
}

const int = (min: number, max: number) => z.coerce.number<string | number>().int('validation.integer').min(min, 'validation.range').max(max, 'validation.range')

const fraudSchema = z
  .object({
    medium_threshold: int(0, 100),
    high_threshold: int(0, 100),
    critical_threshold: int(0, 100),
    large_amount: z.string().refine((v) => validateAmount(v) === null, 'validation.amount.format'),
    velocity_window_minutes: int(1, 1440),
    velocity_max_count: int(1, 1000),
    llm_enabled: z.boolean(),
  })
  .refine((v) => v.medium_threshold < v.high_threshold && v.high_threshold < v.critical_threshold, { path: ['high_threshold'], message: 'admin.thresholdOrder' })

type FraudFormInput = z.input<typeof fraudSchema>
type FraudFormOutput = z.output<typeof fraudSchema>

function FraudSettingsForm({ settings }: { settings: FraudSettings }) {
  const { t } = useTranslation()
  const qc = useQueryClient()
  const llmId = useId()
  const form = useForm<FraudFormInput, unknown, FraudFormOutput>({ resolver: zodResolver(fraudSchema), defaultValues: settings })
  const save = useMutation({
    mutationFn: (v: FraudFormOutput) => fraudApi.updateSettings({ ...v, large_amount: normalizeAmount(v.large_amount) }),
    onSuccess: (s) => {
      toastSuccess(t('admin.fraudSaved'))
      qc.setQueryData(['fraud', 'settings'], s)
      void qc.invalidateQueries({ queryKey: ['fraud', 'settings'] })
    },
  })
  const e = form.formState.errors
  const msg = (m?: string) => (m ? t(m, { min: 0, max: 100 }) : undefined)
  const numberField = (name: 'medium_threshold' | 'high_threshold' | 'critical_threshold' | 'velocity_window_minutes' | 'velocity_max_count', label: string, hint?: string) => (
    <FormField id={`f-${name}`} label={label} error={msg(e[name]?.message)} hint={hint}>
      <Input id={`f-${name}`} type="number" inputMode="numeric" {...form.register(name)} className="tabular" />
    </FormField>
  )
  return (
    <form className="space-y-6" noValidate onSubmit={form.handleSubmit((v) => save.mutate(v))}>
      <div className="grid gap-4 sm:grid-cols-3">
        {numberField('medium_threshold', t('admin.fraud.medium'), t('admin.fraud.scoreHint'))}
        {numberField('high_threshold', t('admin.fraud.high'), t('admin.fraud.scoreHint'))}
        {numberField('critical_threshold', t('admin.fraud.critical'), t('admin.fraud.scoreHint'))}
      </div>
      <div className="grid gap-4 sm:grid-cols-3">
        <FormField id="f-large" label={t('admin.fraud.largeAmount')} error={msg(e.large_amount?.message)} hint={t('admin.fraud.largeAmountHint')}>
          <Input id="f-large" inputMode="decimal" className="tabular" {...form.register('large_amount')} />
        </FormField>
        {numberField('velocity_window_minutes', t('admin.fraud.velocityWindow'))}
        {numberField('velocity_max_count', t('admin.fraud.velocityMax'))}
      </div>
      <div className="flex items-center gap-3 rounded-lg border p-3">
        <Controller control={form.control} name="llm_enabled" render={({ field }) => <Switch id={llmId} checked={field.value} onCheckedChange={field.onChange} />} />
        <div>
          <Label htmlFor={llmId}>{t('admin.fraud.llmEnabled')}</Label>
          <p className="text-xs text-muted-foreground">{t('admin.fraud.llmHint')}</p>
        </div>
      </div>
      <Button type="submit" disabled={save.isPending}>
        {save.isPending ? <Loader2 className="animate-spin" /> : <Save />} {t('common.save')}
      </Button>
    </form>
  )
}

function FraudSettingsTab() {
  const { t } = useTranslation()
  const query = useQuery({ queryKey: ['fraud', 'settings'], queryFn: fraudApi.settings })
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">{t('admin.fraudThresholds')}</CardTitle>
        <CardDescription>{t('admin.fraudThresholdsHint')}</CardDescription>
      </CardHeader>
      <CardContent>
        <QueryState query={query} loading={<TableSkeleton rows={3} cols={3} />}>
          {(s) => <FraudSettingsForm key={JSON.stringify(s)} settings={s} />}
        </QueryState>
      </CardContent>
    </Card>
  )
}

export default function AdminSettingsPage() {
  const { t } = useTranslation()
  const { values, set } = useListParams(['tab'] as const)
  const tab = values.tab || 'users'
  return (
    <div>
      <PageHeader icon={<Settings />} title={t('admin.title')} description={t('admin.subtitle')} />
      <Tabs value={tab} onValueChange={(v) => set({ tab: v === 'users' ? '' : v })}>
        <TabsList>
          <TabsTrigger value="users">{t('admin.users')}</TabsTrigger>
          <TabsTrigger value="system">{t('admin.systemSettings')}</TabsTrigger>
          <TabsTrigger value="fraud">{t('admin.fraudThresholds')}</TabsTrigger>
          <TabsTrigger value="fx">{t('fx.rates')}</TabsTrigger>
        </TabsList>
        <TabsContent value="users">
          <UsersTab />
        </TabsContent>
        <TabsContent value="system">
          <SystemSettingsTab />
        </TabsContent>
        <TabsContent value="fraud">
          <FraudSettingsTab />
        </TabsContent>
        <TabsContent value="fx" className="space-y-6">
          <FxRatesCard />
          <FxPositionCard canRevalue />
        </TabsContent>
      </Tabs>
    </div>
  )
}
