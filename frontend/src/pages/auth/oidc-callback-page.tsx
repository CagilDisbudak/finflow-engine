/**
 * Single sign-on callback: exchanges the provider's code for a FinFlow session (ADR-0012).
 * Tek oturum açma dönüşü: sağlayıcının kodunu FinFlow oturumuna çevirir. Once signed in, GuestOnly sends the
 * user to the dashboard.
 */
import { AlertCircle, Loader2 } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { describeError } from '@/api/errors'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Card, CardContent } from '@/components/ui/card'
import { useAuth } from '@/providers/auth-context'
import { AuthLayout } from './auth-layout'

export default function OidcCallbackPage() {
  const { t } = useTranslation()
  const { loginWithOidc } = useAuth()
  const [params] = useSearchParams()
  const code = params.get('code')
  const state = params.get('state')
  const providerError = params.get('error_description') ?? params.get('error')
  const [error, setError] = useState<string | null>(null)
  const started = useRef(false)

  useEffect(() => {
    // The code is single use: never exchange it twice (StrictMode runs effects twice in development).
    // Kod tek kullanımlıktır: iki kez takas edilmez.
    if (started.current || providerError || !code || !state) return
    started.current = true
    loginWithOidc(code, state).catch((err: unknown) => setError(describeError(err, t).message))
  }, [code, state, providerError, loginWithOidc, t])

  const message = providerError
    ? t('auth.sso.providerError', { error: providerError })
    : !code || !state
      ? t('auth.sso.missing')
      : error
  return (
    <AuthLayout>
      <Card>
        <CardContent className="py-8">
          {message ? (
            <Alert variant="destructive">
              <AlertCircle />
              <AlertTitle>{t('auth.sso.failed')}</AlertTitle>
              <AlertDescription>
                <p>{message}</p>
                <Link to="/login" className="mt-2 inline-block font-medium underline">
                  {t('auth.sso.back')}
                </Link>
              </AlertDescription>
            </Alert>
          ) : (
            <p className="flex items-center justify-center gap-2 text-sm text-muted-foreground" role="status">
              <Loader2 className="size-4 animate-spin" aria-hidden /> {t('auth.sso.completing')}
            </p>
          )}
        </CardContent>
      </Card>
    </AuthLayout>
  )
}
