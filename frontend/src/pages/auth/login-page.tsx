/** Login page / Giriş sayfası */
import { zodResolver } from '@hookform/resolvers/zod'
import { useMutation } from '@tanstack/react-query'
import { AlertCircle, Loader2, LogIn } from 'lucide-react'
import { useForm } from 'react-hook-form'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { z } from 'zod'
import { describeError } from '@/api/errors'
import { FormField } from '@/components/common/form-field'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { useAuth } from '@/providers/auth-context'
import { AuthLayout } from './auth-layout'

const schema = z.object({
  email: z.string().trim().min(1, 'validation.required').email('validation.email'),
  password: z.string().min(1, 'validation.required'),
})
type FormValues = z.infer<typeof schema>

export default function LoginPage() {
  const { t } = useTranslation()
  const { login, bootstrapError } = useAuth()
  const form = useForm<FormValues>({ resolver: zodResolver(schema), defaultValues: { email: '', password: '' } })
  const mutation = useMutation({ mutationFn: login, meta: { skipGlobalError: true } })
  const err = mutation.error ? describeError(mutation.error, t) : null
  const { errors } = form.formState

  return (
    <AuthLayout>
      <Card>
        <CardHeader>
          <CardTitle className="text-[28px] font-semibold">{t('auth.loginTitle')}</CardTitle>
          <CardDescription>{t('auth.loginSubtitle')}</CardDescription>
        </CardHeader>
        <CardContent>
          {bootstrapError && !err ? (
            <Alert className="mb-4">
              <AlertCircle />
              <AlertTitle>{t('auth.restoreFailed')}</AlertTitle>
              <AlertDescription>{describeError(bootstrapError, t).message}</AlertDescription>
            </Alert>
          ) : null}
          {err ? (
            <Alert variant="destructive" className="mb-4">
              <AlertCircle />
              <AlertTitle>{err.message}</AlertTitle>
              {err.correlationId ? (
                <AlertDescription className="font-mono text-xs">
                  {t('errors.correlationId')}: {err.correlationId}
                </AlertDescription>
              ) : null}
            </Alert>
          ) : null}
          <form className="space-y-4" noValidate onSubmit={form.handleSubmit((v) => mutation.mutate(v))}>
            <FormField id="email" label={t('auth.email')} error={errors.email?.message && t(errors.email.message)} required>
              <Input id="email" type="email" autoComplete="username" aria-invalid={!!errors.email} {...form.register('email')} />
            </FormField>
            <FormField id="password" label={t('auth.password')} error={errors.password?.message && t(errors.password.message)} required>
              <Input id="password" type="password" autoComplete="current-password" aria-invalid={!!errors.password} {...form.register('password')} />
            </FormField>
            <Button type="submit" size="lg" className="w-full" disabled={mutation.isPending}>
              {mutation.isPending ? <Loader2 className="animate-spin" /> : <LogIn />}
              {t('auth.login')}
            </Button>
          </form>
          <p className="mt-6 text-center text-sm text-muted-foreground">
            {t('auth.noAccount')}{' '}
            <Link to="/register" className="font-medium text-primary hover:underline">
              {t('auth.registerLink')}
            </Link>
          </p>
          <p className="mt-2 text-center text-xs text-muted-foreground">{t('auth.lockoutHint')}</p>
        </CardContent>
      </Card>
    </AuthLayout>
  )
}
