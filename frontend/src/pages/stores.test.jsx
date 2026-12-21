import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { mockApi, renderApp, USERS } from '../test/utils.jsx'
import { storeError } from './Users.jsx'
import { validateStore } from './Stores.jsx'

const loc = (id, store_id, code, name, extra = {}) => ({ id, store_id, code, name, type: 'retail_floor', is_active: true, is_sales_location: false, is_receiving_location: false, ...extra })
const store = (id, code, name, locations, extra = {}) => ({
  id, code, name, address: '', phone: '', gstin: '', upi_id: '', state_code: 'KA', invoice_prefix: 'INV', is_active: true, created_at: '2026-12-01T00:00:00Z', locations, ...extra,
})
const MAIN = store(1, 'MAIN', 'Trendz MG Road', [
  loc(1, 1, 'MAIN-STOCK', 'Main stock', { is_sales_location: true, is_receiving_location: true }),
  loc(3, 1, 'BACK', 'Backroom', { type: 'backroom' }),
])
const SOUTH = store(2, 'SOUTH', 'Trendz South', [loc(2, 2, 'SOUTH-STOCK', 'South stock', { is_sales_location: true, is_receiving_location: true })])
const ONE = store(1, 'MAIN', 'Trendz MG Road', [loc(1, 1, 'MAIN-STOCK', 'Main stock', { is_sales_location: true, is_receiving_location: true })])
const V = { id: 11, product_id: 1, size: 'M', color: 'Black', sku: 'TSH100-BLA-M', barcode: '2000000000015', price: '699.00', avg_cost: '280.0000', stock_qty: '9.000', reorder_level: '5.000', is_active: true, product_name: 'Classic Tee', unit: 'pcs', mrp: '799.00' }
const page = (items) => ({ items, total: items.length, page: 1, page_size: 25 })
const urls = () => globalThis.fetch.mock.calls.map(([u]) => u)
const storeHeader = (calls, path) => calls.filter((c) => c.path === path).map((c) => c.headers['X-Store-Id'])

describe('store rules', () => {
  it('mirrors the backend assignment rules', () => {
    const stores = [MAIN, SOUTH]
    expect(storeError('admin', [], stores)).toBe('')
    expect(storeError('manager', [], stores)).toMatch(/at least one/)
    expect(storeError('manager', [1, 2], stores)).toBe('')
    expect(storeError('cashier', [1, 2], stores)).toMatch(/exactly one/)
    expect(storeError('cashier', [], [])).toBe('') // stores not loaded: the server decides
  })
  it('validates store fields', () => {
    expect(validateStore({ code: 'X', name: '', gstin: 'bad', upi_id: 'nope', invoice_prefix: 'inv' }, true)).toEqual({
      code: expect.any(String), name: expect.any(String), gstin: expect.any(String), upi_id: expect.any(String), invoice_prefix: expect.any(String),
    })
    expect(validateStore({ code: 'NORTH', name: 'North', gstin: '', upi_id: '', invoice_prefix: 'NTH' }, true)).toEqual({})
  })
})

describe('active store', () => {
  it('a single-store user sees no switcher and every request carries the store', async () => {
    const calls = mockApi({ 'GET /auth/me': [200, USERS.manager], 'GET /stores': [200, [ONE]], 'GET /inventory': [200, page([V])] })
    renderApp('/inventory', { as: 'manager' })
    expect(await screen.findByText('Classic Tee')).toBeInTheDocument()
    expect(screen.queryByRole('combobox', { name: 'Active store' })).not.toBeInTheDocument()
    expect(storeHeader(calls, '/inventory')).toEqual(['1'])
  })

  it('an admin switches store: pages reload with the new store and the choice is remembered', async () => {
    const calls = mockApi({ 'GET /auth/me': [200, USERS.admin], 'GET /stores': [200, [MAIN, SOUTH]], 'GET /inventory': [200, page([V])] })
    renderApp('/inventory', { as: 'admin' })
    expect(await screen.findByText('Classic Tee')).toBeInTheDocument()
    const [picker] = screen.getAllByRole('combobox', { name: 'Active store' })
    expect(picker).toHaveValue('1')
    await userEvent.selectOptions(picker, '2')
    await waitFor(() => expect(storeHeader(calls, '/inventory')).toEqual(['1', '2']))
    expect(localStorage.getItem('trendz.store')).toBe('2')
  })

  it('pages wait for the store before loading, so no request goes out without it', async () => {
    localStorage.setItem('trendz.store', '2')
    const calls = mockApi({ 'GET /auth/me': [200, USERS.admin], 'GET /stores': [200, [MAIN, SOUTH]], 'GET /inventory': [200, page([V])] })
    renderApp('/inventory', { as: 'admin' })
    expect(await screen.findByText('Classic Tee')).toBeInTheDocument()
    expect(storeHeader(calls, '/inventory')).toEqual(['2'])
    expect(storeHeader(calls, '/stores')).toEqual([undefined])
  })
})

