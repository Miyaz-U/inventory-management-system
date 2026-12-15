import { FlaskConical, LogOut, Menu, Shirt, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { NavLink, Outlet, useLocation } from 'react-router-dom'
import { useAuth } from '../lib/auth.jsx'
import { ThemeToggle } from '../lib/theme.jsx'
import { navFor } from '../lib/nav.js'
import { useApi } from '../lib/useApi.js'

const ROLE_LABEL = { admin: 'Administrator', manager: 'Manager', cashier: 'Cashier' }

function Sidebar({ onNavigate }) {
  const { user, logout } = useAuth()
  return (
    <div className="flex h-full flex-col bg-slate-900 text-slate-300">
      <div className="flex items-center gap-2 px-5 py-5">
        <span className="rounded-lg bg-brand-600 p-1.5 text-white">
          <Shirt className="size-5" aria-hidden />
        </span>
        <div>
          <p className="text-sm font-semibold text-white">Trendz Retail</p>
          <p className="text-xs text-slate-400">Inventory &amp; POS</p>
        </div>
      </div>
      <nav aria-label="Main" className="flex-1 space-y-1 overflow-y-auto px-3 pb-4">
        {navFor(user.role).map(({ to, label, icon: Icon, section }, i, arr) => (
          <div key={to}>
          {section && section !== arr[i - 1]?.section && (
            <p className="px-3 pb-1 pt-4 text-[11px] font-semibold uppercase tracking-wider text-slate-500">{section}</p>
          )}
          <NavLink
            to={to}
            end={to === '/products' ? false : undefined}
            onClick={onNavigate}
            className={({ isActive }) =>
              `flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition ${
                isActive ? 'bg-white/10 text-white' : 'hover:bg-white/5 hover:text-white'
              }`
            }
          >
            <Icon className="size-4" aria-hidden />
            {label}
          </NavLink>
          </div>
        ))}
      </nav>
      <div className="border-t border-white/10 p-4">
        <p className="truncate text-sm font-medium text-white">{user.full_name}</p>
        <p className="text-xs text-slate-400">{ROLE_LABEL[user.role]}</p>
        <ThemeToggle tone="sidebar" className="mt-3" />
        <button
          onClick={logout}
          className="mt-3 flex w-full items-center gap-2 rounded-lg px-3 py-2 text-sm hover:bg-white/5 hover:text-white"
        >
          <LogOut className="size-4" aria-hidden /> Sign out
        </button>
      </div>
    </div>
  )
}

/** Shown on every page (and on print-outs) while the store holds simulated demo data. */
export function DemoDataBanner() {
  const { data } = useApi('/demo-data')
  if (!data || (data.label !== 'simulated' && data.label !== 'mixed')) return null
  const mixed = data.label === 'mixed'
  return (
    <div role="status" data-testid="demo-banner" className={`flex items-start gap-2 px-4 py-2 text-sm sm:px-6 lg:px-8 ${mixed ? 'bg-amber-50 text-amber-900' : 'bg-red-50 text-red-800'}`}>
      <FlaskConical className="mt-0.5 size-4 shrink-0" aria-hidden />
      <span>
        <strong>{mixed ? 'Mixed data:' : 'Simulated demo data:'}</strong>{' '}
        {mixed
          ? `this store includes ${data.days}-day simulated demo history plus ${data.real_sales} real sale(s). Figures mix both; treat them with caution.`
          : `all sales, stock history and demo calendar entries are simulated (${data.days} days). They are not real business data.`}
      </span>
    </div>
  )
}

export default function Layout() {
  const [open, setOpen] = useState(false)
  const location = useLocation()
  useEffect(() => setOpen(false), [location.pathname])

  return (
    <div className="min-h-screen lg:flex">
      <aside className="hidden w-64 shrink-0 lg:fixed lg:inset-y-0 lg:block print:!hidden">
        <Sidebar />
      </aside>
      {open && (
        <div className="fixed inset-0 z-40 lg:hidden">
          <div className="absolute inset-0 bg-slate-900/50" onClick={() => setOpen(false)} />
          <aside className="absolute inset-y-0 left-0 w-64">
            <Sidebar onNavigate={() => setOpen(false)} />
          </aside>
          <button
            onClick={() => setOpen(false)}
            aria-label="Close menu"
            className="absolute left-66 top-4 rounded-full bg-white p-1.5 text-slate-700"
          >
            <X className="size-5" />
          </button>
        </div>
      )}
      <div className="flex-1 lg:pl-64 print:!pl-0">
        <header className="sticky top-0 z-30 flex items-center gap-3 border-b border-slate-200 bg-white/90 px-4 py-3 backdrop-blur lg:hidden print:hidden">
          <button onClick={() => setOpen(true)} aria-label="Open menu" className="rounded-lg p-1.5 hover:bg-slate-100">
            <Menu className="size-5" />
          </button>
          <span className="font-semibold">Trendz Retail</span>
          <ThemeToggle className="ml-auto" />
        </header>
        <DemoDataBanner />
        <main className="mx-auto max-w-7xl p-4 sm:p-6 lg:p-8 print:max-w-none print:p-0">
          <Outlet />
        </main>
      </div>
    </div>
  )
}
