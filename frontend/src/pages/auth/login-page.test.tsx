import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import { DEMO_PASSWORD } from '@/lib/demo-login'
import { AuthContext, type AuthContextValue } from '@/providers/auth-context'
import LoginPage from './login-page'

function renderLogin() {
  const login = vi.fn().mockResolvedValue({})
  const value: AuthContextValue = { user: null, status: 'anonymous', bootstrapError: null, endedByLogout: false, login, loginWithOidc: vi.fn(), register: vi.fn(), logout: vi.fn(), setUser: vi.fn() }
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AuthContext.Provider value={value}>
        <MemoryRouter>
          <LoginPage />
        </MemoryRouter>
      </AuthContext.Provider>
    </QueryClientProvider>,
  )
  return login
}

describe('login page demo prefill / demo girişi', () => {
  it('opens with the demo admin credentials filled in', () => {
    renderLogin()
    expect(screen.getByLabelText(/e-mail/i)).toHaveValue('admin@finflow.local')
    expect(screen.getByLabelText(/password/i)).toHaveValue(DEMO_PASSWORD)
  })

  it('switches demo accounts and signs in with one click', async () => {
    const login = renderLogin()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Auditor' }))
    expect(screen.getByLabelText(/e-mail/i)).toHaveValue('auditor@finflow.local')
    await user.click(screen.getByRole('button', { name: 'Sign in' }))
    await waitFor(() => expect(login).toHaveBeenCalled())
    expect(login.mock.calls[0]?.[0]).toEqual({ email: 'auditor@finflow.local', password: DEMO_PASSWORD })
  })
})
