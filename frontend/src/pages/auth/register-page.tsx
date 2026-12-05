/** Registration page with live password-policy hints. / Canlı parola ipuçlarıyla kayıt sayfası. */
import { zodResolver } from '@hookform/resolvers/zod'
import { useMutation } from '@tanstack/react-query'
import { AlertCircle, Check, Circle, Loader2, UserPlus } from 'lucide-react'
import { Controller, useForm, useWatch } from 'react-hook-form'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { z } from 'zod'
import { describeError } from '@/api/errors'
import { LANGUAGES } from '@/api/types'
import { FormField } from '@/components/common/form-field'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { currentLanguage } from '@/i18n'
import { isStrongPassword, passwordChecks } from '@/lib/password'
import { cn } from '@/lib/utils'
import { useAuth } from '@/providers/auth-context'
import { AuthLayout } from './auth-layout'

const schema = z
  .object({
    first_name: z.string().trim().min(1, 'validation.required').max(100, 'validation.tooLong'),
    last_name: z.string().trim().min(1, 'validation.required').max(100, 'validation.tooLong'),
    email: z.string().trim().min(1, 'validation.required').email('validation.email'),
    phone: z
      .string()
      .trim()
      .refine((v) => v === '' || /^\+[1-9]\d{7,14}$/.test(v), 'validation.phone'),
    password: z.string().refine(isStrongPassword, 'validation.passwordPolicy'),
    confirm: z.string(),
    preferred_language: z.enum(LANGUAGES),
  })
  .refine((v) => v.password === v.confirm, { path: ['confirm'], message: 'validation.passwordMismatch' })

type FormValues = z.infer<typeof schema>

export default function RegisterPage() {
  const { t } = useTranslation()
  const { register: registerUser } = useAuth()
  const form = useForm<FormValues>({
    resolver: zodResolver(schema),
    defaultValues: { first_name: '', last_name: '', email: '', phone: '', password: '', confirm: '', preferred_language: currentLanguage() },
  })
  const password = useWatch({ control: form.control, name: 'password' })
  const mutation = useMutation({ mutationFn: registerUser, meta: { skipGlobalError: true } })
  const err = mutation.error ? describeError(mutation.error, t) : null
  const { errors } = form.formState
  const msg = (m?: string) => (m ? t(m) : undefined)

  return (
    <AuthLayout>
      <Card>
        <CardHeader>
          <CardTitle className="text-[28px] font-semibold">{t('auth.registerTitle')}</CardTitle>
          <CardDescription>{t('auth.registerSubtitle')}</CardDescription>
        </CardHeader>
        <CardContent>
          {err ? (
            <Alert variant="destructive" className="mb-4">
              <AlertCircle />
              <AlertTitle>{err.message}</AlertTitle>
              <AlertDescription>
                {err.fieldErrors.map((f) => (
                  <span key={f.field + f.message} className="block">
                    {f.field}: {f.message}
                  </span>
                ))}
                {err.correlationId ? <span className="block font-mono text-xs">{t('errors.correlationId')}: {err.correlationId}</span> : null}
              </AlertDescription>
            </Alert>
          ) : null}
          <form
            className="space-y-4"
            noValidate
            onSubmit={form.handleSubmit((v) =>
              mutation.mutate({
                email: v.email,
                password: v.password,
                first_name: v.first_name,
                last_name: v.last_name,
                phone: v.phone || undefined,
                preferred_language: v.preferred_language,
              }),
            )}
          >
            <div className="grid gap-4 sm:grid-cols-2">
              <FormField id="first_name" label={t('auth.firstName')} error={msg(errors.first_name?.message)} required>
                <Input id="first_name" autoComplete="given-name" aria-invalid={!!errors.first_name} {...form.register('first_name')} />
              </FormField>
              <FormField id="last_name" label={t('auth.lastName')} error={msg(errors.last_name?.message)} required>
                <Input id="last_name" autoComplete="family-name" aria-invalid={!!errors.last_name} {...form.register('last_name')} />
              </FormField>
            </div>
            <FormField id="email" label={t('auth.email')} error={msg(errors.email?.message)} required>
              <Input id="email" type="email" autoComplete="email" aria-invalid={!!errors.email} {...form.register('email')} />
            </FormField>
            <FormField id="phone" label={t('auth.phone')} error={msg(errors.phone?.message)} hint={t('auth.phoneHint')}>
              <Input id="phone" type="tel" autoComplete="tel" placeholder="+905551112233" aria-invalid={!!errors.phone} {...form.register('phone')} />
            </FormField>
            <FormField id="password" label={t('auth.password')} error={msg(errors.password?.message)} required>
              <Input id="password" type="password" autoComplete="new-password" aria-invalid={!!errors.password} aria-describedby="password-policy" {...form.register('password')} />
            </FormField>
            <ul id="password-policy" className="grid gap-1 text-xs sm:grid-cols-2" aria-label={t('auth.passwordPolicy')}>
              {passwordChecks(password ?? '').map((c) => (
                <li key={c.id} className={cn('flex items-center gap-1.5', c.ok ? 'text-emerald-700 dark:text-emerald-400' : 'text-muted-foreground')}>
                  {c.ok ? <Check className="size-3.5" aria-hidden /> : <Circle className="size-3" aria-hidden />}
                  {t(`auth.policy.${c.id}`)}
                  <span className="sr-only">{c.ok ? t('common.yes') : t('common.no')}</span>
                </li>
              ))}
            </ul>
            <FormField id="confirm" label={t('auth.confirmPassword')} error={msg(errors.confirm?.message)} required>
              <Input id="confirm" type="password" autoComplete="new-password" aria-invalid={!!errors.confirm} {...form.register('confirm')} />
            </FormField>
            <FormField id="preferred_language" label={t('auth.preferredLanguage')}>
              <Controller
                control={form.control}
                name="preferred_language"
                render={({ field }) => (
                  <Select value={field.value} onValueChange={field.onChange}>
                    <SelectTrigger id="preferred_language" className="w-full">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {LANGUAGES.map((l) => (
                        <SelectItem key={l} value={l}>
                          {t(`languages.${l}`)}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                )}
              />
            </FormField>
            <p className="text-xs text-muted-foreground">{t('auth.customerOnly')}</p>
            <Button type="submit" size="lg" className="w-full" disabled={mutation.isPending}>
              {mutation.isPending ? <Loader2 className="animate-spin" /> : <UserPlus />}
              {t('auth.register')}
            </Button>
          </form>
          <p className="mt-6 text-center text-sm text-muted-foreground">
            {t('auth.haveAccount')}{' '}
            <Link to="/login" className="font-medium text-primary hover:underline">
              {t('auth.loginLink')}
            </Link>
          </p>
        </CardContent>
      </Card>
    </AuthLayout>
  )
}
