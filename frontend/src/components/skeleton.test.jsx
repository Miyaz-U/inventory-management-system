import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { json, renderApp, USERS } from '../test/utils.jsx'
import { FormSkeleton, ListSkeleton, PageSkeleton, TableSkeleton } from './Skeleton.jsx'
import { Button } from './ui.jsx'

const PRODUCT = { id: 1, style_code: 'TSH100', name: 'Classic Tee', brand_id: 1, category_id: 1, brand: { id: 1, name: 'Urban', is_active: true }, category: { id: 1, name: 'T-Shirts', is_active: true }, gender: 'men', unit: 'pcs', description: '', mrp: '799.00', selling_price: '699.00', cost_price: '280.0000', gst_rate: null, is_active: true, created_at: '2026-12-01T00:00:00Z', variant_count: 1, total_stock: '4.000' }
const page = (items) => ({ items, total: items.length, page: 1, page_size: 20 })

/**
 * fetch mock where answers for `gated` paths wait until the test releases them, so the loading state can be
 * inspected. Everything else answers at once from `routes`.
 */
function gatedServer(gated, routes) {
  const waiting = []
  const calls = []
  vi.spyOn(globalThis, 'fetch').mockImplementation((url) => {
    const [path, query = ''] = url.replace('/api/v1', '').split('?')
    calls.push({ path, query })
    if (path === gated) {
      return new Promise((resolve) => waiting.push({ query, answer: (status, body) => resolve(json(status, body)) }))
    }
    const r = routes[path]
    return r ? json(r[0], r[1]) : json(404, { detail: `No mock for ${path}` })
  })
  return { waiting, calls }
}
const ME = { '/auth/me': [200, USERS.manager], '/demo-data': [200, { label: 'none' }], '/brands': [200, [PRODUCT.brand]], '/categories': [200, [PRODUCT.category]] }

describe('shared skeleton components', () => {
  it('announce loading once, hide the placeholder shapes, and animate only when motion is allowed', () => {
    render(<TableSkeleton head={['Product', { label: 'Price', right: true }]} rows={3} label="Loading products…" />)
    const region = screen.getByRole('status')
    expect(region).toHaveAttribute('aria-busy', 'true')
    expect(region).toHaveTextContent('Loading products…')
    // The placeholder table is hidden from assistive tech, so there is no fake "table" with empty cells.
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    expect(screen.getAllByTestId('skeleton-row')).toHaveLength(3)
    // Real column headings keep the widths of the loaded table.
    expect(within(region).getByText('Price')).toBeInTheDocument()
    const bones = region.querySelectorAll('[data-skeleton]')
    expect(bones.length).toBeGreaterThan(0)
    // Pulse only under `prefers-reduced-motion: no-preference`; never the always-on `animate-pulse`.
    for (const b of bones) {
      expect(b.className).toContain('motion-safe:animate-pulse')
      expect(b.className.split(/\s+/)).not.toContain('animate-pulse')
      expect(b).toHaveAttribute('aria-hidden')
    }
  })

  it('provide list, form and page layouts with their own labels', () => {
    render(<><ListSkeleton items={2} label="Loading prices…" /><FormSkeleton title="Store details" label="Loading settings…" /><PageSkeleton /></>)
    expect(screen.getAllByRole('status')).toHaveLength(3)
    expect(screen.getByText('Loading prices…')).toBeInTheDocument()
    expect(screen.getByText('Store details')).toBeInTheDocument()
    expect(screen.getAllByTestId('skeleton-field').length).toBe(6)
    expect(screen.getByTestId('page-skeleton')).toBeInTheDocument()
  })

  it('leave button-level loading feedback unchanged: spinner icon and disabled while busy', async () => {
    const onClick = vi.fn()
    const { rerender } = render(<Button loading onClick={onClick}>Save</Button>)
    const btn = screen.getByRole('button', { name: 'Save' })
    expect(btn).toBeDisabled()
    expect(btn.querySelector('svg.animate-spin')).not.toBeNull()
    expect(btn.querySelector('[data-skeleton]')).toBeNull()
    await userEvent.click(btn)
    expect(onClick).not.toHaveBeenCalled()
    rerender(<Button onClick={onClick}>Save</Button>)
    expect(btn).toBeEnabled()
    expect(btn.querySelector('svg.animate-spin')).toBeNull()
  })
})

