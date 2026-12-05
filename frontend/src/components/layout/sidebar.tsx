import { FlaskConical } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { NavLink } from 'react-router'
import { cn } from '@/lib/utils'
import { useAuth } from '@/providers/auth-context'
import { navForRole } from '@/routes/nav'
import { BrandMark } from './brand'

export function SidebarNav({ onNavigate }: { onNavigate?: () => void }) {
  const { t } = useTranslation()
  const { user } = useAuth()
  const sections = navForRole(user?.role)
  return (
    <nav aria-label={t('nav.main')} className="flex flex-col gap-6 px-3 py-5">
      {sections.map((section) => (
        <div key={section.titleKey}>
          <p className="px-3 pb-2 text-[11px] font-medium tracking-[0.06em] text-sidebar-muted uppercase">{t(section.titleKey)}</p>
          <ul className="space-y-0.5">
            {section.items.map((item) => (
              <li key={item.to}>
                <NavLink
                  to={item.to}
                  onClick={onNavigate}
                  className={({ isActive }) =>
                    cn(
                      'group flex h-9 items-center gap-3 rounded-lg px-3 text-[13.5px] font-medium text-sidebar-foreground transition-colors hover:bg-muted hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none dark:hover:bg-white/5',
                      isActive && 'bg-sidebar-accent text-sidebar-accent-foreground hover:bg-sidebar-accent hover:text-sidebar-accent-foreground dark:hover:bg-sidebar-accent',
                    )
                  }
                >
                  {({ isActive }) => (
                    <>
                      <item.icon className={cn('size-[18px] shrink-0 text-sidebar-muted transition-colors group-hover:text-foreground', isActive && 'text-sidebar-primary group-hover:text-sidebar-primary')} strokeWidth={1.8} aria-hidden />
                      <span className="truncate">{t(item.labelKey)}</span>
                    </>
                  )}
                </NavLink>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </nav>
  )
}

export function Sidebar() {
  const { t } = useTranslation()
  return (
    <aside className="fixed inset-y-0 left-0 z-30 hidden w-64 flex-col border-r border-sidebar-border bg-sidebar lg:flex">
      <div className="flex h-16 shrink-0 items-center px-5">
        <BrandMark />
      </div>
      <div className="flex-1 overflow-y-auto">
        <SidebarNav />
      </div>
      <div className="shrink-0 border-t border-sidebar-border p-3">
        <div className="flex items-start gap-2.5 rounded-lg bg-muted/70 px-3 py-2.5 dark:bg-white/5">
          <FlaskConical className="mt-0.5 size-4 shrink-0 text-primary" aria-hidden />
          <p className="text-[11.5px] leading-snug text-muted-foreground">{t('auth.noRealMoney')}</p>
        </div>
      </div>
    </aside>
  )
}
