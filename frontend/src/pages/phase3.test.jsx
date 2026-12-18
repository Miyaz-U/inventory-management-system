import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { addToCart, cartRequest, paymentSummary, swapVariant, upiLink } from '../lib/pos.js'
import { mockApi, renderApp, USERS } from '../test/utils.jsx'
import { validateCustomer } from './Customers.jsx'
import { estimateRefund, validateReturn } from './Sales.jsx'

vi.mock('qrcode', () => ({ default: { toDataURL: vi.fn(() => Promise.resolve('data:image/png;base64,QR')) } }))

afterEach(() => {
  vi.restoreAllMocks()
  sessionStorage.clear()
})

const V1 = { id: 11, product_id: 1, product_name: 'Classic Tee', size: 'M', color: 'Black', sku: 'TEE-BLA-M', barcode: '2000000000011', price: '699.00', stock_qty: '10.000' }
const V2 = { ...V1, id: 12, size: 'L', sku: 'TEE-BLA-L' }
const STORE = { store_name: 'Trendz', address: 'MG Road', phone: '', gstin: '29ABCDE1234F1Z5', upi_id: 'trendz@okbank', cashier_max_discount_pct: '10.00', return_window_days: 30 }

function quoteFor(body) {
  const qty = body.lines.reduce((s, l) => s + Number(l.quantity), 0)
  const total = (699 * qty).toFixed(2)
  return [200, {
    lines: body.lines.map((l) => ({ variant_id: l.variant_id, quantity: l.quantity, net_amount: (699 * l.quantity).toFixed(2), discount: '0.00', gst_rate: '5.00' })),
    item_count: String(qty), subtotal: total, discount_total: '0.00', discount_pct: '0.00', taxable_total: (699 * qty / 1.05).toFixed(2),
    cgst: '16.64', sgst: '16.64', net_total: total, round_off: '0.00', total, errors: [],
  }]
}

describe('POS helpers', () => {
  it('merges repeated scans and size swaps', () => {
    let cart = addToCart([], V1)
    cart = addToCart(cart, V1)
    expect(cart).toHaveLength(1)
    expect(cart[0].quantity).toBe(2)
    cart = addToCart(cart, V2)
    expect(swapVariant(cart, 1, V1)).toEqual([expect.objectContaining({ variant_id: 11, quantity: 3 })])
    expect(swapVariant(cart, 0, { ...V1, id: 13, size: 'S' })[0]).toMatchObject({ variant_id: 13, size: 'S', quantity: 2 })
  })
  it('sends only ids, quantities and discount requests', () => {
    const cart = addToCart([], V1)
    cart[0].discount = { type: 'percent', value: '5' }
    expect(cartRequest(cart, { type: 'amount', value: '' })).toEqual({ lines: [{ variant_id: 11, quantity: '1', discount: { type: 'percent', value: '5' } }] })
    expect(cartRequest(addToCart([], V1), { type: 'amount', value: '50' })).toEqual({ lines: [{ variant_id: 11, quantity: '1' }], bill_discount: { type: 'amount', value: '50' } })
  })
  it('validates split payments like the server', () => {
    expect(paymentSummary([{ method: 'cash', amount: '2000' }], 1398)).toMatchObject({ ok: true, change: 602 })
    expect(paymentSummary([{ method: 'card', amount: '1500' }], 1398).errors[0]).toMatch(/cannot be more/)
    expect(paymentSummary([{ method: 'upi', amount: '1398', confirmed: false }], 1398).ok).toBe(false)
    expect(paymentSummary([{ method: 'upi', amount: '398', confirmed: true }, { method: 'cash', amount: '500' }], 1398)).toMatchObject({ ok: false, remaining: 500 })
    expect(paymentSummary([{ method: 'upi', amount: '898', confirmed: true }, { method: 'cash', amount: '500' }], 1398).ok).toBe(true)
  })
  it('builds a UPI deep link', () => {
    expect(upiLink({ upiId: 'a@ok', payee: 'Trendz', amount: 10, note: 'Bill' })).toBe('upi://pay?pa=a%40ok&pn=Trendz&am=10.00&cu=INR&tn=Bill')
  })
  it('validates customers and returns', () => {
    expect(validateCustomer({ phone: '12345', name: '', email: 'x' })).toEqual({ phone: expect.any(String), name: expect.any(String), email: expect.any(String) })
    expect(validateCustomer({ phone: '9876543210', name: 'Asha', email: '' })).toEqual({})
    const sale = { items: [{ id: 1, quantity: '2.000', returned_qty: '1.000', net_amount: '1000.00' }] }
    expect(validateReturn(sale, {}, '')).toEqual({ items: expect.any(String), reason: expect.any(String) })
    expect(validateReturn(sale, { 1: '2' }, 'x')).toEqual({ 1: '0–1' })
    expect(estimateRefund(sale.items[0], 1)).toBe(500)
  })
})

