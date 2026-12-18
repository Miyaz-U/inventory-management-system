import { act, renderHook, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeAll, describe, expect, it, vi } from 'vitest'
import { useApi } from '../lib/useApi.js'
import { json, renderApp, USERS } from '../test/utils.jsx'

// Dashboard is lazy-loaded; load its code before the timed parts (see pages.test.jsx).
beforeAll(() => import('./Dashboard.jsx'), 30_000)

const dash = (top, { sales = '1000.00', bills = 2 } = {}) => ({
  today: { sales, bills, items_sold: '3.000' },
  stock_value: '476380.00',
  low_stock_count: 4,
  active_products: 8,
  last_30_days: { net_sales: '50000.00', bills: 20 },
  sales_trend: [{ date: '2026-12-14', net_sales: '1000.00', bills: 2 }],
  top_products: top,
  payment_mix: [{ method: 'cash', amount: '600.00' }, { method: 'upi', amount: '400.00' }, { method: 'card', amount: '0.00' }],
})
const BEFORE = dash([
  { product_id: 1, name: 'Classic Crew T-Shirt', quantity: '40.000', revenue: '27960.00' },
  { product_id: 2, name: 'Slim Fit Jeans', quantity: '12.000', revenue: '23988.00' },
])
// After: T-Shirt gone (deleted), Jeans modified, Cotton Kurti new; today's figures changed.
const AFTER = dash([
  { product_id: 2, name: 'Slim Fit Jeans', quantity: '15.000', revenue: '29985.00' },
  { product_id: 3, name: 'Cotton Kurti', quantity: '9.000', revenue: '11691.00' },
], { sales: '3999.00', bills: 5 })

/** fetch mock: /dashboard answers come from a queue the test controls; everything else answers at once. */
function server() {
  const pending = []
  const calls = []
  vi.spyOn(globalThis, 'fetch').mockImplementation((url, init = {}) => {
    const path = url.replace('/api/v1', '').split('?')[0]
    if (path === '/auth/me') return json(200, USERS.manager)
    if (path === '/demo-data') return json(200, { label: 'none' })
    if (path !== '/dashboard') return json(404, { detail: 'no mock' })
    calls.push({ cache: init.cache, signal: init.signal })
    return new Promise((resolve, reject) => {
      pending.push({ resolve, reject, signal: init.signal })
      init.signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')))
    })
  })
  const answer = async (status, body) => {
    await waitFor(() => expect(pending.length).toBeGreaterThan(0))
    await act(async () => { await pending.shift().resolve(await json(status, body)) })
  }
  return { calls, pending, answer }
}

const refreshButton = () => screen.getByRole('button', { name: 'Refresh dashboard' })
const topProducts = () => within(screen.getByRole('table'))

async function openWith(srv, body) {
  renderApp('/dashboard', { as: 'manager' })
  expect(await screen.findByTestId('dashboard-skeleton')).toBeInTheDocument() // first load uses the skeleton too
  await srv.answer(200, body)
  expect(await screen.findByTestId("stat-Today's sales")).toHaveTextContent('₹1,000.00')
}

