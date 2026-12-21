import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { mockApi, renderApp, USERS } from '../test/utils.jsx'
import { activeLocations } from '../lib/store.jsx'
import { validateTransfer, validateTransferReceipt } from '../lib/transfers.js'
import { validateMove } from './Inventory.jsx'

// Multi-store Phase 2: stock transfers between stores, moves inside a store, and the In-transit system location.

const loc = (id, store_id, code, name, extra = {}) => ({ id, store_id, code, name, type: 'retail_floor', is_active: true, is_sales_location: false, is_receiving_location: false, is_system: false, ...extra })
const transitLoc = (id, store_id) => loc(id, store_id, 'TRANSIT', 'In transit', { type: 'transit', is_system: true })
const store = (id, code, name, locations) => ({ id, code, name, address: '', phone: '', gstin: '', upi_id: '', state_code: 'KA', invoice_prefix: 'INV', is_active: true, created_at: '2026-12-01T00:00:00Z', locations })
const MAIN = store(1, 'MAIN', 'Trendz MG Road', [loc(1, 1, 'MAIN-STOCK', 'Main stock', { is_sales_location: true, is_receiving_location: true }), loc(3, 1, 'BACK', 'Backroom', { type: 'backroom' }), transitLoc(5, 1)])
const MAIN_ONE = store(1, 'MAIN', 'Trendz MG Road', [loc(1, 1, 'MAIN-STOCK', 'Main stock', { is_sales_location: true, is_receiving_location: true }), transitLoc(5, 1)])
const SOUTH = store(2, 'SOUTH', 'Trendz South', [loc(2, 2, 'SOUTH-STOCK', 'South stock', { is_sales_location: true, is_receiving_location: true }), loc(4, 2, 'S-BACK', 'South back', { type: 'backroom' }), transitLoc(6, 2)])
const DIRECTORY = [
  { id: 1, code: 'MAIN', name: 'Trendz MG Road', locations: [{ id: 1, code: 'MAIN-STOCK', name: 'Main stock', type: 'retail_floor' }] },
  { id: 2, code: 'SOUTH', name: 'Trendz South', locations: [{ id: 2, code: 'SOUTH-STOCK', name: 'South stock', type: 'retail_floor' }, { id: 4, code: 'S-BACK', name: 'South back', type: 'backroom' }] },
]
const V = { id: 11, product_id: 1, size: 'M', color: 'Black', sku: 'TSH100-BLA-M', barcode: '2000000000015', price: '699.00', avg_cost: '280.0000', stock_qty: '9.000', reorder_level: '5.000', is_active: true, product_name: 'Classic Tee', unit: 'pcs', mrp: '799.00', in_transit: '0.000' }
const page = (items) => ({ items, total: items.length, page: 1, page_size: 25 })

const transfer = (extra = {}) => ({
  id: 5, number: 'TRF/2627/000001', status: 'draft', direction: 'outgoing',
  from_store_id: 1, from_store_code: 'MAIN', from_store_name: 'Trendz MG Road', from_location_id: 1, from_location_code: 'MAIN-STOCK', from_location_name: 'Main stock',
  to_store_id: 2, to_store_code: 'SOUTH', to_store_name: 'Trendz South', to_location_id: 2, to_location_code: 'SOUTH-STOCK', to_location_name: 'South stock',
  notes: '', created_by: 2, created_at: '2026-12-21T05:00:00Z', submitted_at: null, approved_at: null, approved_by: null, rejected_at: null, cancelled_at: null,
  dispatched_at: null, dispatched_by: null, closed_at: null, closed_by: null, status_reason: '', version: 1, item_count: 1, total_qty: '4.000', in_transit_qty: '0.000', actions: [],
  items: [{ id: 1, variant_id: 11, sku: 'TSH100-BLA-M', product_name: 'Classic Tee', size: 'M', color: 'Black', unit: 'pcs', quantity: '4.000', dispatched_qty: '0.000', received_qty: '0.000', lost_qty: '0.000', in_transit_qty: '0.000' }],
  receipts: [],
  ...extra,
})
const inTransit = (extra = {}) => {
  const t = transfer({ status: 'dispatched', direction: 'incoming', in_transit_qty: '4.000', dispatched_at: '2026-12-21T06:00:00Z', ...extra })
  t.items = [{ ...t.items[0], dispatched_qty: '4.000', in_transit_qty: '4.000' }]
  return t
}
const base = (role, stores) => ({ 'GET /auth/me': [200, USERS[role]], 'GET /stores': [200, stores], 'GET /transfers/directory': [200, DIRECTORY] })

