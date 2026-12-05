import { BookOpen, Check, GitBranch, ShieldCheck } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Wordmark } from '@/components/layout/brand'
import { EduBanner } from '@/components/layout/edu-banner'
import { LanguageSwitcher } from '@/components/layout/language-switcher'
import { ThemeToggle } from '@/components/layout/theme-toggle'

const FLOW = ['CREATED', 'VALIDATING', 'FRAUD_CHECK', 'FUNDS_RESERVED', 'PROCESSING', 'COMPLETED'] as const

/** Decorative payment-lifecycle card for the hero panel. / Tanıtım panelindeki dekoratif ödeme akışı kartı. */
function FlowPreview() {
  const { t } = useTranslation()
  return (
    <div aria-hidden className="ff-float w-80 rounded-3xl border border-[var(--glass-edge)] bg-popover/90 p-5 shadow-pop backdrop-blur-xl">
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
            {i < FLOW.length - 1 ? <svg className="absolute top-5 left-[8px] h-[calc(100%-12px)] w-[3px] text-flow" preserveAspectRatio="none" viewBox="0 0 3 20"><line x1="1.5" y1="0" x2="1.5" y2="20" stroke="currentColor" strokeWidth="2" className="ff-flow-line" vectorEffect="non-scaling-stroke" /></svg> : null}
            <span className={`flex size-[19px] shrink-0 items-center justify-center rounded-full ${i === FLOW.length - 1 ? 'bg-emerald-500 text-white' : 'bg-gradient-to-br from-[oklch(0.62_0.22_290)] to-[oklch(0.5_0.24_280)] text-white'}`}>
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
    <div className="flex min-h-screen flex-col">
      <div className="px-3 pt-3">
        <div className="rounded-2xl border border-amber-300/50 bg-amber-50/70 px-4 py-1.5 text-amber-900 backdrop-blur dark:border-amber-500/20 dark:bg-amber-500/10 dark:text-amber-200">
          <EduBanner />
        </div>
      </div>
      <div className="grid flex-1 lg:grid-cols-[1.05fr_1fr]">
        <section className="relative m-3 hidden flex-col justify-between gap-10 overflow-hidden rounded-[32px] border border-[var(--glass-edge)] bg-card p-10 shadow-card backdrop-blur-2xl lg:flex xl:p-14">
          <div
            aria-hidden
            className="pointer-events-none absolute inset-0 opacity-[0.5] [background-image:linear-gradient(to_right,oklch(0.53_0.23_287/0.08)_1px,transparent_1px),linear-gradient(to_bottom,oklch(0.53_0.23_287/0.08)_1px,transparent_1px)] [background-size:32px_32px] [mask-image:radial-gradient(ellipse_at_center,black_40%,transparent_80%)]"
          />
          <div className="relative flex items-center gap-3">
            <img src="/favicon.svg" alt="" className="size-11 drop-shadow-[0_8px_18px_rgba(91,63,240,0.35)]" />
            <div>
              <p className="text-lg">
                <Wordmark />
              </p>
              <p className="text-sm text-muted-foreground">{t('app.tagline')}</p>
            </div>
          </div>
          <div className="relative grid items-center gap-8 2xl:grid-cols-[1fr_auto]">
            <div className="max-w-lg space-y-6">
              <h2 className="text-[44px] leading-[1.05] font-semibold tracking-tight">{t('auth.heroTitle')}</h2>
              <p className="text-[15px] leading-relaxed text-muted-foreground">{t('auth.heroBody')}</p>
              <ul className="space-y-3">
                {features.map((f) => (
                  <li key={f.text} className="flex items-center gap-3 text-sm font-medium">
                    <span className="flex size-9 items-center justify-center rounded-xl bg-primary/10 text-primary">
                      <f.icon className="size-4" aria-hidden />
                    </span>
                    {f.text}
                  </li>
                ))}
              </ul>
            </div>
            <div className="hidden justify-self-end xl:block 2xl:justify-self-auto">
              <FlowPreview />
            </div>
          </div>
          <p className="relative text-xs text-muted-foreground">{t('auth.noRealMoney')}</p>
        </section>
        <section className="flex flex-col">
          <div className="flex items-center justify-between gap-1 p-4 sm:p-6">
            <div className="flex items-center gap-2.5 lg:invisible">
              <img src="/favicon.svg" alt="" className="size-8" />
              <Wordmark />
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
