import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { ean13Bits } from '../components/Barcode.jsx'
import { mockApi, renderApp, USERS } from '../test/utils.jsx'
import { validateStock } from './Inventory.jsx'
import { splitList } from './ProductDetail.jsx'
import { validateProduct } from './ProductForm.jsx'
import { validatePurchase } from './Purchases.jsx'
import { validateSupplier } from './Suppliers.jsx'

const V = { id: 11, product_id: 1, size: 'M', color: 'Black', sku: 'TSH100-BLA-M', barcode: '2000000000015', price_override: null, price: '699.00', avg_cost: '280.0000', stock_qty: '4.000', reorder_level: '5.000', is_active: true, product_name: 'Classic Tee', style_code: 'TSH100', brand: 'Urban', category: 'T-Shirts', unit: 'pcs', mrp: '799.00', gst_rate: null }
const PRODUCT = { id: 1, style_code: 'TSH100', name: 'Classic Tee', brand_id: 1, category_id: 1, brand: { id: 1, name: 'Urban', is_active: true }, category: { id: 1, name: 'T-Shirts', is_active: true }, gender: 'men', unit: 'pcs', description: '', mrp: '799.00', selling_price: '699.00', cost_price: '280.0000', gst_rate: null, is_active: true, created_at: '2026-12-01T00:00:00Z', variants: [V] }
const page = (items) => ({ items, total: items.length, page: 1, page_size: 25 })
const me = (role = 'manager') => ({ 'GET /auth/me': [200, USERS[role]] })

describe('validators and helpers', () => {
  it('validates products', () => {
    expect(validateProduct({ style_code: 'x', name: '', mrp: '100', selling_price: '120', cost_price: '0', gst_rate: '40' }, true))
      .toEqual({ style_code: expect.any(String), name: expect.any(String), selling_price: 'Cannot be more than MRP.', gst_rate: expect.any(String) })
    expect(validateProduct({ style_code: 'TSH1', name: 'T', mrp: '100', selling_price: '100', cost_price: '50', gst_rate: '' }, true)).toEqual({})
  })
  it('validates stock changes', () => {
    expect(validateStock('in', { quantity: '0', unit_cost: '' }, 'pcs')).toMatch(/more than zero/)
    expect(validateStock('in', { quantity: '1.5', unit_cost: '' }, 'pcs')).toMatch(/Whole numbers/)
    expect(validateStock('in', { quantity: '1.5', unit_cost: '10' }, 'm')).toBe('')
    expect(validateStock('adjust', { counted_qty: '0' }, 'pcs')).toBe('')
    expect(validateStock('adjust', { counted_qty: '-2' }, 'pcs')).toMatch(/negative/)
  })
  it('validates purchases and suppliers', () => {
    expect(validatePurchase({ supplier_id: '', purchase_date: '2026-12-01' }, [])).toBe('Choose a supplier.')
    expect(validatePurchase({ supplier_id: 1, purchase_date: '2026-12-01' }, [])).toBe('Add at least one item.')
    expect(validatePurchase({ supplier_id: 1, purchase_date: 'x' }, [{ sku: 'A', unit: 'pcs', quantity: '2', unit_cost: '' }])).toMatch(/unit cost/)
    expect(validateSupplier({ name: 'S', phone: 'abc', email: 'x', gstin: '1' })).toHaveProperty('gstin')
    expect(validateSupplier({ name: 'S', phone: '', email: '', gstin: '' })).toEqual({})
  })
  it('encodes EAN-13 and splits lists', () => {
    const bits = ean13Bits('4006381333931')
    expect(bits).toHaveLength(95)
    expect(bits.startsWith('101') && bits.endsWith('101')).toBe(true)
    expect(ean13Bits('4006381333932')).toBeNull()
    expect(splitList(' S, M ,,L ')).toEqual(['S', 'M', 'L'])
  })
})

