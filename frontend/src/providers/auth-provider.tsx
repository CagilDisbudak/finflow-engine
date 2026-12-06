/**
 * Authentication state: bootstrap from the stored refresh token, login, register, logout.
 * Kimlik doğrulama durumu: kayıtlı yenileme token'ı ile açılış, giriş, kayıt, çıkış.
 */
import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { toast } from 'sonner'
import { onSessionExpired } from '@/api/client'
import { isApiError } from '@/api/errors'
import { authApi } from '@/api/services/identity'
import { tokenStore } from '@/api/tokens'
import type { AuthResponse, LoginRequest, RegisterRequest, User } from '@/api/types'
import i18n, { isLanguage, setLanguage, storedLanguage } from '@/i18n'
import { AuthContext, type AuthContextValue, type AuthStatus } from './auth-context'

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient()
  const [user, setUser] = useState<User | null>(null)
  const [status, setStatus] = useState<AuthStatus>(() => (tokenStore.getRefresh() ? 'loading' : 'anonymous'))
  const [bootstrapError, setBootstrapError] = useState<unknown>(null)
  const [endedByLogout, setEndedByLogout] = useState(false)
  const bootstrapped = useRef(false)

  const applySession = useCallback((res: AuthResponse) => {
    tokenStore.setAccess(res.tokens.access)
    tokenStore.setRefresh(res.tokens.refresh)
    setUser(res.user)
    setStatus('authenticated')
    setBootstrapError(null)
    setEndedByLogout(false)
    // Adopt the profile language only if the user never picked one explicitly on this device.
    if (!storedLanguage() && isLanguage(res.user.preferred_language)) setLanguage(res.user.preferred_language)
  }, [])

  // Restore the session after a reload (access token is memory-only).
  useEffect(() => {
    if (bootstrapped.current) return
    bootstrapped.current = true
    if (!tokenStore.getRefresh()) return
    let cancelled = false
    ;(async () => {
      try {
        await authApi.refresh()
        const me = await authApi.me()
        if (!cancelled) {
          setUser(me)
          setStatus('authenticated')
        }
      } catch (err) {
        if (cancelled) return
        if (!isApiError(err) || err.code !== 'SESSION_EXPIRED') setBootstrapError(err)
        setUser(null)
        setStatus('anonymous')
      }
    })()
    return () => {
      cancelled = true
    }
  }, [])

  // Refresh token rejected anywhere → end the session.
  useEffect(
    () =>
      onSessionExpired(() => {
        setUser((prev) => {
          if (prev) toast.warning(i18n.t('auth.sessionExpired'))
          return null
        })
        setStatus('anonymous')
        queryClient.clear()
      }),
    [queryClient],
  )

  const login = useCallback(
    async (body: LoginRequest) => {
      const res = await authApi.login(body)
      applySession(res)
      return res.user
    },
    [applySession],
  )

  const loginWithOidc = useCallback(
    async (code: string, state: string) => {
      const res = await authApi.oidcCallback(code, state)
      applySession(res)
      return res.user
    },
    [applySession],
  )

  const register = useCallback(
    async (body: RegisterRequest) => {
      const res = await authApi.register(body)
      applySession(res)
      return res.user
    },
    [applySession],
  )

  const logout = useCallback(async () => {
    const refresh = tokenStore.getRefresh()
    try {
      if (refresh) await authApi.logout(refresh)
    } catch {
      /* best effort: the refresh token is dropped locally anyway */
    } finally {
      tokenStore.clear()
      setEndedByLogout(true)
      setUser(null)
      setStatus('anonymous')
      queryClient.clear()
    }
  }, [queryClient])

  const value = useMemo<AuthContextValue>(
    () => ({ user, status, bootstrapError, endedByLogout, login, loginWithOidc, register, logout, setUser }),
    [user, status, bootstrapError, endedByLogout, login, loginWithOidc, register, logout],
  )

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}