describe('Stores & locations page', () => {
  it('admin creates a store and adds a location', async () => {
    const calls = mockApi({
      'GET /auth/me': [200, USERS.admin],
      'GET /stores': [200, [MAIN, SOUTH]],
      'POST /stores': [201, store(4, 'NORTH', 'North', [])],
      'POST /stores/2/locations': [201, loc(9, 2, 'SOUTH-BACK', 'South backroom')],
    })
    renderApp('/stores', { as: 'admin' })
    expect(await screen.findByText('BACK')).toBeInTheDocument()
    expect(within(screen.getByRole('main')).getAllByText('Sales').length).toBe(2) // one sales location per store

    await userEvent.click(screen.getByRole('button', { name: /Add store/ }))
    let dialog = screen.getByRole('dialog')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Create store' }))
    expect(within(dialog).getByText('Store name is required.')).toBeInTheDocument()
    await userEvent.type(within(dialog).getByLabelText('Store code'), 'north')
    await userEvent.type(within(dialog).getByLabelText('Store name'), 'North')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Create store' }))
    expect(await screen.findByText('Store created with its first stock location.')).toBeInTheDocument()
    expect(calls.find((c) => c.path === '/stores' && c.method === 'POST').body).toMatchObject({ code: 'NORTH', name: 'North', invoice_prefix: 'INV', location_name: 'Main stock' })

    const south = screen.getByRole('heading', { name: /Trendz South/ }).closest('section')
    await userEvent.click(within(south).getByRole('button', { name: /Location/ }))
    dialog = screen.getByRole('dialog')
    await userEvent.type(within(dialog).getByLabelText('Location code'), 'south-back')
    await userEvent.type(within(dialog).getByLabelText('Location name'), 'South backroom')
    await userEvent.selectOptions(within(dialog).getByLabelText('Type'), 'backroom')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add location' }))
    expect(await screen.findByText('Stock location added.')).toBeInTheDocument()
    expect(calls.find((c) => c.path === '/stores/2/locations').body).toEqual({ code: 'SOUTH-BACK', name: 'South backroom', type: 'backroom', is_sales_location: false, is_receiving_location: false })
  })

  it('a location that sells for the store cannot give up that role directly', async () => {
    mockApi({ 'GET /auth/me': [200, USERS.admin], 'GET /stores': [200, [MAIN]] })
    renderApp('/stores', { as: 'admin' })
    await userEvent.click(await screen.findByRole('button', { name: 'Edit location MAIN-STOCK' }))
    const dialog = screen.getByRole('dialog')
    expect(within(dialog).getByLabelText('POS sells from this location')).toBeDisabled()
    expect(within(dialog).getByText(/tick it on another location/)).toBeInTheDocument()
  })

  it('a manager manages locations but cannot add or edit stores', async () => {
    mockApi({ 'GET /auth/me': [200, USERS.manager], 'GET /stores': [200, [MAIN]] })
    renderApp('/stores', { as: 'manager' })
    expect(await screen.findByText('BACK')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Add store/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Edit store MAIN' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Edit location BACK' })).toBeInTheDocument()
  })

  it('cashiers cannot open the page', async () => {
    mockApi({ 'GET /auth/me': [200, USERS.cashier], 'GET /stores': [200, [ONE]] })
    renderApp('/stores', { as: 'cashier' })
    expect(await screen.findByRole('heading', { name: 'POS billing' })).toBeInTheDocument()
  })
})

