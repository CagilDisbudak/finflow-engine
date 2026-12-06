/** Auth context definition (separate file keeps fast-refresh happy). / Kimlik bağlamı tanımı. */
import { createContext, useContext } from 'react'
import type { LoginRequest, RegisterRequest, Role, User } from '@/api/types'
import { can, type Capability } from '@/lib/permissions'

export type AuthStatus = 'loading' | 'authenticated' | 'anonymous'

export interface AuthContextValue {
  user: User | null
  status: AuthStatus
  bootstrapError: unknown
  /** True when the session ended through an explicit logout (no return-to redirect). */
  endedByLogout: boolean
  login: (body: LoginRequest) => Promise<User>
  /** Finish a single sign-on: exchange the provider's code. / Tek oturum açmayı tamamlar. */
  loginWithOidc: (code: string, state: string) => Promise<User>
  register: (body: RegisterRequest) => Promise<User>
  logout: () => Promise<void>
  setUser: (user: User | null) => void
}

export const AuthContext = createContext<AuthContextValue | null>(null)

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth must be used inside <AuthProvider>')
  return ctx
}

/** Current role (null when anonymous). */
export function useRole(): Role | null {
  return useAuth().user?.role ?? null
}

/** Capability check for the current user. */
export function useCan(capability: Capability): boolean {
  return can(useRole(), capability)
}
