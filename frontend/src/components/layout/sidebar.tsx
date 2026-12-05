/**
 * Navigation: floating icon rail (desktop), full list (mobile sheet) and bottom tab bar (mobile).
 * Gezinme: yüzen ikon rayı (masaüstü), tam liste (mobil) ve alt sekme çubuğu (mobil).
 */
import { MoreHorizontal } from 'lucide-react'
import { Fragment } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, NavLink } from 'react-router'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { cn } from '@/lib/utils'
import { useAuth } from '@/providers/auth-context'
import { navForRole, shortKey, type NavItem } from '@/routes/nav'


/** Vertical list used inside the mobile sheet. / Mobil menüdeki dikey liste. */
export function SidebarNav({ onNavigate }: { onNavigate?: () => void }) {
  const { t } = useTranslation()
  const { user } = useAuth()
  const sections = navForRole(user?.role)
  return (
    <nav aria-label={t('nav.main')} className="flex flex-col gap-5 px-3 py-4">
      {sections.map((section) => (
        <div key={section.titleKey}>
          <p className="px-3 pb-2 text-[11px] font-semibold tracking-[0.08em] text-muted-foreground uppercase">{t(section.titleKey)}</p>
          <ul className="space-y-1">
            {section.items.map((item) => (
              <li key={item.to}>
                <NavLink
                  to={item.to}
                  onClick={onNavigate}
                  className={({ isActive }) =>
                    cn(
                      'flex h-11 items-center gap-3 rounded-2xl px-3 text-sm font-medium text-foreground/80 transition-colors hover:bg-primary/10 focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none',
                      isActive && 'bg-primary text-primary-foreground shadow-[0_8px_20px_-8px_var(--primary)] hover:bg-primary',
                    )
                  }
                >
                  <item.icon className="size-[18px] shrink-0" strokeWidth={1.9} aria-hidden />
                  {t(item.labelKey)}
                </NavLink>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </nav>
  )
}

function RailLink({ item }: { item: NavItem }) {
  const { t } = useTranslation()
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <NavLink
          to={item.to}
          aria-label={t(item.labelKey)}
          className="group flex w-full flex-col items-center gap-0.5 rounded-2xl py-1 focus-visible:outline-none"
        >
          {({ isActive }) => (
            <>
              <span
                className={cn(
                  'flex size-9 items-center justify-center rounded-xl text-sidebar-foreground transition-all group-hover:bg-primary/10 group-hover:text-primary group-focus-visible:ring-2 group-focus-visible:ring-ring',
                  isActive && 'bg-primary text-primary-foreground shadow-[0_8px_20px_-6px_var(--primary)] group-hover:bg-primary group-hover:text-primary-foreground',
                )}
              >
                <item.icon className="size-[18px]" strokeWidth={1.9} aria-hidden />
              </span>
              <span className={cn('max-w-full truncate px-1 text-[10.5px] leading-none font-medium text-sidebar-muted', isActive && 'font-semibold text-primary')} aria-hidden>
                {t(shortKey(item))}
              </span>
            </>
          )}
        </NavLink>
      </TooltipTrigger>
      <TooltipContent side="right" sideOffset={10}>
        {t(item.labelKey)}
      </TooltipContent>
    </Tooltip>
  )
}

/** Desktop: floating glass rail with icon + short label. / Masaüstü: yüzen cam ray. */
export function Sidebar() {
  const { t } = useTranslation()
  const { user } = useAuth()
  const sections = navForRole(user?.role)
  return (
    <aside className="fixed inset-y-3 left-3 z-30 hidden w-[84px] flex-col items-center rounded-[28px] border border-sidebar-border bg-sidebar py-4 shadow-card backdrop-blur-2xl backdrop-saturate-150 lg:flex">
      <Link to="/dashboard" aria-label="FinFlow" className="mb-3 shrink-0 rounded-[14px] focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none">
        <img src="/favicon.svg" alt="" className="size-10 rounded-[13px] shadow-[0_8px_20px_-8px_var(--primary)]" />
      </Link>
      <nav aria-label={t('nav.main')} className="flex w-full flex-1 flex-col items-center overflow-y-auto px-2 pb-4 [mask-image:linear-gradient(to_bottom,black_calc(100%-28px),transparent)] [scrollbar-width:none]">
        {sections.map((section, i) => (
          <Fragment key={section.titleKey}>
            {i > 0 ? <span className="my-1.5 h-px w-8 shrink-0 bg-border" role="separator" aria-label={t(section.titleKey)} /> : null}
            {section.items.map((item) => (
              <RailLink key={item.to} item={item} />
            ))}
          </Fragment>
        ))}
      </nav>
    </aside>
  )
}

/** Mobile: bottom tab bar with the four most used destinations + "more". / Mobil alt sekme çubuğu. */
export function BottomNav({ onMore }: { onMore: () => void }) {
  const { t } = useTranslation()
  const { user } = useAuth()
  const all = navForRole(user?.role).flatMap((s) => s.items)
  const preferred = ['/dashboard', '/transfer', '/transactions', '/accounts', '/fraud', '/health']
  const items = preferred.map((p) => all.find((i) => i.to === p)).filter((i): i is NavItem => !!i).slice(0, 4)
  return (
    <nav aria-label={t('nav.main')} className="fixed inset-x-3 bottom-3 z-30 flex items-stretch justify-around rounded-[24px] border border-sidebar-border bg-sidebar p-1.5 shadow-pop backdrop-blur-2xl lg:hidden">
      {items.map((item) => (
        <NavLink
          key={item.to}
          to={item.to}
          className={({ isActive }) =>
            cn('flex min-w-0 flex-1 flex-col items-center gap-1 rounded-[18px] py-1.5 text-[10.5px] font-medium text-sidebar-muted', isActive && 'bg-primary text-primary-foreground')
          }
        >
          <item.icon className="size-5" strokeWidth={1.9} aria-hidden />
          <span className="max-w-full truncate px-1">{t(shortKey(item))}</span>
        </NavLink>
      ))}
      <button type="button" onClick={onMore} className="flex min-w-0 flex-1 flex-col items-center gap-1 rounded-[18px] py-1.5 text-[10.5px] font-medium text-sidebar-muted">
        <MoreHorizontal className="size-5" aria-hidden />
        <span>{t('header.more')}</span>
      </button>
    </nav>
  )
}