describe('location-aware stock', () => {
  it('filters by location and asks which location a manual change applies to', async () => {
    const calls = mockApi({
      'GET /auth/me': [200, USERS.manager],
      'GET /stores': [200, [MAIN]],
      'GET /inventory': [200, page([V])],
      'GET /inventory/balances': [200, page([{ variant_id: 11, sku: V.sku, location_id: 1, quantity: '7.000' }, { variant_id: 11, sku: V.sku, location_id: 3, quantity: '2.000' }])],
      'POST /inventory/stock-out': [200, { ...V, stock_qty: '1.000' }],
    })
    renderApp('/inventory', { as: 'manager' })
    expect(await screen.findByText('Classic Tee')).toBeInTheDocument()
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Stock location' }), '3')
    await waitFor(() => expect(urls().some((u) => u.includes('/inventory?') && u.includes('location_id=3'))).toBe(true))
    expect(await screen.findByText('Trendz MG Road: stock at Backroom')).toBeInTheDocument()

    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Stock location' }), '')
    await userEvent.click(await screen.findByRole('button', { name: `Stock out ${V.sku}` }))
    const dialog = screen.getByRole('dialog')
    await userEvent.type(within(dialog).getByLabelText('Quantity to remove'), '3')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Stock out' }))
    expect(within(dialog).getByText('Choose the stock location.')).toBeInTheDocument()
    const where = within(dialog).getByLabelText('Stock location')
    await waitFor(() => expect(within(where).getByRole('option', { name: /Backroom \(BACK\) — 2 in stock/ })).toBeInTheDocument())
    await userEvent.selectOptions(where, '3')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Stock out' }))
    expect(within(dialog).getByText('Only 2 in stock at Backroom.')).toBeInTheDocument()
    expect(calls.some((c) => c.path === '/inventory/stock-out')).toBe(false)
    await userEvent.clear(within(dialog).getByLabelText('Quantity to remove'))
    await userEvent.type(within(dialog).getByLabelText('Quantity to remove'), '1')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Stock out' }))
    expect(await screen.findByText(`${V.sku}: stock at Backroom is now 1.`)).toBeInTheDocument()
    expect(calls.find((c) => c.path === '/inventory/stock-out').body).toMatchObject({ variant_id: 11, quantity: '1', location_id: 3 })
  })

  it('a purchase can be received into another location of the store', async () => {
    const calls = mockApi({
      'GET /auth/me': [200, USERS.manager],
      'GET /stores': [200, [MAIN]],
      'GET /suppliers': [200, page([{ id: 5, name: 'ABC Fashion Traders' }])],
    })
    renderApp('/purchases/new', { as: 'manager' })
    const into = await screen.findByLabelText('Receive into')
    expect(within(into).getByRole('option', { name: 'Main stock (default)' })).toBeInTheDocument()
    await userEvent.selectOptions(into, '3')
    expect(into).toHaveValue('3')
    expect(calls.some((c) => c.path === '/purchases')).toBe(false)
  })

  it('POS shows the store and the location it sells from', async () => {
    mockApi({
      'GET /auth/me': [200, USERS.cashier],
      'GET /stores': [200, [ONE]],
      'GET /pos/store': [200, { store_name: 'Trendz MG Road', store_code: 'MAIN', sales_location_name: 'Main stock', cashier_max_discount_pct: '10', upi_id: '' }],
    })
    renderApp('/pos', { as: 'cashier' })
    expect(await screen.findByText(/Trendz MG Road \(MAIN\) · selling from Main stock/)).toBeInTheDocument()
  })
})

describe('user store assignment', () => {
  it('a cashier gets exactly one store; a manager needs at least one', async () => {
    const calls = mockApi({ 'GET /auth/me': [200, USERS.admin], 'GET /stores': [200, [MAIN, SOUTH]], 'GET /users': [200, [USERS.admin]], 'POST /users': [201, {}] })
    renderApp('/users', { as: 'admin' })
    await userEvent.click(await screen.findByRole('button', { name: /Add user/ }))
    const dialog = screen.getByRole('dialog')
    await userEvent.type(within(dialog).getByLabelText('Username'), 'kiran')
    await userEvent.type(within(dialog).getByLabelText('Full name'), 'Kiran K')
    await userEvent.type(within(dialog).getByLabelText('Password'), 'password1')
    expect(within(dialog).getByText('Store (exactly one)')).toBeInTheDocument()
    expect(within(dialog).getAllByRole('radio')).toHaveLength(2)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Create user' }))
    expect(within(dialog).getByText('Choose at least one store.')).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('radio', { name: /Trendz South/ }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Create user' }))
    await waitFor(() => expect(calls.find((c) => c.path === '/users' && c.method === 'POST')?.body).toMatchObject({ role: 'cashier', store_ids: [2] }))
  })

  it('managers can be given several stores; admins need none', async () => {
    const calls = mockApi({ 'GET /auth/me': [200, USERS.admin], 'GET /stores': [200, [MAIN, SOUTH]], 'GET /users': [200, [USERS.admin]], 'POST /users': [201, {}] })
    renderApp('/users', { as: 'admin' })
    expect(await screen.findByText('All stores')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /Add user/ }))
    const dialog = screen.getByRole('dialog')
    await userEvent.type(within(dialog).getByLabelText('Username'), 'mona')
    await userEvent.type(within(dialog).getByLabelText('Full name'), 'Mona M')
    await userEvent.type(within(dialog).getByLabelText('Password'), 'password1')
    await userEvent.selectOptions(within(dialog).getByLabelText('Role'), 'manager')
    await userEvent.click(within(dialog).getByRole('checkbox', { name: /Trendz MG Road/ }))
    await userEvent.click(within(dialog).getByRole('checkbox', { name: /Trendz South/ }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Create user' }))
    await waitFor(() => expect(calls.find((c) => c.path === '/users' && c.method === 'POST')?.body).toMatchObject({ role: 'manager', store_ids: [1, 2] }))
  })
})
