import { Monitor, Moon, Sun } from 'lucide-react'
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'

// Theme preference: 'light' | 'dark' | 'system' (default), saved per browser in localStorage.
// index.html applies it before the first paint with the same key and rules; this provider keeps
// <html data-theme> in sync afterwards (switching, the device setting in System mode, other tabs).
export const THEME_KEY = 'trendz.theme'
export const PREFERENCES = ['light', 'dark', 'system']
const DARK_QUERY = '(prefers-color-scheme: dark)'

export function readPreference() {
  try {
    const v = localStorage.getItem(THEME_KEY)
    return PREFERENCES.includes(v) ? v : 'system'
  } catch {
    return 'system'
  }
}

function savePreference(v) {
  try {
    localStorage.setItem(THEME_KEY, v)
  } catch {
    // storage blocked (private mode / policy): the choice still applies for this page
  }
}

const systemQuery = () => (typeof window !== 'undefined' && window.matchMedia ? window.matchMedia(DARK_QUERY) : null)

export const resolveTheme = (pref, systemDark) => (pref === 'system' ? (systemDark ? 'dark' : 'light') : pref)

const ThemeContext = createContext(null)

export function ThemeProvider({ children }) {
  const [preference, setPref] = useState(readPreference)
  const [systemDark, setSystemDark] = useState(() => !!systemQuery()?.matches)

  useEffect(() => {
    const mq = systemQuery()
    if (!mq) return undefined
    const on = (e) => setSystemDark(e.matches)
    mq.addEventListener?.('change', on)
    return () => mq.removeEventListener?.('change', on)
  }, [])

  // another tab changed the preference
  useEffect(() => {
    const on = (e) => { if (e.key === THEME_KEY) setPref(readPreference()) }
    window.addEventListener('storage', on)
    return () => window.removeEventListener('storage', on)
  }, [])

  const theme = resolveTheme(preference, systemDark)
  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme)
  }, [theme])

  const setPreference = useCallback((v) => {
    if (!PREFERENCES.includes(v)) return
    savePreference(v)
    setPref(v)
  }, [])

  const value = useMemo(() => ({ preference, theme, setPreference }), [preference, theme, setPreference])
  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>
}

export function useTheme() {
  const ctx = useContext(ThemeContext)
  if (!ctx) throw new Error('useTheme must be used inside <ThemeProvider>')
  return ctx
}

// Chart colours per theme (Recharts takes colours as props, so they cannot come from CSS classes).
// Light values are the ones the charts used before theming; dark ones are lighter so they read on dark cards.
export const CHART_COLORS = {
  light: {
    grid: '#e2e8f0', axis: '#64748b', sales: '#e11d48', cash: '#059669', upi: '#e11d48', card: '#0284c7',
    tooltip: { background: '#ffffff', border: '#e2e8f0', text: '#0f172a' }, cursor: '#f1f5f9',
  },
  dark: {
    grid: '#334155', axis: '#94a3b8', sales: '#fb7185', cash: '#34d399', upi: '#fb7185', card: '#38bdf8',
    tooltip: { background: '#0f172a', border: '#334155', text: '#e2e8f0' }, cursor: '#1e293b',
  },
}

/** Colours for Recharts in the current theme; changes immediately when the theme switches. */
export function useChartColors() {
  const c = CHART_COLORS[useTheme().theme] ?? CHART_COLORS.light
  return useMemo(() => ({
    ...c,
    tooltipProps: {
      contentStyle: { background: c.tooltip.background, borderColor: c.tooltip.border, color: c.tooltip.text, borderRadius: 8 },
      labelStyle: { color: c.tooltip.text },
      itemStyle: { color: c.tooltip.text },
      cursor: { fill: c.cursor, stroke: c.grid },
    },
  }), [c])
}

const OPTIONS = [
  { value: 'light', label: 'Light', icon: Sun },
  { value: 'system', label: 'System', icon: Monitor },
  { value: 'dark', label: 'Dark', icon: Moon },
]

const TONES = {
  // on the always-dark sidebar
  sidebar: { group: 'bg-chalk/5 ring-1 ring-chalk/10', on: 'bg-chalk/15 text-chalk', off: 'text-ink-400 hover:text-chalk' },
  // on page surfaces (login page, mobile header)
  surface: { group: 'bg-slate-100 ring-1 ring-slate-200', on: 'bg-white text-slate-900 shadow-sm', off: 'text-slate-500 hover:text-slate-900' },
}

/** Light / System / Dark selector: an accessible radio group (arrow keys move and select). */
export function ThemeToggle({ tone = 'surface', className = '' }) {
  const { preference, setPreference } = useTheme()
  const refs = useRef([])
  const t = TONES[tone]
  const move = (i, delta) => {
    const next = (i + delta + OPTIONS.length) % OPTIONS.length
    setPreference(OPTIONS[next].value)
    refs.current[next]?.focus()
  }
  return (
    <div role="radiogroup" aria-label="Theme" className={`inline-flex items-center gap-0.5 rounded-lg p-0.5 ${t.group} ${className}`}>
      {OPTIONS.map(({ value, label, icon: Icon }, i) => {
        const on = preference === value
        return (
          <button
            key={value}
            ref={(el) => { refs.current[i] = el }}
            type="button"
            role="radio"
            aria-checked={on}
            aria-label={`${label} theme`}
            title={`${label} theme`}
            tabIndex={on ? 0 : -1}
            onClick={() => setPreference(value)}
            onKeyDown={(e) => {
              if (e.key === 'ArrowRight' || e.key === 'ArrowDown') { e.preventDefault(); move(i, 1) }
              if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') { e.preventDefault(); move(i, -1) }
            }}
            className={`rounded-md p-1.5 transition ${on ? t.on : t.off}`}
          >
            <Icon className="size-4" aria-hidden />
          </button>
        )
      })}
    </div>
  )
}