describe('dashboard refresh', () => {
  it('clears the old figures at once, shows loading, refetches and replaces the whole state', async () => {
    const srv = server()
    await openWith(srv, BEFORE)
    expect(srv.calls).toHaveLength(1)
    expect(refreshButton()).toBeEnabled()

    await userEvent.click(refreshButton())
    // old data cleared immediately; loading shown on the page and on the button
    expect(screen.queryByTestId("stat-Today's sales")).not.toBeInTheDocument()
    expect(screen.queryByText('Classic Crew T-Shirt')).not.toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('Loading the latest figures…')
    // skeleton in the Dashboard's own layout: 4 stat cards, 2 charts, a 5-row table
    const skeleton = screen.getByTestId('dashboard-skeleton')
    expect(skeleton).toHaveAttribute('aria-busy', 'true')
    expect(within(skeleton).getAllByTestId('skeleton-stat')).toHaveLength(4)
    expect(within(skeleton).getByTestId('skeleton-chart')).toBeInTheDocument()
    expect(within(skeleton).getByTestId('skeleton-pie')).toBeInTheDocument()
    expect(within(skeleton).getAllByTestId('skeleton-row')).toHaveLength(5)
    expect(skeleton).not.toHaveTextContent(/₹|bills|Classic Crew|Slim Fit/) // no old figures or records
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    expect(refreshButton()).toBeDisabled()
    expect(refreshButton()).toHaveAttribute('aria-busy', 'true')
    expect(refreshButton()).toHaveTextContent('Refreshing…')
    // one new request to the same endpoint, bypassing the browser cache
    expect(srv.calls).toHaveLength(2)
    expect(srv.calls[1].cache).toBe('no-store')

    // still pending: the skeleton stays
    await new Promise((r) => setTimeout(r, 50))
    expect(screen.getByTestId('dashboard-skeleton')).toBeInTheDocument()
    await srv.answer(200, AFTER)
    expect(await screen.findByTestId("stat-Today's sales")).toHaveTextContent('₹3,999.00')
    expect(screen.queryByTestId('dashboard-skeleton')).not.toBeInTheDocument()
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
    expect(screen.getByText('Net of refunds · 5 bills issued')).toBeInTheDocument()
    const rows = topProducts()
    expect(rows.queryByText('Classic Crew T-Shirt')).not.toBeInTheDocument() // deleted
    expect(rows.getAllByText('Slim Fit Jeans')).toHaveLength(1) // not duplicated
    expect(rows.getByText('₹29,985')).toBeInTheDocument() // modified
    expect(rows.getByText('Cotton Kurti')).toBeInTheDocument() // added
    expect(rows.getAllByRole('row')).toHaveLength(3) // header + exactly the 2 new rows
    // button back to normal
    expect(refreshButton()).toBeEnabled()
    expect(refreshButton()).toHaveAttribute('aria-busy', 'false')
    expect(refreshButton()).toHaveTextContent('Refresh')
  })

  it('rapid clicks start only one request', async () => {
    const srv = server()
    await openWith(srv, BEFORE)
    const button = refreshButton()
    await userEvent.click(button)
    await userEvent.click(button)
    await userEvent.click(button)
    expect(srv.calls).toHaveLength(2) // initial load + one refresh
    await srv.answer(200, AFTER)
    expect(await screen.findByText('Cotton Kurti')).toBeInTheDocument()
    expect(srv.calls).toHaveLength(2)
  })

  it('a failed refresh shows an error, no stale figures, clears loading, and Try again recovers', async () => {
    const srv = server()
    await openWith(srv, BEFORE)
    await userEvent.click(refreshButton())
    await srv.answer(500, null)
    expect(await screen.findByRole('alert')).toHaveTextContent('Server error. Please try again.')
    expect(screen.getByText(/could not be loaded, so no figures are shown/)).toBeInTheDocument()
    expect(screen.queryByTestId("stat-Today's sales")).not.toBeInTheDocument()
    expect(screen.queryByText('Classic Crew T-Shirt')).not.toBeInTheDocument()
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
    expect(screen.queryByTestId('dashboard-skeleton')).not.toBeInTheDocument()
    expect(refreshButton()).toBeEnabled()
    expect(refreshButton()).toHaveAttribute('aria-busy', 'false')

    await userEvent.click(screen.getByRole('button', { name: /Try again/ }))
    expect(srv.calls).toHaveLength(3)
    expect(screen.getByTestId('dashboard-skeleton')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(refreshButton()).toBeDisabled()
    await srv.answer(200, AFTER)
    expect(await screen.findByText('Cotton Kurti')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('a network failure is reported, not swallowed', async () => {
    const srv = server()
    await openWith(srv, BEFORE)
    await userEvent.click(refreshButton())
    await waitFor(() => expect(srv.pending).toHaveLength(1))
    await act(async () => { srv.pending.shift().reject(new TypeError('Failed to fetch')) })
    expect(await screen.findByRole('alert')).toHaveTextContent('Cannot reach the server. Check your connection.')
    expect(refreshButton()).toBeEnabled()
  })
})

describe('useApi reload', () => {
  it('runs one reload at a time, keeps data unless asked to clear, and cancels on unmount', async () => {
    const srv = server()
    const { result, unmount } = renderHook(() => useApi('/dashboard'))
    await srv.answer(200, BEFORE)
    await waitFor(() => expect(result.current.data).toEqual(BEFORE))

    // default reload keeps the current data while loading (unchanged behaviour for other pages)
    let first, second
    act(() => { first = result.current.reload(); second = result.current.reload() })
    expect(first).toBe(second)
    expect(srv.calls).toHaveLength(2)
    expect(srv.calls[1].cache).toBeUndefined()
    expect(result.current).toMatchObject({ loading: true, data: BEFORE })
    await srv.answer(200, AFTER)
    await waitFor(() => expect(result.current).toMatchObject({ loading: false, data: AFTER, error: null }))

    // after it settles a new reload may start; clear drops the data at once
    act(() => { result.current.reload({ clear: true, fresh: true }) })
    expect(srv.calls).toHaveLength(3)
    expect(result.current).toMatchObject({ loading: true, data: null })
    unmount()
    expect(srv.calls[2].signal.aborted).toBe(true)
  })
})
