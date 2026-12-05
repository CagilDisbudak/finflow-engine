/**
 * Application shell: sidebar, header (breadcrumb, quick action, language, theme, notifications, user), banner and footer.
 * Uygulama iskeleti: kenar çubuğu, üst bar, uyarı bandı ve alt bilgi.
 */
import { useQuery } from '@tanstack/react-query'
import { ArrowLeftRight, ChevronRight, Menu } from 'lucide-react'
import { Suspense, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, Outlet, useLocation } from 'react-router'
import { systemApi } from '@/api/services/system'
import { FullPageSpinner } from '@/components/common/full-page-spinner'
import { Button } from '@/components/ui/button'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { canAccessRoute } from '@/lib/permissions'
import { useAuth } from '@/providers/auth-context'
import { navMatch } from '@/routes/nav'
import { BrandMark } from './brand'
import { EduBanner } from './edu-banner'
import { LanguageSwitcher } from './language-switcher'
import { NotificationsBell } from './notifications-bell'
import { Sidebar, SidebarNav } from './sidebar'
import { ThemeToggle } from './theme-toggle'
import { UserMenu } from './user-menu'

function Breadcrumb() {
  const { t } = useTranslation()
  const { pathname } = useLocation()
  const match = navMatch(pathname)
  const isDetail = match ? pathname !== match.item.to : false
  if (!match) return null
  return (
    <nav aria-label={t('header.breadcrumb')} className="hidden min-w-0 items-center gap-1.5 text-sm sm:flex">
      <span className="text-muted-foreground">{t(match.section.titleKey)}</span>
      <ChevronRight className="size-3.5 text-muted-foreground/60" aria-hidden />
      {isDetail ? (
        <Link to={match.item.to} className="truncate font-medium text-foreground hover:text-primary">
          {t(match.item.labelKey)}
        </Link>
      ) : (
        <span className="truncate font-medium text-foreground" aria-current="page">
          {t(match.item.labelKey)}
        </span>
      )}
    </nav>
  )
}

export function AppShell() {
  const { t } = useTranslation()
  const { user } = useAuth()
  const { pathname } = useLocation()
  const [mobileOpen, setMobileOpen] = useState(false)
  const info = useQuery({ queryKey: ['system', 'info'], queryFn: systemApi.info, staleTime: 5 * 60_000, retry: 0 })
  const showTransfer = canAccessRoute(user?.role, 'transfer') && pathname !== '/transfer'

  return (
    <div className="min-h-screen bg-background">
      <a href="#main" className="sr-only z-50 rounded bg-primary px-3 py-2 text-primary-foreground focus:not-sr-only focus:fixed focus:top-2 focus:left-2">
        {t('common.skipToContent')}
      </a>
      <Sidebar />
      <Sheet open={mobileOpen} onOpenChange={setMobileOpen}>
        <SheetContent side="left" className="w-72 gap-0 border-sidebar-border bg-sidebar p-0 text-sidebar-foreground">
          <SheetHeader className="h-16 justify-center border-b border-sidebar-border px-5">
            <SheetTitle className="sr-only">{t('nav.main')}</SheetTitle>
            <SheetDescription className="sr-only">{t('app.tagline')}</SheetDescription>
            <BrandMark />
          </SheetHeader>
          <div className="overflow-y-auto">
            <SidebarNav onNavigate={() => setMobileOpen(false)} />
          </div>
        </SheetContent>
      </Sheet>

      <div className="flex min-h-screen flex-col lg:pl-64">
        <div className="border-b border-amber-200/70 bg-amber-50 px-4 py-1.5 text-amber-900 dark:border-amber-500/20 dark:bg-amber-500/10 dark:text-amber-200">
          <EduBanner />
        </div>
        <header className="sticky top-0 z-20 border-b bg-background/80 backdrop-blur-md supports-[backdrop-filter]:bg-background/70">
          <div className="mx-auto flex h-16 w-full max-w-[1440px] items-center gap-3 px-4 sm:px-6 lg:px-8">
            <Button variant="ghost" size="icon-sm" className="lg:hidden" onClick={() => setMobileOpen(true)} aria-label={t('header.openMenu')}>
              <Menu />
            </Button>
            <BrandMark className="lg:hidden [&>div>p:last-child]:hidden" />
            <Breadcrumb />
            <div className="ml-auto flex items-center gap-1">
              {showTransfer ? (
                <Button asChild size="sm" className="mr-2 hidden md:inline-flex">
                  <Link to="/transfer">
                    <ArrowLeftRight /> {t('header.newTransfer')}
                  </Link>
                </Button>
              ) : null}
              <LanguageSwitcher />
              <ThemeToggle />
              <NotificationsBell />
              <span className="mx-1.5 hidden h-6 w-px bg-border sm:block" aria-hidden />
              <UserMenu />
            </div>
          </div>
        </header>
        <main id="main" className="mx-auto w-full max-w-[1440px] flex-1 px-4 py-6 sm:px-6 sm:py-8 lg:px-8">
          <Suspense fallback={<FullPageSpinner />}>
            <Outlet />
          </Suspense>
        </main>
        <footer className="border-t">
          <div className="mx-auto flex max-w-[1440px] flex-col items-center justify-between gap-2 px-4 py-4 text-xs text-muted-foreground sm:flex-row sm:px-6 lg:px-8">
            <EduBanner className="!font-normal" />
            <span className="tabular">
              {info.data
                ? t('footer.version', { name: info.data.name, version: info.data.version, environment: info.data.environment })
                : t('footer.copyright')}
            </span>
          </div>
        </footer>
      </div>
    </div>
  )
}