describe('list page loading (Products)', () => {
  it('shows a table skeleton, then the rows; filtering shows the skeleton again instead of stale rows', async () => {
    const { waiting } = gatedServer('/products', ME)
    renderApp('/products', { as: 'manager' })
    // First load: skeleton immediately, with the real column headings and no product data.
    await waitFor(() => expect(waiting).toHaveLength(1))
    expect(screen.getByTestId('skeleton-table')).toBeInTheDocument()
    expect(screen.queryByText('Classic Tee')).not.toBeInTheDocument()

    waiting[0].answer(200, page([PRODUCT]))
    expect(await screen.findByRole('link', { name: 'Classic Tee' })).toBeInTheDocument()
    expect(screen.queryByTestId('skeleton-table')).not.toBeInTheDocument()

    // Filter change: the old rows go away while the new page loads (decision A).
    await userEvent.selectOptions(screen.getByLabelText('Filter by brand'), '1')
    await waitFor(() => expect(waiting).toHaveLength(2))
    expect(waiting[1].query).toContain('brand_id=1')
    expect(screen.getByTestId('skeleton-table')).toBeInTheDocument()
    expect(screen.queryByText('Classic Tee')).not.toBeInTheDocument()

    waiting[1].answer(200, page([]))
    // Successful empty answer: the existing empty state, no skeleton.
    expect(await screen.findByText(/No products/i)).toBeInTheDocument()
    expect(screen.queryByTestId('skeleton-table')).not.toBeInTheDocument()
  })

  it('replaces the skeleton with the error message when the request fails', async () => {
    const { waiting } = gatedServer('/products', ME)
    renderApp('/products', { as: 'manager' })
    await waitFor(() => expect(waiting).toHaveLength(1))
    expect(screen.getByTestId('skeleton-table')).toBeInTheDocument()
    waiting[0].answer(500, { detail: 'Database unavailable' })
    expect(await screen.findByText('Database unavailable')).toBeInTheDocument()
    expect(screen.queryByTestId('skeleton-table')).not.toBeInTheDocument()
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })
})

describe('form and dialog loading', () => {
  it('Store settings shows a form skeleton, then the form', async () => {
    const SETTINGS = { store_name: 'Trendz', address: '', phone: '', gstin: '', invoice_prefix: 'INV', gst_slab_threshold: '2500.00', gst_rate_low: '5.00', gst_rate_high: '18.00', cashier_max_discount_pct: '10.00', return_window_days: 30, default_reorder_level: 5, state: '' }
    const { waiting } = gatedServer('/settings', { '/auth/me': [200, USERS.admin], '/demo-data': [200, { label: 'none' }] })
    renderApp('/settings', { as: 'admin' })
    await waitFor(() => expect(waiting).toHaveLength(1))
    expect(screen.getByText('Loading settings…')).toBeInTheDocument()
    expect(screen.getAllByTestId('skeleton-field').length).toBeGreaterThan(0)
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
    waiting[0].answer(200, SETTINGS)
    expect(await screen.findByDisplayValue('Trendz')).toBeInTheDocument()
    expect(screen.queryByText('Loading settings…')).not.toBeInTheDocument()
  })
})

describe('app start-up', () => {
  it('shows the page skeleton while the sign-in is checked, not a spinner', async () => {
    const { waiting } = gatedServer('/auth/me', {})
    renderApp('/', { as: 'manager' })
    await waitFor(() => expect(waiting).toHaveLength(1))
    expect(screen.getByTestId('page-skeleton')).toBeInTheDocument()
    expect(document.querySelector('.animate-spin')).toBeNull()
    waiting[0].answer(401, { detail: 'expired' })
    expect(await screen.findByRole('button', { name: /sign in/i })).toBeInTheDocument()
    expect(screen.queryByTestId('page-skeleton')).not.toBeInTheDocument()
  })
})