describe('transfer rules', () => {
  it('validates a transfer before it is sent', () => {
    const one = [{ sku: 'A', unit: 'pcs', quantity: '2' }]
    expect(validateTransfer({ from_location_id: '', to_location_id: '2' }, one, DIRECTORY)).toMatch(/comes from/)
    expect(validateTransfer({ from_location_id: '1', to_location_id: '' }, one, DIRECTORY)).toMatch(/goes to/)
    expect(validateTransfer({ from_location_id: '2', to_location_id: '4' }, one, DIRECTORY)).toMatch(/same store.*Move/)
    expect(validateTransfer({ from_location_id: '1', to_location_id: '2' }, [], DIRECTORY)).toMatch(/at least one/)
    expect(validateTransfer({ from_location_id: '1', to_location_id: '2' }, [{ sku: 'A', unit: 'pcs', quantity: '0' }], DIRECTORY)).toMatch(/more than zero/)
    expect(validateTransfer({ from_location_id: '1', to_location_id: '2' }, [{ sku: 'A', unit: 'pcs', quantity: '1.5' }], DIRECTORY)).toMatch(/whole numbers/)
    expect(validateTransfer({ from_location_id: '1', to_location_id: '2' }, [{ sku: 'A', unit: 'm', quantity: '1.5' }], DIRECTORY)).toBe('')
  })

  it('validates a receipt against what is still in transit', () => {
    const lines = [{ sku: 'A', unit: 'pcs', in_transit: '4.000', quantity: '5' }]
    expect(validateTransferReceipt({ delivery_reference: ' ', received_date: '2026-12-21' }, lines)).toMatch(/delivery reference/)
    expect(validateTransferReceipt({ delivery_reference: 'D1', received_date: '2026-12-21' }, lines)).toMatch(/more than the 4 still in transit/)
    expect(validateTransferReceipt({ delivery_reference: 'D1', received_date: '2026-12-21' }, [{ ...lines[0], quantity: '0' }])).toMatch(/at least one/)
    expect(validateTransferReceipt({ delivery_reference: 'D1', received_date: '2026-12-21' }, [{ ...lines[0], quantity: '3' }])).toBe('')
  })

  it('validates a move inside one store', () => {
    expect(validateMove({ from: '1', to: '', quantity: '1' }, 'pcs', 5)).toMatch(/both locations/)
    expect(validateMove({ from: '1', to: '1', quantity: '1' }, 'pcs', 5)).toMatch(/two different/)
    expect(validateMove({ from: '1', to: '3', quantity: '6' }, 'pcs', 5)).toMatch(/Only 5/)
    expect(validateMove({ from: '1', to: '3', quantity: '0.5' }, 'pcs', 5)).toMatch(/Whole numbers/)
    expect(validateMove({ from: '1', to: '3', quantity: '5' }, 'pcs', 5)).toBe('')
  })

  it('never offers the In-transit location for manual use', () => {
    expect(activeLocations(MAIN).map((l) => l.code)).toEqual(['MAIN-STOCK', 'BACK'])
    expect(activeLocations(MAIN_ONE).map((l) => l.code)).toEqual(['MAIN-STOCK']) // still a single-location store
  })
})

