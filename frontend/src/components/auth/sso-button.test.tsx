import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { authApi } from '@/api/services/identity'
import OidcCallbackPage from '@/pages/auth/oidc-callback-page'
import { AuthContext, type AuthContextValue } from '@/providers/auth-context'
import { SsoButton } from './sso-button'

function wrap(ui: React.ReactNode, ctx?: Partial<AuthContextValue>, url = '/') {
  const value = { user: null, status: 'anonymous', bootstrapError: null, endedByLogout: false, login: vi.fn(), loginWithOidc: vi.fn(), register: vi.fn(), logout: vi.fn(), setUser: vi.fn(), ...ctx } as AuthContextValue
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <AuthContext.Provider value={value}>
        <MemoryRouter initialEntries={[url]}>{ui}</MemoryRouter>
      </AuthContext.Provider>
    </QueryClientProvider>,
  )
}

afterEach(() => vi.restoreAllMocks())

describe('single sign-on / tek oturum açma', () => {
  it('shows the provider button only when SSO is configured and starts the PKCE flow', async () => {
    vi.spyOn(authApi, 'oidcConfig').mockResolvedValue({ enabled: true, provider: 'Dex' })
    const start = vi.spyOn(authApi, 'oidcStart').mockResolvedValue({ authorization_url: 'http://sso/auth?x=1', state: 's' })
    const assign = vi.fn()
    vi.stubGlobal('location', { ...window.location, origin: 'http://localhost:5173', assign })
    wrap(<SsoButton />)
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Sign in with Dex' }))
    await waitFor(() => expect(assign).toHaveBeenCalledWith('http://sso/auth?x=1'))
    expect(start).toHaveBeenCalledWith('http://localhost:5173/auth/callback')
    vi.unstubAllGlobals()
  })

  it('renders nothing when SSO is off', async () => {
    const config = vi.spyOn(authApi, 'oidcConfig').mockResolvedValue({ enabled: false, provider: 'SSO' })
    const { container } = wrap(<SsoButton />)
    await waitFor(() => expect(config).toHaveBeenCalled())
    expect(container).toBeEmptyDOMElement()
  })

  it('exchanges the code exactly once on the callback page', async () => {
    const loginWithOidc = vi.fn().mockResolvedValue({})
    wrap(<OidcCallbackPage />, { loginWithOidc }, '/auth/callback?code=abc&state=xyz')
    await waitFor(() => expect(loginWithOidc).toHaveBeenCalledWith('abc', 'xyz'))
    expect(loginWithOidc).toHaveBeenCalledTimes(1)
  })

  it('explains a provider error instead of calling the API', () => {
    const loginWithOidc = vi.fn()
    wrap(<OidcCallbackPage />, { loginWithOidc }, '/auth/callback?error=access_denied')
    expect(screen.getByText('The identity provider reported: access_denied')).toBeInTheDocument()
    expect(loginWithOidc).not.toHaveBeenCalled()
  })
})
