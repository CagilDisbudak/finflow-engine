import { BookOpen, Check, GitBranch, ShieldCheck } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { EduBanner } from '@/components/layout/edu-banner'
import { LanguageSwitcher } from '@/components/layout/language-switcher'
import { ThemeToggle } from '@/components/layout/theme-toggle'

const FLOW = ['CREATED', 'VALIDATING', 'FRAUD_CHECK', 'FUNDS_RESERVED', 'PROCESSING', 'COMPLETED'] as const

/** Decorative payment-lifecycle card for the hero panel. / Tanıtım panelindeki dekoratif ödeme akışı kartı. */
function FlowPreview() {
  const { t } = useTranslation()
  return (
    <div aria-hidden className="w-80 rounded-2xl border bg-card p-5 shadow-pop">
      <div className="flex items-start justify-between gap-3">
        <div>
          <p className="text-xs text-muted-foreground">{t('nav.lifecycle')}</p>
          <p className="tabular mt-0.5 text-xl font-semibold tracking-tight">25.00 USD</p>
        </div>
        <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-xs font-medium text-emerald-700 dark:border-emerald-900 dark:bg-emerald-950/60 dark:text-emerald-300">
          <span className="size-1.5 rounded-full bg-emerald-500" />
          {t('status.payment.COMPLETED')}
        </span>
      </div>
      <ol className="mt-5 space-y-0">
        {FLOW.map((s, i) => (
          <li key={s} className="relative flex items-center gap-3 pb-3 last:pb-0">
            {i < FLOW.length - 1 ? <span className="absolute top-5 left-[9px] h-[calc(100%-12px)] w-px bg-primary/25" /> : null}
            <span className={`flex size-[19px] shrink-0 items-center justify-center rounded-full ${i === FLOW.length - 1 ? 'bg-emerald-500 text-white' : 'bg-primary text-primary-foreground'}`}>
              <Check className="size-3" strokeWidth={3} />
            </span>
            <span className="text-[13px] font-medium">{t(`status.payment.${s}`)}</span>
            <span className="tabular ml-auto text-[11px] text-muted-foreground">+{(i * 0.21).toFixed(2)}s</span>
          </li>
        ))}
      </ol>
    </div>
  )
}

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
      <div className="border-b border-amber-200/70 bg-amber-50 px-4 py-1.5 text-amber-900 dark:border-amber-500/20 dark:bg-amber-500/10 dark:text-amber-200">
        <EduBanner />
      </div>
      <div className="grid flex-1 lg:grid-cols-[1.05fr_1fr]">
        <section className="relative hidden flex-col justify-between overflow-hidden border-r bg-[oklch(0.965_0.015_266)] p-10 lg:flex xl:p-14 dark:bg-[oklch(0.19_0.02_268)]">
          <div
            aria-hidden
            className="pointer-events-none absolute inset-0 opacity-[0.5] [background-image:linear-gradient(to_right,oklch(0.52_0.2_266/0.07)_1px,transparent_1px),linear-gradient(to_bottom,oklch(0.52_0.2_266/0.07)_1px,transparent_1px)] [background-size:32px_32px] [mask-image:radial-gradient(ellipse_at_center,black_40%,transparent_80%)]"
          />
          <div className="relative flex items-center gap-3">
            <img src="/favicon.svg" alt="" className="size-10 rounded-[11px]" />
            <div>
              <p className="text-lg font-semibold tracking-tight">FinFlow</p>
              <p className="text-sm text-muted-foreground">{t('app.tagline')}</p>
            </div>
          </div>
          <div className="relative grid items-center gap-10 xl:grid-cols-[1fr_auto]">
            <div className="max-w-md space-y-6">
              <h2 className="text-4xl leading-[1.1] font-semibold tracking-tight">{t('auth.heroTitle')}</h2>
              <p className="text-[15px] leading-relaxed text-muted-foreground">{t('auth.heroBody')}</p>
              <ul className="space-y-3">
                {features.map((f) => (
                  <li key={f.text} className="flex items-center gap-3 text-sm font-medium">
                    <span className="flex size-8 items-center justify-center rounded-lg border bg-card text-primary shadow-card">
                      <f.icon className="size-4" aria-hidden />
                    </span>
                    {f.text}
                  </li>
                ))}
              </ul>
            </div>
            <div className="hidden xl:block">
              <FlowPreview />
            </div>
          </div>
          <p className="relative text-xs text-muted-foreground">{t('auth.noRealMoney')}</p>
        </section>
        <section className="flex flex-col">
          <div className="flex items-center justify-between gap-1 p-4 sm:p-6">
            <div className="flex items-center gap-2.5 lg:invisible">
              <img src="/favicon.svg" alt="" className="size-8 rounded-[9px]" />
              <span className="font-semibold tracking-tight">FinFlow</span>
            </div>
            <div className="flex gap-1">
              <LanguageSwitcher />
              <ThemeToggle />
            </div>
          </div>
          <div className="flex flex-1 items-center justify-center px-4 pb-16">
            <div className="w-full max-w-[420px] [&>[data-slot=card]]:border-0 [&>[data-slot=card]]:bg-transparent [&>[data-slot=card]]:shadow-none [&>[data-slot=card]>[data-slot=card-content]]:px-0 [&>[data-slot=card]>[data-slot=card-header]]:px-0">
              {children}
            </div>
          </div>
        </section>
      </div>
    </div>
  )
}
