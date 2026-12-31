import { useQuery } from '@tanstack/react-query'
import {
  Bot,
  Inbox,
  KeyRound,
  LayoutList,
  ListTodo,
  Menu,
  ScrollText,
  Server,
  Settings2,
  ShieldCheck,
  SquareTerminal,
  Waypoints,
  Workflow,
  type LucideIcon,
} from 'lucide-react'
import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, NavLink, Outlet, ScrollRestoration, useLocation } from 'react-router'
import { useLiveUpdates, type LiveState } from '@/api/live'
import { queries } from '@/api/queries'
import { Logo } from '@/components/logo'
import { IconButton } from '@/components/ui/button'
import { Drawer } from '@/components/ui/dialog'
import { Notice } from '@/components/ui/notice'
import { Status } from '@/components/ui/status'
import { cn } from '@/lib/cn'
import { AgentAccessControl, StoppedNotice } from './kill-switch'
import { RequireSession } from './session'
import { UserButton } from './user-button'

/** For a menu that could not be loaded: a click loads the page again, and the menu with it. */
const Reload: typeof import('./user-menu').default = () => <UserButton onClick={() => window.location.reload()} />
// A small extra must not take the shell down, and with it the way to stop all agents.
const LazyUserMenu = lazy(() => import('./user-menu').catch(() => ({ default: Reload })))
function UserMenu() {
  // A tap on the stand-in is kept: the menu opens as soon as it has loaded.
  const [wanted, setWanted] = useState(false)
  return (
    <Suspense fallback={<UserButton onClick={() => setWanted(true)} />}>
      <LazyUserMenu defaultOpen={wanted} />
    </Suspense>
  )
}

const NAVIGATION = [
  {
    group: null,
    items: [
      { to: '/', key: 'overview', icon: LayoutList },
      { to: '/approvals', key: 'approvals', icon: Inbox },
    ],
  },
  {
    group: 'infrastructure',
    items: [
      { to: '/servers', key: 'servers', icon: Server },
      { to: '/connections', key: 'connections', icon: Waypoints },
      { to: '/credentials', key: 'credentials', icon: KeyRound },
    ],
  },
  {
    group: 'access',
    items: [
      { to: '/agents', key: 'agents', icon: Bot },
      { to: '/policies', key: 'policies', icon: ShieldCheck },
      { to: '/workflows', key: 'workflows', icon: Workflow },
    ],
  },
  {
    group: 'activity',
    items: [
      { to: '/sessions', key: 'sessions', icon: SquareTerminal },
      { to: '/jobs', key: 'jobs', icon: ListTodo },
      { to: '/audit', key: 'audit', icon: ScrollText },
    ],
  },
  { group: null, items: [{ to: '/settings', key: 'settings', icon: Settings2 }] },
] as const satisfies { group: string | null; items: { to: string; key: string; icon: LucideIcon }[] }[]