describe('POS billing page', () => {
  it('scans, quotes on the server and completes a split sale with an idempotency key', async () => {
    const user = userEvent.setup()
    let attempts = 0
    const calls = mockApi({
      'GET /auth/me': [200, USERS.cashier],
      'GET /pos/store': [200, STORE],
      [`GET /variants/barcode/${V1.barcode}`]: [200, V1],
      'POST /pos/quote': quoteFor,
      'POST /pos/checkout': (body) => (++attempts === 1 ? [503, { detail: 'Busy' }]
        : [201, { id: 7, invoice_no: 'INV/2627/000007', total: body.lines[0].quantity === '2' ? '1398.00' : '699.00', change_due: '102.00' }]),
    })
    renderApp('/pos', { as: 'cashier' })
    const scan = await screen.findByLabelText('Find product variant')
    await user.type(scan, `${V1.barcode}{Enter}`)
    await user.click(await screen.findByLabelText(`Increase ${V1.sku}`))
    expect(await screen.findByTestId('total-Total')).toHaveTextContent('₹1,398')
    await user.click(screen.getByRole('button', { name: /^Pay/ }))
    const dialog = await screen.findByRole('dialog', { name: 'Payment' })
    // split: UPI 898 (shown as QR, must be confirmed) + cash 500 → change 0
    await user.clear(within(dialog).getByLabelText('Amount'))
    await user.type(within(dialog).getByLabelText('Amount'), '600')
    await user.click(within(dialog).getByRole('button', { name: /split payment/i }))
    const rows = within(dialog).getAllByTestId('payment-row')
    expect(within(rows[1]).getByLabelText('Amount')).toHaveValue('798')
    expect(await within(dialog).findByRole('img', { name: /UPI QR/ })).toBeInTheDocument()
    expect(within(dialog).getByText(/Showing this QR is not payment/)).toBeInTheDocument()
    const complete = within(dialog).getByRole('button', { name: 'Complete sale' })
    expect(complete).toBeDisabled()
    await user.click(within(dialog).getByLabelText(/Payment received/))
    expect(complete).toBeEnabled()
    await user.click(complete)
    expect(await within(dialog).findByText('Busy')).toBeInTheDocument()
    await user.click(complete) // retry
    expect(await screen.findByTestId('last-invoice')).toHaveTextContent('INV/2627/000007')
    const posts = calls.filter((c) => c.path === '/pos/checkout')
    expect(posts).toHaveLength(2)
    expect(posts[0].body.idempotency_key).toBe(posts[1].body.idempotency_key)
    expect(posts[1].body).not.toHaveProperty('total')
    expect(posts[1].body.payments).toEqual([
      { method: 'cash', amount: '600.00', reference: '', confirmed: false },
      { method: 'upi', amount: '798.00', reference: '', confirmed: true },
    ])
    expect(screen.getByRole('link', { name: /print invoice/i })).toHaveAttribute('href', '/sales/7/invoice')
  })

  it('shows server-side cart errors and blocks payment', async () => {
    mockApi({
      'GET /auth/me': [200, USERS.cashier], 'GET /pos/store': [200, STORE], [`GET /variants/barcode/${V1.barcode}`]: [200, V1],
      'POST /pos/quote': (b) => { const [s, q] = quoteFor(b); return [s, { ...q, errors: ['Discount 15% exceeds the cashier limit of 10.00%'] }] },
    })
    renderApp('/pos', { as: 'cashier' })
    await userEvent.type(await screen.findByLabelText('Find product variant'), `${V1.barcode}{Enter}`)
    expect(await screen.findByText(/exceeds the cashier limit/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^Pay/ })).toBeDisabled()
  })
})

