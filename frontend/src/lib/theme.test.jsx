import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { mockApi, renderApp, USERS } from '../test/utils.jsx'
import { Button } from '../components/ui.jsx'
import { CHART_COLORS, readPreference, resolveTheme, THEME_KEY, ThemeProvider, ThemeToggle, useChartColors, useTheme } from './theme.jsx'

// A controllable prefers-color-scheme media query.
function stubSystem(dark) {
  const listeners = new Set()
  const mq = { matches: dark, media: '(prefers-color-scheme: dark)', addEventListener: (_, f) => listeners.add(f), removeEventListener: (_, f) => listeners.delete(f) }
  vi.stubGlobal('matchMedia', () => mq)
  return (next) => act(() => { mq.matches = next; listeners.forEach((f) => f({ matches: next })) })
}

function Probe() {
  const { preference, theme } = useTheme()
  return <p data-testid="probe">{preference}/{theme}</p>
}
const mount = () => render(<ThemeProvider><ThemeToggle /><Probe /></ThemeProvider>)
const html = () => document.documentElement.getAttribute('data-theme')
const radio = (name) => screen.getByRole('radio', { name: `${name} theme` })

afterEach(() => vi.unstubAllGlobals())

describe('theme preference', () => {
  it('defaults to System and follows the device setting live', () => {
    const setSystem = stubSystem(true)
    mount()
    expect(screen.getByTestId('probe')).toHaveTextContent('system/dark')
    expect(html()).toBe('dark')
    expect(radio('System')).toHaveAttribute('aria-checked', 'true')
    setSystem(false)
    expect(html()).toBe('light')
    expect(screen.getByTestId('probe')).toHaveTextContent('system/light')
  })

  it('switches immediately, saves the choice and restores it on the next load', async () => {
    stubSystem(false)
    const { unmount } = mount()
    await userEvent.click(radio('Dark'))
    expect(html()).toBe('dark')
    expect(localStorage.getItem(THEME_KEY)).toBe('dark')
    expect(radio('Dark')).toHaveAttribute('aria-checked', 'true')
    expect(radio('Light')).toHaveAttribute('aria-checked', 'false')
    unmount()
    mount()
    expect(screen.getByTestId('probe')).toHaveTextContent('dark/dark')
    await userEvent.click(radio('Light'))
    expect(html()).toBe('light')
    expect(localStorage.getItem(THEME_KEY)).toBe('light')
  })

  it('an explicit choice wins over the device setting', async () => {
    const setSystem = stubSystem(false)
    mount()
    await userEvent.click(radio('Light'))
    setSystem(true)
    expect(html()).toBe('light')
  })

  it('ignores invalid stored values and survives blocked storage', async () => {
    localStorage.setItem(THEME_KEY, 'purple')
    expect(readPreference()).toBe('system')
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('blocked') })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('blocked') })
    stubSystem(false)
    mount()
    expect(html()).toBe('light')
    await userEvent.click(radio('Dark'))
    expect(html()).toBe('dark') // still applies for this page
  })

  it('works without matchMedia (System resolves to light)', () => {
    vi.stubGlobal('matchMedia', undefined)
    mount()
    expect(html()).toBe('light')
    expect(resolveTheme('system', false)).toBe('light')
    expect(resolveTheme('dark', false)).toBe('dark')
  })

  it('follows a change made in another tab', () => {
    stubSystem(false)
    mount()
    act(() => {
      localStorage.setItem(THEME_KEY, 'dark')
      window.dispatchEvent(new StorageEvent('storage', { key: THEME_KEY }))
    })
    expect(html()).toBe('dark')
  })
})

describe('theme toggle', () => {
  it('is a labelled radio group operable with arrow keys', async () => {
    stubSystem(false)
    mount()
    expect(screen.getByRole('radiogroup', { name: 'Theme' })).toBeInTheDocument()
    expect(screen.getAllByRole('radio')).toHaveLength(3)
    expect(radio('System')).toHaveAttribute('tabindex', '0')
    expect(radio('Dark')).toHaveAttribute('tabindex', '-1')
    radio('System').focus()
    await userEvent.keyboard('{ArrowRight}')
    expect(html()).toBe('dark')
    expect(radio('Dark')).toHaveFocus()
    await userEvent.keyboard('{ArrowRight}') // wraps around
    expect(html()).toBe('light')
    await userEvent.keyboard('{ArrowLeft}')
    expect(html()).toBe('dark')
  })

  it('appears on the login page, in the sidebar and in the mobile header', async () => {
    stubSystem(false)
    mockApi({})
    const { unmount } = renderApp('/login')
    expect(await screen.findByRole('radiogroup', { name: 'Theme' })).toBeInTheDocument()
    unmount()
    mockApi({ 'GET /auth/me': [200, USERS.manager], 'GET /dashboard': [500, { detail: 'x' }] })
    renderApp('/dashboard', { as: 'manager' })
    await screen.findByRole('navigation', { name: 'Main' })
    // sidebar (desktop) + mobile header; the slide-out menu reuses the sidebar
    expect(screen.getAllByRole('radiogroup', { name: 'Theme' })).toHaveLength(2)
    await userEvent.click(screen.getAllByRole('radio', { name: 'Dark theme' })[0])
    expect(html()).toBe('dark')
    screen.getAllByRole('radio', { name: 'Dark theme' }).forEach((r) => expect(r).toHaveAttribute('aria-checked', 'true'))
    await userEvent.click(screen.getByRole('button', { name: 'Open menu' }))
    expect(screen.getAllByRole('radiogroup', { name: 'Theme' })).toHaveLength(3)
  })
})

describe('T2 exceptions', () => {
  function Chart() {
    const c = useChartColors()
    return <p data-testid="chart">{[c.grid, c.axis, c.sales, c.cash, c.upi, c.card, c.tooltipProps.contentStyle.background].join(' ')}</p>
  }

  it('gives charts the colours of the current theme and updates them on a switch', async () => {
    stubSystem(false)
    render(<ThemeProvider><ThemeToggle /><Chart /></ThemeProvider>)
    const want = (t) => { const c = CHART_COLORS[t]; return [c.grid, c.axis, c.sales, c.cash, c.upi, c.card, c.tooltip.background].join(' ') }
    expect(screen.getByTestId('chart')).toHaveTextContent(want('light'))
    await userEvent.click(radio('Dark'))
    expect(screen.getByTestId('chart')).toHaveTextContent(want('dark'))
    // the light chart colours are exactly the ones used before theming
    expect(CHART_COLORS.light).toMatchObject({ grid: '#e2e8f0', axis: '#64748b', sales: '#e11d48', cash: '#10b981', upi: '#e11d48', card: '#0ea5e9' })
  })

  it('solid buttons use the fixed (never remapped) colours', () => {
    render(<><Button>Save</Button><Button variant="danger">Delete</Button></>)
    expect(screen.getByRole('button', { name: 'Save' })).toHaveClass('bg-brand-solid', 'text-on-brand', 'hover:bg-brand-solid-hover')
    expect(screen.getByRole('button', { name: 'Delete' })).toHaveClass('bg-danger-solid', 'text-on-brand', 'hover:bg-danger-solid-hover')
  })
})