describe('Stock transfers pages', () => {
  it('lists transfers and filters by direction', async () => {
    const calls = mockApi({ ...base('manager', [MAIN, SOUTH]), 'GET /transfers': [200, page([inTransit()])] })
    renderApp('/transfers', { as: 'manager' })
    expect(await screen.findByText('TRF/2627/000001')).toBeInTheDocument()
    const row = screen.getByText('TRF/2627/000001').closest('tr')
    expect(within(row).getByText('In transit')).toBeInTheDocument() // status badge
    expect(within(row).getByText('Incoming')).toBeInTheDocument()
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Direction' }), 'incoming')
    await waitFor(() => expect(calls.some((c) => c.path === '/transfers' && globalThis.fetch.mock.calls.some(([u]) => u.includes('direction=incoming')))).toBe(true))
  })

  it('creates a draft between two stores', async () => {
    const calls = mockApi({
      ...base('manager', [MAIN, SOUTH]),
      'GET /variants/search': [200, [V]],
      'POST /transfers': [201, transfer()],
      'GET /transfers/5': [200, transfer({ actions: ['edit', 'submit', 'cancel'] })],
    })
    renderApp('/transfers/new', { as: 'manager' })
    const from = await screen.findByRole('combobox', { name: 'From location' })
    await waitFor(() => expect(from).toHaveValue('1')) // the active store's only location
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'To store' }), '2')
    expect(screen.getByRole('combobox', { name: 'To location' })).toHaveValue('') // two locations: the user chooses
    await userEvent.click(screen.getByRole('button', { name: 'Save draft' }))
    expect(await screen.findByText(/goes to/)).toBeInTheDocument()
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'To location' }), '4')
    const picker = screen.getByPlaceholderText(/Scan barcode/)
    await userEvent.type(picker, 'TSH100-BLA-M{Enter}')
    await userEvent.clear(await screen.findByRole('spinbutton', { name: 'Quantity TSH100-BLA-M' }))
    await userEvent.type(screen.getByRole('spinbutton', { name: 'Quantity TSH100-BLA-M' }), '4')
    await userEvent.click(screen.getByRole('button', { name: 'Save draft' }))
    expect(await screen.findByText(/saved as a draft/)).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'POST' && c.path === '/transfers').body).toEqual({ from_location_id: 1, to_location_id: 4, notes: '', items: [{ variant_id: 11, quantity: '4' }] })
  })

  it('shows only the actions the server allows and dispatches after confirmation', async () => {
    let t = transfer({ status: 'approved', actions: ['dispatch', 'cancel'] })
    const calls = mockApi({
      ...base('manager', [MAIN, SOUTH]),
      'GET /transfers/5': () => [200, t],
      'POST /transfers/5/dispatch': () => {
        t = inTransit({ direction: 'outgoing' })
        return [200, t]
      },
    })
    renderApp('/transfers/5', { as: 'manager' })
    expect(await screen.findByRole('button', { name: 'Dispatch…' })).toBeInTheDocument()
    for (const name of ['Approve', 'Reject…', 'Receive goods…', 'Close short…', 'Edit']) expect(screen.queryByRole('button', { name })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Dispatch…' }))
    const dialog = screen.getByRole('dialog')
    expect(within(dialog).getByText(/nothing is sent/)).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Dispatch now' }))
    expect(await screen.findByText(/now in transit/)).toBeInTheDocument()
    expect(calls.filter((c) => c.path === '/transfers/5/dispatch')).toHaveLength(1)
    expect(screen.getByTestId('transfer-in-transit')).toHaveTextContent('4')
    expect(screen.getByText(/Waiting for the receiving store/)).toBeInTheDocument()
  })

  it('receives part of a delivery into a chosen location', async () => {
    const t = inTransit({ actions: ['receive', 'close_short'] })
    const calls = mockApi({
      ...base('manager', [MAIN, SOUTH]),
      'GET /transfers/5': [200, t],
      'POST /transfers/5/receive': [201, { replayed: false, receipt: { id: 1, delivery_reference: 'D1', received_date: '2026-12-21', location_code: 'S-BACK', user_id: 2, created_at: '2026-12-21T07:00:00Z', lines: [] }, transfer: t }],
    })
    renderApp('/transfers/5', { as: 'manager' })
    await userEvent.click(await screen.findByRole('button', { name: 'Receive goods…' }))
    const dialog = screen.getByRole('dialog')
    const received = within(dialog).getByRole('spinbutton', { name: 'Received TSH100-BLA-M' })
    expect(received).toHaveValue(4)
    await userEvent.clear(received)
    await userEvent.type(received, '5')
    await userEvent.type(within(dialog).getByLabelText('Delivery reference'), 'D1')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Record delivery' }))
    expect(within(dialog).getByText(/more than the 4 still in transit/)).toBeInTheDocument()
    await userEvent.clear(received)
    await userEvent.type(received, '3')
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'Receive into' }), '4')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Record delivery' }))
    expect(await screen.findByText('Delivery D1 received into S-BACK.')).toBeInTheDocument()
    const body = calls.find((c) => c.path === '/transfers/5/receive').body
    expect(body).toMatchObject({ delivery_reference: 'D1', location_id: 4, lines: [{ variant_id: 11, quantity: '3' }] })
  })

  it('close short needs a reason', async () => {
    const t = inTransit({ status: 'partially_received', actions: ['receive', 'close_short'] })
    const calls = mockApi({ ...base('manager', [MAIN, SOUTH]), 'GET /transfers/5': [200, t], 'POST /transfers/5/close-short': [200, { ...t, status: 'closed_short', actions: [] }] })
    renderApp('/transfers/5', { as: 'manager' })
    await userEvent.click(await screen.findByRole('button', { name: 'Close short…' }))
    const dialog = screen.getByRole('dialog')
    expect(within(dialog).getByText(/written off as lost in transit/)).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Confirm' }))
    expect(within(dialog).getByText('A reason is required.')).toBeInTheDocument()
    await userEvent.type(within(dialog).getByLabelText('Reason'), 'carton damaged')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Confirm' }))
    await waitFor(() => expect(calls.find((c) => c.path === '/transfers/5/close-short')?.body).toEqual({ reason: 'carton damaged' }))
  })

  it('cashiers cannot open transfers', async () => {
    mockApi({ ...base('cashier', [MAIN]), 'GET /pos/session': [200, null] })
    renderApp('/transfers', { as: 'cashier' })
    await waitFor(() => expect(screen.queryByText('Stock transfers')).not.toBeInTheDocument())
    expect(globalThis.fetch.mock.calls.some(([u]) => u.includes('/transfers'))).toBe(false)
  })
})