const SALE = {
  id: 5, invoice_no: 'INV/2627/000005', created_at: '2026-12-10T05:00:00Z', customer_id: null, customer_name: null, customer_phone: null,
  cashier_name: 'Kavya Cashier', item_count: '2.000', total: '1398.00', status: 'completed', payment_methods: ['cash'],
  subtotal: '1398.00', discount_total: '0.00', taxable_total: '1331.43', cgst: '33.28', sgst: '33.29', round_off: '0.00', change_due: '0.00',
  items: [{ id: 51, variant_id: 11, sku: 'TEE-BLA-M', name: 'Classic Tee', size: 'M', color: 'Black', quantity: '2.000', unit_price: '699.00', discount: '0.00', net_amount: '1398.00', gst_rate: '5.00', taxable_value: '1331.43', tax_amount: '66.57', returned_qty: '0.000' }],
  payments: [{ id: 1, method: 'cash', amount: '1398.00', reference: '', direction: 'in' }], returns: [],
}

describe('sales, returns and invoices', () => {
  it('hides returns from cashiers', async () => {
    mockApi({ 'GET /auth/me': [200, USERS.cashier], 'GET /sales/5': [200, SALE] })
    renderApp('/sales/5', { as: 'cashier' })
    expect(await screen.findByRole('heading', { name: SALE.invoice_no })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /return/i })).not.toBeInTheDocument()
  })

  it('lets a manager return an item for a refund', async () => {
    const user = userEvent.setup()
    const calls = mockApi({
      'GET /auth/me': [200, USERS.manager], 'GET /sales/5': [200, SALE], 'GET /pos/store': [200, STORE],
      'POST /sales/5/returns': [201, { id: 1, number: 'RET/2627/000001', refund_total: '699.00' }],
    })
    renderApp('/sales/5', { as: 'manager' })
    await user.click(await screen.findByRole('button', { name: 'Return' }))
    const dialog = screen.getByRole('dialog')
    await user.click(within(dialog).getByRole('button', { name: /confirm return/i }))
    expect(within(dialog).getByText('Choose at least one item to return.')).toBeInTheDocument()
    await user.type(within(dialog).getByLabelText('Return quantity TEE-BLA-M'), '1')
    await user.type(within(dialog).getByLabelText('Reason'), 'Too small')
    expect(within(dialog).getByTestId('return-credit')).toHaveTextContent('₹699.00')
    await user.selectOptions(within(dialog).getByLabelText('Refund by'), 'upi')
    await user.click(within(dialog).getByRole('button', { name: /confirm return/i }))
    expect(await screen.findByText('Return recorded and stock restored.')).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'POST').body).toEqual({ items: [{ sale_item_id: 51, quantity: '1' }], reason: 'Too small', refund_method: 'upi', refund_reference: '' })
  })

  it('renders a printable GST invoice', async () => {
    mockApi({ 'GET /auth/me': [200, USERS.cashier], 'GET /sales/5': [200, SALE], 'GET /pos/store': [200, STORE] })
    renderApp('/sales/5/invoice', { as: 'cashier' })
    const inv = await screen.findByRole('article', { name: 'Tax invoice' })
    expect(within(inv).getByText('GSTIN 29ABCDE1234F1Z5')).toBeInTheDocument()
    expect(within(inv).getByText(SALE.invoice_no)).toBeInTheDocument()
    expect(within(inv).getByText('Paid by Cash')).toBeInTheDocument()
  })

  it('lists sales with search', async () => {
    const calls = mockApi({ 'GET /auth/me': [200, USERS.cashier], 'GET /sales': [200, { items: [SALE], total: 1, page: 1, page_size: 25 }] })
    renderApp('/sales', { as: 'cashier' })
    expect(await screen.findByRole('link', { name: SALE.invoice_no })).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Search sales'), { target: { value: '98765' } })
    await waitFor(() => expect(calls.some((c) => c.path === '/sales' && c.method === 'GET')).toBe(true))
  })
})