describe('products', () => {
  it('lists products with filters and links', async () => {
    const calls = mockApi({ ...me(), 'GET /products': [200, page([{ ...PRODUCT, variant_count: 1, total_stock: '4.000' }])], 'GET /brands': [200, [PRODUCT.brand]], 'GET /categories': [200, [PRODUCT.category]] })
    renderApp('/products', { as: 'manager' })
    expect(await screen.findByRole('link', { name: 'Classic Tee' })).toHaveAttribute('href', '/products/1')
    await userEvent.selectOptions(screen.getByLabelText('Filter by brand'), '1')
    await waitFor(() => expect(calls.some((c) => c.path === '/products' && c.method === 'GET')).toBe(true))
    expect(screen.getByRole('button', { name: /new product/i })).toBeInTheDocument()
  })

  it('creates a product with client validation', async () => {
    const calls = mockApi({ ...me(), 'GET /brands': [200, [PRODUCT.brand]], 'GET /categories': [200, [PRODUCT.category]], 'POST /products': [201, PRODUCT], 'GET /products/1': [200, PRODUCT] })
    renderApp('/products/new', { as: 'manager' })
    await userEvent.click(await screen.findByRole('button', { name: 'Create product' }))
    expect(screen.getByText('Name is required.')).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('Style code'), 'tsh100')
    await userEvent.type(screen.getByLabelText('Product name'), 'Classic Tee')
    await userEvent.selectOptions(screen.getByLabelText('Brand'), '1')
    await userEvent.type(screen.getByLabelText('MRP (₹)'), '799')
    await userEvent.type(screen.getByLabelText('Selling price (₹)'), '899')
    await userEvent.click(screen.getByRole('button', { name: 'Create product' }))
    expect(screen.getByText('Cannot be more than MRP.')).toBeInTheDocument()
    await userEvent.clear(screen.getByLabelText('Selling price (₹)'))
    await userEvent.type(screen.getByLabelText('Selling price (₹)'), '699')
    await userEvent.click(screen.getByRole('button', { name: 'Create product' }))
    expect(await screen.findByText(/Product created/)).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'POST').body).toMatchObject({ style_code: 'tsh100', brand_id: 1, category_id: null, mrp: '799', selling_price: '699', gst_rate: null })
  })

  it('generates variants from sizes and colours', async () => {
    const calls = mockApi({ ...me(), 'GET /products/1': [200, PRODUCT], 'POST /products/1/variants': [201, [V, V]] })
    renderApp('/products/1', { as: 'manager' })
    expect(await screen.findByText('TSH100-BLA-M')).toBeInTheDocument()
    expect(screen.getByText('Low')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /add variants/i }))
    const dialog = screen.getByRole('dialog')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Apparel (XS–XXL)' }))
    await userEvent.type(within(dialog).getByLabelText('Colours (comma separated)'), 'Black, Navy')
    expect(within(dialog).getByText('12')).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Generate variants' }))
    expect(await screen.findByText('2 variant(s) created.')).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'POST').body).toEqual({ sizes: ['XS', 'S', 'M', 'L', 'XL', 'XXL'], colors: ['Black', 'Navy'] })
  })

  it('hides edit actions and costs from cashiers', async () => {
    mockApi({ ...me('cashier'), 'GET /products/1': [200, PRODUCT] })
    renderApp('/products/1', { as: 'cashier' })
    expect(await screen.findByText('TSH100-BLA-M')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /add variants/i })).not.toBeInTheDocument()
    expect(screen.queryByText('₹280.00')).not.toBeInTheDocument()
  })

  it('prints labels with barcodes', async () => {
    mockApi({ ...me(), 'GET /products/1': [200, PRODUCT] })
    renderApp('/labels?product=1', { as: 'manager' })
    expect(await screen.findAllByTestId('label')).toHaveLength(1)
    await userEvent.clear(screen.getByLabelText('Copies of TSH100-BLA-M'))
    await userEvent.type(screen.getByLabelText('Copies of TSH100-BLA-M'), '3')
    expect(screen.getAllByTestId('label')).toHaveLength(3)
    expect(screen.getAllByRole('img', { name: 'Barcode 2000000000015' })).toHaveLength(3)
  })
})

describe('inventory', () => {
  it('blocks removing more than in stock and records stock out', async () => {
    const calls = mockApi({ ...me(), 'GET /inventory': [200, page([V])], 'POST /inventory/stock-out': [200, { ...V, stock_qty: '1.000' }] })
    renderApp('/inventory', { as: 'manager' })
    await userEvent.click(await screen.findByRole('button', { name: 'Stock out TSH100-BLA-M' }))
    const dialog = screen.getByRole('dialog')
    await userEvent.type(within(dialog).getByLabelText('Quantity to remove'), '9')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Stock out' }))
    expect(within(dialog).getByText('Only 4 in stock.')).toBeInTheDocument()
    await userEvent.clear(within(dialog).getByLabelText('Quantity to remove'))
    await userEvent.type(within(dialog).getByLabelText('Quantity to remove'), '3')
    await userEvent.selectOptions(within(dialog).getByLabelText('Reason'), 'lost')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Stock out' }))
    expect(await screen.findByText('TSH100-BLA-M: stock is now 1.')).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'POST').body).toEqual({ variant_id: 11, quantity: '3', reason: 'lost', note: '' })
  })

  it('stock in with cost and adjust to count', async () => {
    const calls = mockApi({ ...me(), 'GET /inventory': [200, page([V])], 'POST /inventory/stock-in': [200, { ...V, stock_qty: '14.000' }], 'POST /inventory/adjust': [200, { ...V, stock_qty: '2.000' }] })
    renderApp('/inventory', { as: 'manager' })
    await userEvent.click(await screen.findByRole('button', { name: 'Stock in TSH100-BLA-M' }))
    let dialog = screen.getByRole('dialog')
    await userEvent.type(within(dialog).getByLabelText('Quantity received'), '10')
    await userEvent.type(within(dialog).getByLabelText('Unit cost (₹, optional)'), '300')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Stock in' }))
    expect(await screen.findByText('TSH100-BLA-M: stock is now 14.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Adjust TSH100-BLA-M' }))
    dialog = screen.getByRole('dialog')
    expect(within(dialog).getByLabelText('Counted quantity')).toHaveValue(4)
    await userEvent.clear(within(dialog).getByLabelText('Counted quantity'))
    await userEvent.type(within(dialog).getByLabelText('Counted quantity'), '2')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Adjust to physical count' }))
    await screen.findByText('TSH100-BLA-M: stock is now 2.')
    const posts = calls.filter((c) => c.method === 'POST')
    expect(posts[0].body).toEqual({ variant_id: 11, quantity: '10', unit_cost: '300', reason: '' })
    expect(posts[1].body).toEqual({ variant_id: 11, counted_qty: '2', reason: 'Physical count' })
  })

  it('shows movements with signed quantities', async () => {
    const m = { id: 1, created_at: '2026-12-14T05:00:00Z', variant_id: 11, type: 'stock_out', quantity: '-3.000', balance_after: '1.000', unit_cost: '280.0000', reason: 'lost', ref_type: null, ref_id: null, user_id: 2, sku: V.sku, product_name: 'Classic Tee', size: 'M', color: 'Black', user_name: 'Manoj' }
    mockApi({ ...me(), 'GET /inventory/movements': [200, page([m])] })
    renderApp('/movements', { as: 'manager' })
    expect(await screen.findByText('-3')).toBeInTheDocument()
    expect(within(screen.getByRole('table')).getByText('Stock out')).toBeInTheDocument()
  })
})

