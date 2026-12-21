// Regression: pressing Enter on a product name in the supplier price form crashed with
// "Cannot read properties of null (reading 'product_name')" and left "No item chosen."
import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { exactMatch } from '../components/widgets.jsx'
import { api } from '../lib/api.js'
import { json, mockApi, renderApp, USERS } from '../test/utils.jsx'

const page = (items) => ({ items, total: items.length, page: 1, page_size: 25 })
const SUP = { id: 1, name: 'Sunrise Garments', phone: '', email: '', gstin: '', address: '', is_active: true, lead_time_days: null, order_charge: null }
const v = (id, size, sku) => ({ id, product_id: 5, sku, barcode: `89000000000${id}`, product_name: 'Cotton Kurti', size, color: 'Maroon', unit: 'pcs', price: '899', avg_cost: '400', stock_qty: '6' })
const XL = v(21, 'XL', 'KUR100-MAR-XL')
const L = v(20, 'L', 'KUR100-MAR-L')
const LABEL = 'Cotton Kurti XL · Maroon (KUR100-MAR-XL)'

/** Open the Add price form; `search` answers GET /variants/search by the query it receives. */
async function openForm(search) {
  const calls = mockApi({
    'GET /auth/me': [200, USERS.manager],
    'GET /suppliers': [200, page([SUP])],
    'GET /suppliers/1/prices': [200, page([])],
    'POST /suppliers/1/prices': (b) => [201, { id: 9, lineage_id: 9, supplier_id: 1, ...b, target_label: LABEL }],
  })
  const real = globalThis.fetch.getMockImplementation() // the route table from mockApi
  globalThis.fetch.mockImplementation((url, init) => {
    if (url.includes('/variants/search')) return json(200, search(new URL(url, 'http://x').searchParams.get('q')))
    return real(url, init)
  })
  renderApp('/suppliers', { as: 'manager' })
  await userEvent.click(await screen.findByRole('button', { name: 'Prices from Sunrise Garments' }))
  const dialog = screen.getByRole('dialog', { name: /Price list/ })
  await userEvent.click(await within(dialog).findByRole('button', { name: /add price/i }))
  return { calls, dialog, box: within(dialog).getByLabelText('Find product variant') }
}

describe('exactMatch', () => {
  it('matches the typed "name size/colour", SKU or barcode, and nothing ambiguous', () => {
    expect(exactMatch([L, XL], 'Cotton Kurti XL/Maroon')).toBe(XL)
    expect(exactMatch([L, XL], 'cotton kurti  xl · maroon')).toBe(XL)
    expect(exactMatch([L, XL], 'kur100-mar-l')).toBe(L)
    expect(exactMatch([L, XL], XL.barcode)).toBe(XL)
    expect(exactMatch([L, XL], 'Cotton Kurti')).toBeNull()
    expect(exactMatch([], 'anything')).toBeNull()
  })
})

describe('supplier price form product search', () => {
  it('Enter on a full product name selects the matching variant without calling the barcode lookup', async () => {
    const { dialog, box } = await openForm(() => [XL])
    const errors = vi.spyOn(console, 'error')
    await userEvent.type(box, 'Cotton Kurti XL/Maroon{Enter}')
    expect(await within(dialog).findByTestId('price-target')).toHaveTextContent(LABEL)
    expect(globalThis.fetch.mock.calls.some(([u]) => u.includes('/variants/barcode/'))).toBe(false)
    expect(errors).not.toHaveBeenCalled()
  })

  it('Enter picks the exact label among several results, and asks to choose when ambiguous', async () => {
    const { dialog, box } = await openForm(() => [L, XL])
    await userEvent.type(box, 'Cotton Kurti{Enter}')
    expect(await within(dialog).findByText('2 products match "Cotton Kurti". Choose one from the list.')).toBeInTheDocument()
    expect(within(dialog).getByTestId('price-target')).toHaveTextContent('No item chosen.')
    await userEvent.clear(box)
    await userEvent.type(box, 'Cotton Kurti XL/Maroon{Enter}')
    expect(await within(dialog).findByTestId('price-target')).toHaveTextContent(LABEL)
  })

  it('clicking a search result selects it', async () => {
    const { dialog, box } = await openForm(() => [L, XL])
    await userEvent.type(box, 'Kurti')
    await userEvent.click(await within(dialog).findByRole('option', { name: /KUR100-MAR-XL/ }))
    expect(within(dialog).getByTestId('price-target')).toHaveTextContent(LABEL)
  })

  it('no matching product: a message, nothing selected, no crash', async () => {
    const { dialog, box } = await openForm(() => [])
    await userEvent.type(box, 'Silk Saree Blue{Enter}')
    expect(await within(dialog).findByText('No product matches "Silk Saree Blue".')).toBeInTheDocument()
    expect(within(dialog).getByTestId('price-target')).toHaveTextContent('No item chosen.')
  })

  it('Enter with an empty search explains what to do and selects nothing', async () => {
    const { dialog, box } = await openForm(() => [XL])
    await userEvent.type(box, '{Enter}')
    expect(within(dialog).getByText(/Type a product name, SKU or barcode/)).toBeInTheDocument()
    expect(within(dialog).getByTestId('price-target')).toHaveTextContent('No item chosen.')
  })

  it('saves the price for the chosen variant', async () => {
    const { calls, dialog, box } = await openForm(() => [XL])
    await userEvent.type(box, 'Cotton Kurti XL/Maroon{Enter}')
    await within(dialog).findByText(LABEL)
    await userEvent.type(within(dialog).getByLabelText('Unit price (₹, excl. GST)'), '410')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save price' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
    expect(calls.find((c) => c.method === 'POST').body).toMatchObject({ variant_id: XL.id, product_id: null, unit_price: '410' })
  })
})

describe('api client', () => {
  it('rejects a successful response that is not JSON (e.g. the app page) instead of returning null', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response('<!doctype html>', { status: 200, headers: { 'Content-Type': 'text/html' } }))
    await expect(api('/variants/barcode/x')).rejects.toThrow('Unexpected response from the server.')
  })
})
