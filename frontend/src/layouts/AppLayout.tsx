import { useQuery } from '@tanstack/react-query'
import { LogOut, Menu, Moon, ShieldCheck, Sun, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { NavLink, Outlet, useLocation } from 'react-router'
import { DatasetPicker } from '@/components/common'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import { NAV } from '@/navigation'
import { useAuth } from '@/stores/auth'
import { useTheme } from '@/stores/theme'

interface Health { status: string; version: string; database: string }

function BackendStatus() {
  // Health returns 503 with a body when the DB is down, so read the body either way.
  const { data, isError } = useQuery({
    queryKey: ['health'],
    queryFn: async (): Promise<Health> => (await fetch('/api/health')).json(),
    refetchInterval: 15_000,
  })
  const ok = data?.status === 'ok'
  const label = isError ? 'API unreachable' : !data ? 'Checking…' : ok ? `API ${data.version}` : `DB ${data.database}`
  return (
    <span className="flex items-center gap-2 text-xs text-muted" title="Backend and database health">
      <span className={cn('h-2 w-2 rounded-full', isError || (data && !ok) ? 'bg-danger' : ok ? 'bg-ok' : 'bg-muted')} />
      {label}
    </span>
  )
}

export function AppLayout() {
  const { theme, toggle } = useTheme()
  const { user, logout } = useAuth()
  const [menu, setMenu] = useState(false) // phone-width navigation drawer
  const { pathname } = useLocation()
  useEffect(() => setMenu(false), [pathname])

  return (
    <div className="flex h-full">
      {menu && <div className="fixed inset-0 z-30 bg-black/40 md:hidden" onClick={() => setMenu(false)} aria-hidden />}
      <aside className={cn('fixed inset-y-0 left-0 z-40 flex w-60 shrink-0 flex-col border-r border-border bg-surface transition-transform md:static md:translate-x-0',
        menu ? 'translate-x-0' : '-translate-x-full')}>
        <div className="flex items-center gap-2 px-4 py-4">
          <ShieldCheck className="h-5 w-5 text-accent" />
          <div>
            <div className="font-semibold tracking-tight">TraceGuard</div>
            <div className="text-[11px] text-muted">Follow the money. Reveal the network.</div>
          </div>
          <Button variant="ghost" size="icon" className="ml-auto md:hidden" onClick={() => setMenu(false)} aria-label="Close menu"><X className="h-4 w-4" /></Button>
        </div>
        <nav className="flex-1 space-y-0.5 overflow-y-auto px-2 py-2">
          {NAV.map(({ path, label, icon: Icon }) => (
            <NavLink
              key={path}
              to={path}
              end={path === '/'}
              className={({ isActive }) =>
                cn('flex items-center gap-2.5 rounded-md px-2.5 py-1.5 text-[13px] text-muted hover:bg-surface-2 hover:text-text',
                  isActive && 'bg-surface-2 font-medium text-text')}
            >
              <Icon className="h-4 w-4" />
              {label}
            </NavLink>
          ))}
        </nav>
        <div className="border-t border-border px-4 py-3 text-[11px] leading-snug text-muted">
          Alerts are analytical leads for human review, not findings of wrongdoing.
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex min-h-12 flex-wrap items-center justify-between gap-2 border-b border-border bg-surface px-3 py-1.5 md:px-5">
          <div className="flex min-w-0 flex-wrap items-center gap-2 md:gap-4">
            <Button variant="ghost" size="icon" className="md:hidden" onClick={() => setMenu(true)} aria-label="Open menu"><Menu className="h-4 w-4" /></Button>
            <span className="hidden sm:inline-flex"><BackendStatus /></span>
            <DatasetPicker />
          </div>
          <div className="flex items-center gap-3">
            <span className="hidden text-xs text-muted sm:inline">
              {user?.username} · <span className="uppercase">{user?.role}</span>
            </span>
            <Button variant="ghost" size="icon" onClick={toggle} aria-label="Toggle theme">
              {theme === 'dark' ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            </Button>
            <Button variant="ghost" size="icon" onClick={logout} aria-label="Sign out">
              <LogOut className="h-4 w-4" />
            </Button>
          </div>
        </header>
        <main className="flex-1 overflow-y-auto p-3 md:p-6">
          <Outlet />
        </main>
      </div>
    </div>
  )
}