describe('purchasing', () => {
  it('builds a purchase from scanned barcodes and saves it', async () => {
    const supplier = { id: 5, name: 'Sunrise', phone: '', email: '', gstin: '', address: '', is_active: true, created_at: '' }
    const saved = { id: 9, number: 'PUR/2627/000001', supplier_id: 5, supplier_name: 'Sunrise', supplier_invoice_no: 'SG-1', purchase_date: '2026-12-14', total: '3000.00', notes: '', created_at: '', item_count: 1, items: [{ id: 1, variant_id: 11, quantity: '10.000', unit_cost: '300.0000', line_total: '3000.00', sku: V.sku, product_name: 'Classic Tee', size: 'M', color: 'Black' }] }
    const calls = mockApi({ ...me(), 'GET /suppliers': [200, page([supplier])], [`GET /variants/barcode/${V.barcode}`]: [200, V], 'POST /purchases': [201, saved], 'GET /purchases/9': [200, saved] })
    renderApp('/purchases/new', { as: 'manager' })
    await userEvent.click(await screen.findByRole('button', { name: 'Save purchase' }))
    expect(screen.getByRole('alert')).toHaveTextContent('Choose a supplier.')
    await waitFor(() => expect(screen.getByRole('option', { name: 'Sunrise' })).toBeInTheDocument())
    await userEvent.selectOptions(screen.getByLabelText('Supplier'), '5')
    await userEvent.type(screen.getByLabelText('Supplier invoice no.'), 'SG-1')
    await userEvent.type(screen.getByLabelText('Find product variant'), `${V.barcode}{Enter}`)
    await userEvent.type(screen.getByLabelText('Find product variant'), `${V.barcode}{Enter}`)
    expect(await screen.findByLabelText(`Quantity ${V.sku}`)).toHaveValue(2)
    await userEvent.clear(screen.getByLabelText(`Quantity ${V.sku}`))
    await userEvent.type(screen.getByLabelText(`Quantity ${V.sku}`), '10')
    await userEvent.clear(screen.getByLabelText(`Unit cost ${V.sku}`))
    await userEvent.type(screen.getByLabelText(`Unit cost ${V.sku}`), '300')
    expect(screen.getByTestId('purchase-total')).toHaveTextContent('₹3,000.00')
    await userEvent.click(screen.getByRole('button', { name: 'Save purchase' }))
    expect(await screen.findByText(/PUR\/2627\/000001 saved/)).toBeInTheDocument()
    const body = calls.find((c) => c.method === 'POST').body
    expect(body).toMatchObject({ supplier_id: 5, supplier_invoice_no: 'SG-1', items: [{ variant_id: 11, quantity: '10', unit_cost: '300' }] })
  })

  it('adds a supplier and a brand', async () => {
    const calls = mockApi({ ...me(), 'GET /suppliers': [200, page([])], 'POST /suppliers': [201, {}], 'GET /brands': [200, []], 'GET /categories': [200, []], 'POST /brands': [201, {}] })
    renderApp('/suppliers', { as: 'manager' })
    await userEvent.click(await screen.findByRole('button', { name: /add supplier/i }))
    const dialog = screen.getByRole('dialog')
    await userEvent.type(within(dialog).getByLabelText('Supplier name'), 'Sunrise')
    await userEvent.type(within(dialog).getByLabelText('GSTIN'), '29abcde1234f1z5')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add supplier' }))
    expect(await screen.findByText('Supplier added.')).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'POST').body).toMatchObject({ name: 'Sunrise', gstin: '29ABCDE1234F1Z5' })
  })
})