function Navigation({ stopped, pending, onNavigate }: { stopped: boolean; pending: number; onNavigate?: () => void }) {
  const { t } = useTranslation()
  return (
    <nav aria-label={t('nav.label')} className="space-y-4 px-3 pb-6">
      <Link to="/" onClick={onNavigate} className="mb-0 flex h-14 w-fit items-center rounded-md px-2 focus-visible:-outline-offset-2">
        <Logo closed={stopped} />
      </Link>
      {NAVIGATION.map(({ group, items }, index) => (
        <div key={group ?? index}>
          {group && <p className="px-2 pb-1 text-sm text-ink-3">{t(`nav.group.${group}`)}</p>}
          <ul className="space-y-px">
            {items.map(({ to, key, icon: Icon }) => (
              <li key={to}>
                <NavLink
                  to={to}
                  end={to === '/'}
                  onClick={onNavigate}
                  className={({ isActive }) =>
                    cn(
                      'control-height flex items-center gap-2.5 rounded-md px-2',
                      isActive ? 'bg-accent-soft font-medium text-ink' : 'text-ink-2 hover:bg-hover hover:text-ink',
                    )
                  }
                >
                  {({ isActive }) => (
                    <>
                      <Icon className={cn('size-4 shrink-0', isActive ? 'text-accent' : 'text-ink-3')} aria-hidden />
                      <span className="flex-1 truncate">{t(`nav.${key}`)}</span>
                      {key === 'approvals' && pending > 0 && (
                        <span className="rounded-full bg-warn px-1.5 text-xs font-semibold text-canvas tabular-nums">
                          <span aria-hidden>{pending}</span>
                          <span className="sr-only">{t('nav.pending', { count: pending })}</span>
                        </span>
                      )}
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

function LiveIndicator({ state }: { state: LiveState }) {
  const { t } = useTranslation()
  const tone = state === 'live' ? 'ok' : state === 'lost' ? 'warn' : 'progress'
  return (
    <span role="status" title={t(`live.${state}Hint`)} className="flex">
      <Status tone={tone} className={state === 'lost' ? 'font-medium text-warn' : 'text-ink-3 max-lg:hidden'}>
        {t(`live.${state}`)}
      </Status>
    </span>
  )
}

export default function ShellRoute() {
  return (
    <RequireSession>
      <Shell />
    </RequireSession>
  )
}

/** Frame of every signed-in page: navigation, the state of the gate, live updates. */
function Shell() {
  const { t } = useTranslation()
  const live = useLiveUpdates()
  const location = useLocation()
  const [menuOpen, setMenuOpen] = useState(false)
  const main = useRef<HTMLElement>(null)
  const path = useRef(location.pathname)
  const { data: overview } = useQuery({
    ...queries.overview(),
    // Without the live connection the kill switch state must still not go stale.
    refetchInterval: live === 'live' ? false : 10_000,
  })
  const stopped = overview?.kill_switch ?? false
  const pending = overview?.pending_approvals ?? 0

  useEffect(() => {
    if (path.current === location.pathname) return
    path.current = location.pathname
    main.current?.focus({ preventScroll: true })
  }, [location.pathname])

  return (
    <div className="min-h-dvh lg:grid lg:grid-cols-[14.5rem_minmax(0,1fr)]">
      <a
        href="#main"
        className="fixed top-2 left-2 z-60 -translate-y-20 rounded-md bg-accent px-3 py-2 font-medium text-on-accent focus:translate-y-0"
      >
        {t('nav.skip')}
      </a>
      <div className="hidden border-r border-line bg-chrome lg:block">
        <div className="sticky top-0 max-h-dvh overflow-y-auto">
          <Navigation stopped={stopped} pending={pending} />
        </div>
      </div>
      <div className="min-w-0">
        <header
          className={cn(
            'sticky top-0 z-30 flex min-h-14 items-center gap-3 border-b px-4 py-2 md:px-8',
            stopped ? 'border-danger-fill bg-danger-fill text-white' : 'border-line bg-canvas',
          )}
        >
          <IconButton
            label={t('nav.open')}
            onClick={() => setMenuOpen(true)}
            className={cn('-ml-2 lg:hidden', stopped && 'self-start text-white hover:bg-danger-fill-hover hover:text-white')}
          >
            <Menu className="size-5" aria-hidden />
          </IconButton>
          {stopped ? (
            <StoppedNotice />
          ) : (
            <>
              <span className="flex lg:hidden">
                <Logo className="max-[26rem]:[&>span]:sr-only" />
              </span>
              <div className="ml-auto lg:ml-0">{overview && <AgentAccessControl />}</div>
            </>
          )}
          {!stopped && (
            <div className="flex items-center gap-3 lg:ml-auto">
              <LiveIndicator state={live} />
              <UserMenu />
            </div>
          )}
        </header>
        {stopped && (
          <div className="flex items-center justify-end gap-3 border-b border-line px-4 py-1 md:px-8">
            <LiveIndicator state={live} />
            <UserMenu />
          </div>
        )}
        <main ref={main} id="main" tabIndex={-1} className="max-w-7xl px-4 py-6 outline-none md:px-8 md:py-8">
          {overview && !overview.executor_connected && (
            <Notice tone="danger" title={t('system.executorDown')} className="mb-6">
              {t('system.executorDownHint')}
            </Notice>
          )}
          <Outlet />
        </main>
      </div>
      <Drawer open={menuOpen} onOpenChange={setMenuOpen} title={t('nav.label')}>
        <Navigation stopped={stopped} pending={pending} onNavigate={() => setMenuOpen(false)} />
      </Drawer>
      <ScrollRestoration />
    </div>
  )
}
