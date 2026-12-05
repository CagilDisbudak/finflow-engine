/**
 * Demo sign-in helpers: the login form opens pre-filled with the seeded admin account.
 * Demo giriş yardımcıları: giriş formu, tohumlanan yönetici hesabıyla dolu açılır.
 *
 * Only synthetic seed accounts exist in this simulation. Disable with `VITE_DEMO_LOGIN=false`
 * at build time (e.g. for a shared deployment). / Paylaşılan bir kurulumda `VITE_DEMO_LOGIN=false` ile kapatın.
 */

export interface DemoAccount {
  email: string
  /** i18n key under `auth.demoRoles`. / `auth.demoRoles` altındaki çeviri anahtarı. */
  role: 'admin' | 'operator' | 'analyst' | 'auditor' | 'customer'
}

export const DEMO_ADMIN_EMAIL = 'admin@finflow.local'

export const DEMO_ACCOUNTS: readonly DemoAccount[] = [
  { email: DEMO_ADMIN_EMAIL, role: 'admin' },
  { email: 'operator@finflow.local', role: 'operator' },
  { email: 'analyst@finflow.local', role: 'analyst' },
  { email: 'auditor@finflow.local', role: 'auditor' },
  { email: 'alice@finflow.local', role: 'customer' },
]

export const DEMO_LOGIN_ENABLED: boolean = (import.meta.env.VITE_DEMO_LOGIN ?? 'true') !== 'false'

/** Same default as `DEMO_USER_PASSWORD` in `.env.example`. / `.env.example` ile aynı varsayılan. */
export const DEMO_PASSWORD: string = import.meta.env.VITE_DEMO_PASSWORD || 'Demo!Pass2026'

export function demoDefaults(): { email: string; password: string } {
  return DEMO_LOGIN_ENABLED ? { email: DEMO_ADMIN_EMAIL, password: DEMO_PASSWORD } : { email: '', password: '' }
}
