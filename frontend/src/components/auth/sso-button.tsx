/**
 * "Sign in with <provider>" – starts the OIDC Authorization Code + PKCE flow (ADR-0012).
 * "<Sağlayıcı> ile giriş yap" – OIDC akışını başlatır. Hidden when single sign-on is not configured.
 */
import { useMutation, useQuery } from '@tanstack/react-query'
import { Loader2, ShieldCheck } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { authApi } from '@/api/services/identity'
import { Button } from '@/components/ui/button'

export const OIDC_CALLBACK_PATH = '/auth/callback'

export function SsoButton({ onError }: { onError?: (err: unknown) => void }) {
  const { t } = useTranslation()
  const config = useQuery({ queryKey: ['auth', 'oidc-config'], queryFn: authApi.oidcConfig, retry: false, staleTime: 300_000 })
  const start = useMutation({
    mutationFn: () => authApi.oidcStart(`${window.location.origin}${OIDC_CALLBACK_PATH}`),
    onSuccess: (res) => window.location.assign(res.authorization_url),
    onError,
    meta: { skipGlobalError: true },
  })
  if (!config.data?.enabled) return null
  const provider = config.data.provider
  return (
    <div className="mt-4 space-y-4">
      <div className="flex items-center gap-3 text-xs text-muted-foreground" aria-hidden>
        <span className="h-px flex-1 bg-border" />
        {t('auth.sso.or')}
        <span className="h-px flex-1 bg-border" />
      </div>
      <Button type="button" variant="outline" size="lg" className="w-full" disabled={start.isPending || start.isSuccess} onClick={() => start.mutate()}>
        {start.isPending || start.isSuccess ? <Loader2 className="animate-spin" /> : <ShieldCheck />}
        {start.isPending || start.isSuccess ? t('auth.sso.redirecting', { provider }) : t('auth.sso.button', { provider })}
      </Button>
    </div>
  )
}
