import { BookOpen, GitBranch, ShieldCheck } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { EduBanner } from '@/components/layout/edu-banner'
import { LanguageSwitcher } from '@/components/layout/language-switcher'
import { ThemeToggle } from '@/components/layout/theme-toggle'

/** Split layout for login/registration. / Giriş ve kayıt sayfaları için düzen. */
export function AuthLayout({ children }: { children: ReactNode }) {
  const { t } = useTranslation()
  const features = [
    { icon: GitBranch, text: t('auth.featureSaga') },
    { icon: BookOpen, text: t('auth.featureLedger') },
    { icon: ShieldCheck, text: t('auth.featureFraud') },
  ]
  return (
    <div className="flex min-h-screen flex-col bg-background">
      <div className="bg-amber-100 px-4 py-1.5 text-amber-900 dark:bg-amber-500/15 dark:text-amber-200">
        <EduBanner />
      </div>
      <div className="grid flex-1 lg:grid-cols-2">
        <section className="relative hidden flex-col justify-between bg-sidebar p-10 text-sidebar-foreground lg:flex">
          <div className="flex items-center gap-3">
            <img src="/favicon.svg" alt="" className="size-10" />
            <div>
              <p className="text-lg font-semibold">FinFlow</p>
              <p className="text-sm text-sidebar-muted">{t('app.tagline')}</p>
            </div>
          </div>
          <div className="max-w-md space-y-6">
            <h2 className="text-3xl leading-tight font-semibold">{t('auth.heroTitle')}</h2>
            <p className="text-sidebar-muted">{t('auth.heroBody')}</p>
            <ul className="space-y-3">
              {features.map((f) => (
                <li key={f.text} className="flex items-center gap-3 text-sm">
                  <span className="rounded-md bg-sidebar-accent p-2">
                    <f.icon className="size-4 text-sidebar-primary" aria-hidden />
                  </span>
                  {f.text}
                </li>
              ))}
            </ul>
          </div>
          <p className="text-xs text-sidebar-muted">{t('auth.noRealMoney')}</p>
        </section>
        <section className="flex flex-col">
          <div className="flex justify-end gap-1 p-4">
            <LanguageSwitcher />
            <ThemeToggle />
          </div>
          <div className="flex flex-1 items-center justify-center px-4 pb-12">
            <div className="w-full max-w-md">{children}</div>
          </div>
        </section>
      </div>
    </div>
  )
}
