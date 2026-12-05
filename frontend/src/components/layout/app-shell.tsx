/**
 * Application shell: sidebar, header (language, theme, notifications, user), banner and footer.
 * Uygulama iskeleti: kenar çubuğu, üst bar, uyarı bandı ve alt bilgi.
 */
import { useQuery } from '@tanstack/react-query'
import { Menu } from 'lucide-react'
import { Suspense, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Outlet } from 'react-router'
import { systemApi } from '@/api/services/system'
import { FullPageSpinner } from '@/components/common/full-page-spinner'
import { Button } from '@/components/ui/button'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { BrandMark } from './brand'
import { EduBanner } from './edu-banner'
import { LanguageSwitcher } from './language-switcher'
import { NotificationsBell } from './notifications-bell'
import { Sidebar, SidebarNav } from './sidebar'
import { ThemeToggle } from './theme-toggle'
import { UserMenu } from './user-menu'

export function AppShell() {
  const { t } = useTranslation()
  const [mobileOpen, setMobileOpen] = useState(false)
  const info = useQuery({ queryKey: ['system', 'info'], queryFn: systemApi.info, staleTime: 5 * 60_000, retry: 0 })

  return (
    <div className="min-h-screen bg-background">
      <a href="#main" className="sr-only z-50 rounded bg-primary px-3 py-2 text-primary-foreground focus:not-sr-only focus:fixed focus:top-2 focus:left-2">
        {t('common.skipToContent')}
      </a>
      <Sidebar />
      <Sheet open={mobileOpen} onOpenChange={setMobileOpen}>
        <SheetContent side="left" className="w-72 border-sidebar-border bg-sidebar p-0 text-sidebar-foreground">
          <SheetHeader className="border-b border-sidebar-border">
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
        <div className="bg-amber-100 px-4 py-1.5 text-amber-900 dark:bg-amber-500/15 dark:text-amber-200">
          <EduBanner />
        </div>
        <header className="sticky top-0 z-20 flex h-14 items-center gap-2 border-b bg-background/85 px-4 backdrop-blur supports-[backdrop-filter]:bg-background/70">
          <Button variant="ghost" size="icon-sm" className="lg:hidden" onClick={() => setMobileOpen(true)} aria-label={t('header.openMenu')}>
            <Menu />
          </Button>
          <div className="ml-auto flex items-center gap-1">
            <LanguageSwitcher />
            <ThemeToggle />
            <NotificationsBell />
            <UserMenu />
          </div>
        </header>
        <main id="main" className="mx-auto w-full max-w-[1500px] flex-1 px-4 py-6 sm:px-6">
          <Suspense fallback={<FullPageSpinner />}>
            <Outlet />
          </Suspense>
        </main>
        <footer className="border-t px-6 py-4 text-xs text-muted-foreground">
          <div className="mx-auto flex max-w-[1500px] flex-col items-center justify-between gap-2 sm:flex-row">
            <EduBanner />
            <span>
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