describe('Stock page and Stores page', () => {
  it('shows stock in transit apart from stock on hand, and moves between locations', async () => {
    const calls = mockApi({
      ...base('manager', [MAIN]),
      'GET /inventory': [200, page([{ ...V, in_transit: '3.000' }])],
      'GET /inventory/balances': [200, page([{ variant_id: 11, location_id: 1, quantity: '9.000' }, { variant_id: 11, location_id: 3, quantity: '0.000' }])],
      'POST /inventory/move': [200, { variant_id: 11, sku: V.sku, quantity: '2', from_location_id: 1, from_location_code: 'MAIN-STOCK', from_qty: '7.000', to_location_id: 3, to_location_code: 'BACK', to_qty: '2.000', store_total: '9.000' }],
    })
    renderApp('/inventory', { as: 'manager' })
    expect(await screen.findByTestId('in-transit-TSH100-BLA-M')).toHaveTextContent('+3 in transit')
    await userEvent.click(screen.getByRole('button', { name: 'Move TSH100-BLA-M' }))
    const dialog = screen.getByRole('dialog')
    const from = within(dialog).getByRole('combobox', { name: 'From location' })
    expect(within(from).queryByText(/In transit/)).not.toBeInTheDocument()
    await waitFor(() => expect(within(from).getByText(/Main stock \(MAIN-STOCK\) — 9 in stock/)).toBeInTheDocument())
    await userEvent.selectOptions(from, '1')
    await userEvent.selectOptions(within(dialog).getByRole('combobox', { name: 'To location' }), '3')
    await userEvent.type(within(dialog).getByLabelText('Quantity to move'), '10')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Move stock' }))
    expect(within(dialog).getByText('Only 9 at the source location.')).toBeInTheDocument()
    await userEvent.clear(within(dialog).getByLabelText('Quantity to move'))
    await userEvent.type(within(dialog).getByLabelText('Quantity to move'), '2')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Move stock' }))
    expect(await screen.findByText(/moved 2 from Main stock to Backroom/)).toBeInTheDocument()
    expect(calls.find((c) => c.path === '/inventory/move').body).toEqual({ variant_id: 11, from_location_id: 1, to_location_id: 3, quantity: '2', reason: '' })
  })

  it('a store with one location (plus In-transit) offers no Move and no location picker', async () => {
    mockApi({ ...base('manager', [MAIN_ONE]), 'GET /inventory': [200, page([V])] })
    renderApp('/inventory', { as: 'manager' })
    expect(await screen.findByText('Classic Tee')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Move TSH100-BLA-M' })).not.toBeInTheDocument()
    expect(screen.queryByRole('combobox', { name: 'Stock location' })).not.toBeInTheDocument()
    expect(screen.queryByTestId('in-transit-TSH100-BLA-M')).not.toBeInTheDocument()
  })

  it('shows the In-transit location as a system location that cannot be edited', async () => {
    mockApi(base('admin', [MAIN, SOUTH]))
    renderApp('/stores', { as: 'admin' })
    expect(await screen.findByText('BACK')).toBeInTheDocument()
    expect(screen.getAllByText('System')).toHaveLength(2)
    expect(screen.getByRole('button', { name: 'Edit location BACK' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Edit location TRANSIT' })).not.toBeInTheDocument()
  })
})
