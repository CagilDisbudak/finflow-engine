/** Identity service endpoints (auth, users, audit, admin settings). / Kimlik servisi uçları. */
import { api } from '../client'
import type {
  AdminSetting,
  AuditLog,
  AuditLogFilters,
  AuthResponse,
  CreateStaffUserRequest,
  ItemsResponse,
  LoginRequest,
  Paginated,
  Profile,
  RegisterRequest,
  Tokens,
  User,
  UserFilters,
  UserUpdateRequest,
} from '../types'

export const authApi = {
  register: (body: RegisterRequest) => api.post<AuthResponse>('/auth/register', body, { auth: false }),
  login: (body: LoginRequest) => api.post<AuthResponse>('/auth/login', body, { auth: false }),
  refresh: () => api.refresh() as Promise<Tokens>,
  logout: (refresh: string) => api.post<void>('/auth/logout', { refresh }),
  me: () => api.get<User>('/auth/me'),
  /** Single sign-on (OIDC, ADR-0012). / Tek oturum açma. */
  oidcConfig: () => api.get<{ enabled: boolean; provider: string }>('/auth/oidc/config', undefined, { auth: false }),
  oidcStart: (redirect_uri: string) =>
    api.post<{ authorization_url: string; state: string }>('/auth/oidc/start', { redirect_uri }, { auth: false }),
  oidcCallback: (code: string, state: string) =>
    api.post<AuthResponse & { new_user: boolean }>('/auth/oidc/callback', { code, state }, { auth: false }),
  updateMe: (body: Partial<Pick<User, 'first_name' | 'last_name' | 'phone' | 'preferred_language'>> & { profile?: Partial<Profile> }) =>
    api.patch<User>('/auth/me', body),
}

export const usersApi = {
  list: (filters: UserFilters = {}) => api.get<Paginated<User>>('/users', { ...filters }),
  update: (id: string, body: UserUpdateRequest) => api.patch<User>(`/users/${encodeURIComponent(id)}`, body),
  create: (body: CreateStaffUserRequest) => api.post<User>('/users', body),
}

export const auditApi = {
  list: (filters: AuditLogFilters = {}) => api.get<Paginated<AuditLog>>('/audit/logs', { ...filters }),
}

export const adminSettingsApi = {
  list: () => api.get<ItemsResponse<AdminSetting>>('/admin/settings'),
  /** Body interpreted as {"value": <json>} (docs/api.md does not show the PUT body). */
  update: (key: string, value: unknown) =>
    api.put<AdminSetting>(`/admin/settings/${encodeURIComponent(key)}`, { value }),
}
