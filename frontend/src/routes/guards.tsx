/**
 * Route guards: authentication and role checks.
 * Rota korumaları: kimlik doğrulama ve rol kontrolleri.
 */
import type { ReactNode } from 'react'
import { Navigate, Outlet, useLocation } from 'react-router'
import { FullPageSpinner } from '@/components/common/full-page-spinner'
import { ForbiddenState } from '@/components/common/forbidden-state'
import { canAccessRoute, type RouteId } from '@/lib/permissions'
import { useAuth } from '@/providers/auth-context'

/** Requires a signed-in user; otherwise redirects to /login and remembers the target. */
export function RequireAuth({ children }: { children?: ReactNode }) {
  const { status, endedByLogout } = useAuth()
  const location = useLocation()
  if (status === 'loading') return <FullPageSpinner />
  if (status !== 'authenticated') {
    // After an explicit logout never return to the previous page (another user may sign in next).
    return <Navigate to="/login" replace state={endedByLogout ? null : { from: `${location.pathname}${location.search}` }} />
  }
  return children ?? <Outlet />
}

/** Requires the current role to be allowed on `route` (ARCHITECTURE.md §10.3). */
export function RequireRole({ route, children }: { route: RouteId; children?: ReactNode }) {
  const { user } = useAuth()
  if (!canAccessRoute(user?.role, route)) return <ForbiddenState />
  return children ?? <Outlet />
}

/** Login/registration pages: signed-in users are sent to the dashboard. */
export function GuestOnly({ children }: { children?: ReactNode }) {
  const { status } = useAuth()
  const location = useLocation()
  if (status === 'loading') return <FullPageSpinner />
  if (status === 'authenticated') {
    const from = (location.state as { from?: string } | null)?.from
    return <Navigate to={from && from !== '/login' ? from : '/dashboard'} replace />
  }
  return children ?? <Outlet />
}
