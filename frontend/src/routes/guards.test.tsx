import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import { ROLES, type Role, type User } from '@/api/types'
import { canAccessRoute, ROUTE_ACCESS, type RouteId } from '@/lib/permissions'
import { AuthContext, type AuthContextValue, type AuthStatus } from '@/providers/auth-context'
import { GuestOnly, RequireAuth, RequireRole } from './guards'
import { navForRole } from './nav'

function userWith(role: Role): User {
  return { id: 'u1', email: 'u@example.test', first_name: 'U', last_name: 'Ser', role, preferred_language: 'en', created_at: '2026-01-01T00:00:00Z' }
}

function renderAt(path: string, user: User | null, status: AuthStatus = user ? 'authenticated' : 'anonymous') {
  const value: AuthContextValue = { user, status, bootstrapError: null, endedByLogout: false, login: vi.fn(), loginWithOidc: vi.fn(), register: vi.fn(), logout: vi.fn(), setUser: vi.fn() }
  return render(
    <AuthContext.Provider value={value}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route
            path="/login"
            element={
              <GuestOnly>
                <p>login page</p>
              </GuestOnly>
            }
          />
          <Route element={<RequireAuth />}>
            <Route path="/dashboard" element={<p>dashboard page</p>} />
            {(Object.keys(ROUTE_ACCESS) as RouteId[]).map((r) => (
              <Route
                key={r}
                path={`/r/${r}`}
                element={
                  <RequireRole route={r}>
                    <p>{r} page</p>
                  </RequireRole>
                }
              />
            ))}
          </Route>
        </Routes>
      </MemoryRouter>
    </AuthContext.Provider>,
  )
}

describe('route guards', () => {
  it('redirects anonymous users to /login', () => {
    renderAt('/r/audit', null)
    expect(screen.getByText('login page')).toBeInTheDocument()
  })

  it('shows a spinner while the session is being restored', () => {
    renderAt('/r/audit', null, 'loading')
    expect(screen.getByRole('status')).toBeInTheDocument()
  })

  it('sends signed-in users away from /login', () => {
    renderAt('/login', userWith('CUSTOMER'))
    expect(screen.getByText('dashboard page')).toBeInTheDocument()
  })

  it('blocks a CUSTOMER from staff pages', () => {
    for (const r of ['audit', 'events', 'health', 'fraud', 'reconciliation', 'adminSettings', 'simulations'] as RouteId[]) {
      const { unmount } = renderAt(`/r/${r}`, userWith('CUSTOMER'))
      expect(screen.getByTestId('forbidden')).toBeInTheDocument()
      unmount()
    }
  })

  it('lets an AUDITOR read audit logs but not run simulations', () => {
    const a = renderAt('/r/audit', userWith('AUDITOR'))
    expect(screen.getByText('audit page')).toBeInTheDocument()
    a.unmount()
    renderAt('/r/simulations', userWith('AUDITOR'))
    expect(screen.getByTestId('forbidden')).toBeInTheDocument()
  })

  it('lets ADMIN open admin settings and simulations', () => {
    const a = renderAt('/r/adminSettings', userWith('ADMIN'))
    expect(screen.getByText('adminSettings page')).toBeInTheDocument()
    a.unmount()
    renderAt('/r/simulations', userWith('ADMIN'))
    expect(screen.getByText('simulations page')).toBeInTheDocument()
  })
})

describe('authorization matrix (ARCHITECTURE §10.3)', () => {
  const expectations: Record<RouteId, Role[]> = {
    dashboard: [...ROLES],
    accounts: [...ROLES],
    accountDetail: [...ROLES],
    wallets: ['CUSTOMER'],
    transfer: ['CUSTOMER', 'OPERATOR', 'ADMIN'],
    transactions: [...ROLES],
    paymentDetail: [...ROLES],
    lifecycle: [...ROLES],
    ledger: [...ROLES],
    fraud: ['OPERATOR', 'FRAUD_ANALYST', 'AUDITOR', 'ADMIN'],
    fraudReview: ['OPERATOR', 'FRAUD_ANALYST', 'AUDITOR', 'ADMIN'],
    reconciliation: ['OPERATOR', 'AUDITOR', 'ADMIN'],
    events: ['OPERATOR', 'AUDITOR', 'ADMIN'],
    health: ['OPERATOR', 'AUDITOR', 'ADMIN'],
    audit: ['AUDITOR', 'ADMIN'],
    adminSettings: ['ADMIN'],
    simulations: ['ADMIN'],
    notifications: [...ROLES],
  }

  it.each(Object.entries(expectations))('%s is open to exactly %j', (route, allowed) => {
    for (const role of ROLES) {
      expect(canAccessRoute(role, route as RouteId)).toBe(allowed.includes(role))
    }
  })

  it('denies everything to anonymous users', () => {
    expect(canAccessRoute(null, 'dashboard')).toBe(false)
  })

  it('builds role-specific navigation', () => {
    const customer = navForRole('CUSTOMER').flatMap((s) => s.items.map((i) => i.route))
    expect(customer).toContain('wallets')
    expect(customer).not.toContain('audit')
    expect(customer).not.toContain('simulations')
    const analyst = navForRole('FRAUD_ANALYST').flatMap((s) => s.items.map((i) => i.route))
    expect(analyst).toContain('fraud')
    expect(analyst).not.toContain('events')
    expect(analyst).not.toContain('transfer')
  })
})
