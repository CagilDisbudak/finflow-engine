/** Sidebar navigation (filtered by role via ROUTE_ACCESS). / Kenar çubuğu menüsü. */
import {
  Activity,
  ArrowLeftRight,
  BookOpen,
  FlaskConical,
  GitBranch,
  History,
  Landmark,
  LayoutDashboard,
  RadioTower,
  Scale,
  ScrollText,
  Settings,
  ShieldAlert,
  Wallet,
  type LucideIcon,
} from 'lucide-react'
import type { Role } from '@/api/types'
import { canAccessRoute, type RouteId } from '@/lib/permissions'

export interface NavItem {
  route: RouteId
  to: string
  labelKey: string
  icon: LucideIcon
}

export interface NavSection {
  titleKey: string
  items: NavItem[]
}

export const NAV_SECTIONS: NavSection[] = [
  {
    titleKey: 'nav.sections.overview',
    items: [{ route: 'dashboard', to: '/dashboard', labelKey: 'nav.dashboard', icon: LayoutDashboard }],
  },
  {
    titleKey: 'nav.sections.banking',
    items: [
      { route: 'accounts', to: '/accounts', labelKey: 'nav.accounts', icon: Landmark },
      { route: 'wallets', to: '/wallets', labelKey: 'nav.wallets', icon: Wallet },
      { route: 'transfer', to: '/transfer', labelKey: 'nav.transfer', icon: ArrowLeftRight },
      { route: 'transactions', to: '/transactions', labelKey: 'nav.transactions', icon: History },
      { route: 'lifecycle', to: '/lifecycle', labelKey: 'nav.lifecycle', icon: GitBranch },
    ],
  },
  {
    titleKey: 'nav.sections.finance',
    items: [
      { route: 'ledger', to: '/ledger', labelKey: 'nav.ledger', icon: BookOpen },
      { route: 'fraud', to: '/fraud', labelKey: 'nav.fraud', icon: ShieldAlert },
      { route: 'reconciliation', to: '/reconciliation', labelKey: 'nav.reconciliation', icon: Scale },
    ],
  },
  {
    titleKey: 'nav.sections.operations',
    items: [
      { route: 'events', to: '/events', labelKey: 'nav.events', icon: RadioTower },
      { route: 'health', to: '/health', labelKey: 'nav.health', icon: Activity },
      { route: 'audit', to: '/audit', labelKey: 'nav.audit', icon: ScrollText },
    ],
  },
  {
    titleKey: 'nav.sections.admin',
    items: [
      { route: 'adminSettings', to: '/admin/settings', labelKey: 'nav.adminSettings', icon: Settings },
      { route: 'simulations', to: '/admin/simulations', labelKey: 'nav.simulations', icon: FlaskConical },
    ],
  },
]

/** Sections/items visible for a role (empty sections removed). */
export function navForRole(role: Role | null | undefined): NavSection[] {
  return NAV_SECTIONS.map((s) => ({ ...s, items: s.items.filter((i) => canAccessRoute(role, i.route)) })).filter((s) => s.items.length > 0)
}

