/**
 * Application shell: sidebar, header (breadcrumb, quick action, language, theme, notifications, user), banner and footer.
 * Uygulama iskeleti: kenar çubuğu, üst bar, uyarı bandı ve alt bilgi.
 */
import { useQuery } from '@tanstack/react-query'
import { ArrowLeftRight, ChevronRight, Search } from 'lucide-react'
import { Suspense, useEffect, useState } from 'react'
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
import { CommandPalette } from './command-palette'
import { EduBanner } from './edu-banner'
import { LanguageSwitcher } from './language-switcher'
import { NotificationsBell } from './notifications-bell'
import { BottomNav, Sidebar, SidebarNav } from './sidebar'
import { ThemeToggle } from './theme-toggle'
import { UserMenu } from './user-menu'

function Breadcrumb() {
  const { t } = useTranslation()
  const { pathname } = useLocation()
  const match = navMatch(pathname)
  const isDetail = match ? pathname !== match.item.to : false
  if (!match) return null
  return (
    <nav aria-label={t('header.breadcrumb')} className="hidden min-w-0 shrink-0 items-center gap-1.5 pl-1 text-sm lg:flex">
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
  const [paletteOpen, setPaletteOpen] = useState(false)
  const info = useQuery({ queryKey: ['system', 'info'], queryFn: systemApi.info, staleTime: 5 * 60_000, retry: 0 })
  const showTransfer = canAccessRoute(user?.role, 'transfer') && pathname !== '/transfer'
  const isMac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform)

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setPaletteOpen((v) => !v)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  return (
    <div className="min-h-screen">
      <a href="#main" className="sr-only z-50 rounded bg-primary px-3 py-2 text-primary-foreground focus:not-sr-only focus:fixed focus:top-2 focus:left-2">
        {t('common.skipToContent')}
      </a>
      <Sidebar />
      <CommandPalette open={paletteOpen} onOpenChange={setPaletteOpen} />
      <Sheet open={mobileOpen} onOpenChange={setMobileOpen}>
        <SheetContent side="left" className="w-80 gap-0 border-sidebar-border bg-popover p-0">
          <SheetHeader className="h-16 justify-center border-b px-5">
            <SheetTitle className="sr-only">{t('nav.main')}</SheetTitle>
            <SheetDescription className="sr-only">{t('app.tagline')}</SheetDescription>
            <BrandMark />
          </SheetHeader>
          <div className="overflow-y-auto">
            <SidebarNav onNavigate={() => setMobileOpen(false)} />
          </div>
        </SheetContent>
      </Sheet>
      <BottomNav onMore={() => setMobileOpen(true)} />

      <div className="flex min-h-screen flex-col lg:pl-[108px]">
        <div className="px-3 pt-3 lg:pr-3 lg:pl-0">
          <div className="rounded-2xl border border-amber-300/50 bg-amber-50/70 px-4 py-1.5 text-amber-900 backdrop-blur dark:border-amber-500/20 dark:bg-amber-500/10 dark:text-amber-200">
            <EduBanner />
          </div>
        </div>
        <header className="sticky top-0 z-20 px-3 pt-3 lg:pr-3 lg:pl-0">
          <div className="mx-auto flex h-16 w-full max-w-[1480px] items-center gap-3 rounded-[22px] border border-[var(--glass-edge)] bg-card px-3 shadow-card backdrop-blur-2xl backdrop-saturate-150 sm:px-4">
            <BrandMark className="lg:hidden [&>div>p:last-child]:hidden" />
            <Breadcrumb />
            <button
              type="button"
              onClick={() => setPaletteOpen(true)}
              className="group mx-auto hidden h-10 w-full max-w-md items-center gap-2.5 rounded-xl border border-input bg-white/60 px-3 text-sm text-muted-foreground transition-colors hover:border-primary/40 hover:bg-white focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none md:flex dark:bg-white/5 dark:hover:bg-white/10"
            >
              <Search className="size-4 text-primary" aria-hidden />
              <span className="flex-1 text-left">{t('header.search')}</span>
              <kbd className="rounded-md border bg-background/70 px-1.5 py-0.5 font-mono text-[11px]">{isMac ? '⌘' : 'Ctrl'} K</kbd>
            </button>
            <div className="ml-auto flex items-center gap-1 md:ml-0">
              <Button variant="ghost" size="icon-sm" className="md:hidden" onClick={() => setPaletteOpen(true)} aria-label={t('header.search')}>
                <Search />
              </Button>
              {showTransfer ? (
                <Button asChild size="sm" className="mr-1.5 hidden xl:inline-flex">
                  <Link to="/transfer">
                    <ArrowLeftRight /> {t('header.newTransfer')}
                  </Link>
                </Button>
              ) : null}
              <LanguageSwitcher />
              <ThemeToggle />
              <NotificationsBell />
              <span className="mx-1 hidden h-6 w-px bg-border sm:block" aria-hidden />
              <UserMenu />
            </div>
          </div>
        </header>
        <main id="main" className="mx-auto w-full max-w-[1480px] flex-1 px-4 pt-7 pb-28 sm:px-6 lg:px-3 lg:pb-10">
          <Suspense fallback={<FullPageSpinner />}>
            <Outlet />
          </Suspense>
        </main>
        <footer className="hidden px-3 pb-3 lg:block lg:pl-0">
          <div className="mx-auto flex max-w-[1480px] items-center justify-between gap-2 px-3 text-xs text-muted-foreground">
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