describe('customers and reports', () => {
  // Reports is lazy-loaded with Recharts. Loading that code on first use can take over a second on a
  // slower machine (e.g. Windows with antivirus scanning). Together with React 19's ~300 ms Suspense
  // reveal delay that exceeds findBy's default wait, so load it up front.
  beforeAll(() => import('./Reports.jsx'), 30_000)

  it('creates a customer', async () => {
    const user = userEvent.setup()
    const calls = mockApi({
      'GET /auth/me': [200, USERS.cashier],
      'GET /customers': [200, { items: [], total: 0, page: 1, page_size: 25 }],
      'POST /customers': [201, { id: 1, phone: '9876543210', name: 'Asha', email: '' }],
    })
    renderApp('/customers', { as: 'cashier' })
    await user.click(await screen.findByRole('button', { name: /new customer/i }))
    await user.type(screen.getByLabelText('Mobile number'), '9876543210')
    await user.type(screen.getByLabelText('Name'), 'Asha')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(calls.find((c) => c.method === 'POST')?.body).toEqual({ phone: '9876543210', name: 'Asha', email: '' }))
  })

  it('shows daily sales and downloads CSV', async () => {
    const user = userEvent.setup()
    const day = { date: '2026-12-14', bills: 2, items: '3.000', sales: '2097.00', refunds: '0.00', net_sales: '2097.00' }
    mockApi({
      'GET /auth/me': [200, USERS.manager],
      'GET /reports/daily-sales': [200, { start: '2026-12-08', end: '2026-12-14', days: [day], totals: { bills: 2, items: '3.000', sales: '2097.00', refunds: '0.00', net_sales: '2097.00' }, payment_mix: [{ method: 'cash', amount: '2097.00' }], top_products: [{ product_id: 1, name: 'Classic Tee', quantity: '2.000', revenue: '1398.00' }] }],
    })
    URL.createObjectURL = vi.fn(() => 'blob:x')
    URL.revokeObjectURL = vi.fn()
    renderApp('/reports', { as: 'manager' })
    expect(await screen.findByTestId('stat-Net sales')).toHaveTextContent('₹2,097')
    expect(screen.getByText('Top products — net units · net revenue')).toBeInTheDocument()
    expect(screen.getByText('Classic Tee').closest('li')).toHaveTextContent('Classic Tee2 · ₹1,398')
    globalThis.fetch.mockImplementationOnce(() => Promise.resolve(new Response('date,bills\n', { status: 200, headers: { 'Content-Disposition': 'attachment; filename="daily.csv"' } })))
    await user.click(screen.getByRole('button', { name: /csv/i }))
    await waitFor(() => expect(URL.createObjectURL).toHaveBeenCalled())
    expect(globalThis.fetch.mock.calls.at(-1)[0]).toContain('/reports/daily-sales?format=csv')
  })

  it('blocks reports for cashiers', async () => {
    mockApi({ 'GET /auth/me': [200, USERS.cashier], 'GET /pos/store': [200, STORE] })
    renderApp('/reports', { as: 'cashier' })
    expect(await screen.findByRole('heading', { name: 'POS billing' })).toBeInTheDocument()
  })
})

