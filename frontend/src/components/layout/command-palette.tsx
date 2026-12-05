/**
 * ⌘K / Ctrl+K command palette: jump to any page the role can open, or run a quick action.
 * ⌘K komut paleti: rolün açabildiği her sayfaya git veya hızlı bir işlem çalıştır.
 */
import { ArrowLeftRight, CornerDownLeft, Languages, LogOut, Moon, Search, type LucideIcon } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { setLanguage } from '@/i18n'
import { canAccessRoute } from '@/lib/permissions'
import { cn } from '@/lib/utils'
import { useAuth } from '@/providers/auth-context'
import { useTheme } from '@/providers/theme-provider'
import { navForRole } from '@/routes/nav'

interface Command {
  id: string
  group: 'pages' | 'actions'
  label: string
  hint?: string
  icon: LucideIcon
  run: () => void
}

const norm = (s: string) => s.toLocaleLowerCase('tr').normalize('NFD').replace(/\p{Diacritic}/gu, '')

export function CommandPalette({ open, onOpenChange }: { open: boolean; onOpenChange: (v: boolean) => void }) {
  const { t, i18n } = useTranslation()
  const { user, logout } = useAuth()
  const { resolvedTheme, setTheme } = useTheme()
  const navigate = useNavigate()
  const [q, setQ] = useState('')
  const [active, setActive] = useState(0)
  const listRef = useRef<HTMLUListElement>(null)

  const commands = useMemo<Command[]>(() => {
    const go = (to: string) => () => void navigate(to)
    const pages: Command[] = navForRole(user?.role).flatMap((s) =>
      s.items.map((i) => ({ id: i.to, group: 'pages' as const, label: t(i.labelKey), hint: t(s.titleKey), icon: i.icon, run: go(i.to) })),
    )
    const actions: Command[] = [
      ...(canAccessRoute(user?.role, 'transfer') ? [{ id: 'a-transfer', group: 'actions' as const, label: t('header.newTransfer'), icon: ArrowLeftRight, run: go('/transfer') }] : []),
      { id: 'a-theme', group: 'actions', label: t('palette.toggleTheme'), icon: Moon, run: () => setTheme(resolvedTheme === 'dark' ? 'light' : 'dark') },
      { id: 'a-lang', group: 'actions', label: t('palette.switchLanguage'), icon: Languages, run: () => setLanguage(i18n.language === 'tr' ? 'en' : 'tr') },
      { id: 'a-logout', group: 'actions', label: t('palette.logout'), icon: LogOut, run: () => void logout().then(() => navigate('/login', { replace: true })) },
    ]
    return [...pages, ...actions]
  }, [user?.role, t, i18n.language, navigate, resolvedTheme, setTheme, logout])

  const results = useMemo(() => {
    const n = norm(q.trim())
    if (!n) return commands
    return commands.filter((c) => norm(`${c.label} ${c.hint ?? ''}`).includes(n))
  }, [commands, q])

  useEffect(() => {
    listRef.current?.querySelector('[data-active="true"]')?.scrollIntoView({ block: 'nearest' })
  }, [active])

  const run = (c: Command | undefined) => {
    if (!c) return
    onOpenChange(false)
    c.run()
  }

  const groups = (['pages', 'actions'] as const).map((g) => ({ g, items: results.filter((r) => r.group === g) })).filter((x) => x.items.length > 0)

  return (
    <Dialog
      open={open}
      onOpenChange={(v) => {
        if (!v) {
          setQ('')
          setActive(0)
        }
        onOpenChange(v)
      }}
    >
      <DialogContent showCloseButton={false} className="top-[18%] translate-y-0 gap-0 overflow-hidden p-0 sm:max-w-xl">
        <DialogTitle className="sr-only">{t('palette.title')}</DialogTitle>
        <DialogDescription className="sr-only">{t('palette.placeholder')}</DialogDescription>
        <div className="flex items-center gap-3 border-b px-5">
          <Search className="size-5 shrink-0 text-primary" aria-hidden />
          <input
            autoFocus
            value={q}
            onChange={(e) => {
              setQ(e.target.value)
              setActive(0)
            }}
            onKeyDown={(e) => {
              if (e.key === 'ArrowDown') {
                e.preventDefault()
                setActive((a) => Math.min(a + 1, results.length - 1))
              } else if (e.key === 'ArrowUp') {
                e.preventDefault()
                setActive((a) => Math.max(a - 1, 0))
              } else if (e.key === 'Enter') {
                e.preventDefault()
                run(results[active])
              }
            }}
            placeholder={t('palette.placeholder')}
            aria-label={t('palette.placeholder')}
            role="combobox"
            aria-expanded
            aria-controls="ff-palette-list"
            aria-activedescendant={results[active] ? `ff-cmd-${results[active].id}` : undefined}
            className="h-14 flex-1 bg-transparent text-base outline-none placeholder:text-muted-foreground"
          />
          <kbd className="rounded-md border bg-muted px-1.5 py-0.5 font-mono text-[11px] text-muted-foreground">esc</kbd>
        </div>
        <ul ref={listRef} id="ff-palette-list" role="listbox" className="max-h-[min(60vh,420px)] overflow-y-auto p-2">
          {results.length === 0 ? <li className="px-4 py-10 text-center text-sm text-muted-foreground">{t('palette.empty', { q })}</li> : null}
          {groups.map(({ g, items }) => (
            <li key={g} role="presentation">
              <p className="px-3 pt-2 pb-1.5 text-[11px] font-semibold tracking-[0.08em] text-muted-foreground uppercase">{t(`palette.${g}`)}</p>
              <ul role="presentation">
                {items.map((c) => {
                  const idx = results.indexOf(c)
                  const isActive = idx === active
                  return (
                    <li
                      key={c.id}
                      id={`ff-cmd-${c.id}`}
                      role="option"
                      aria-selected={isActive}
                      data-active={isActive}
                      onMouseMove={() => setActive(idx)}
                      onClick={() => run(c)}
                      className={cn('flex cursor-pointer items-center gap-3 rounded-xl px-3 py-2.5 text-sm', isActive && 'bg-primary text-primary-foreground')}
                    >
                      <span className={cn('flex size-8 items-center justify-center rounded-lg bg-primary/10 text-primary', isActive && 'bg-white/20 text-primary-foreground')}>
                        <c.icon className="size-4" aria-hidden />
                      </span>
                      <span className="font-medium">{c.label}</span>
                      {c.hint ? <span className={cn('text-xs text-muted-foreground', isActive && 'text-primary-foreground/75')}>{c.hint}</span> : null}
                      {isActive ? <CornerDownLeft className="ml-auto size-4 opacity-80" aria-hidden /> : null}
                    </li>
                  )
                })}
              </ul>
            </li>
          ))}
        </ul>
        <div className="flex items-center gap-4 border-t bg-muted/40 px-5 py-2.5 text-[11px] text-muted-foreground">
          <span>
            <kbd className="font-mono">↑↓</kbd> {t('palette.navigate')}
          </span>
          <span>
            <kbd className="font-mono">↵</kbd> {t('palette.open')}
          </span>
          <span>
            <kbd className="font-mono">esc</kbd> {t('palette.close')}
          </span>
        </div>
      </DialogContent>
    </Dialog>
  )
}
