import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { mockApi, renderApp, USERS } from '../test/utils.jsx'
import { validatePO } from './PurchaseOrders.jsx'
import { SupplierComparison } from './Replenishment.jsx'

afterEach(() => {
  vi.restoreAllMocks()
  sessionStorage.clear()
})

// The reported case, JKT100-BLA-XL, as the fixed API returns it: one common quantity for all three suppliers.
const quoted = (id, name, price, lead, charge, total, need) => ({
  supplier_id: id, supplier_name: name, eligible: true, exclusion_reasons: [], purchase_history: null,
  price_list: { source: 'price_list_variant', unit_price: price, date: '2026-12-21', valid_until: '2027-12-31', min_order_qty: '1', pack_size: '1' },
  used: { source: 'price_list_variant', unit_price: price, date: '2026-12-21', valid_until: '2027-12-31', min_order_qty: '1', pack_size: '1' },
  lead_time_days: lead, lead_time_source: 'supplier', lead_time_note: 'recorded', arrival_date: '2026-12-28', feasibility: 'can meet date',
  on_time: { completed_orders: 0, on_time: 0, rate: null, used: false, note: 'insufficient evidence (n=0)' },
  lead_time_need: need, required_qty: '1', quantity: '1', moq: null, order_charge: charge, goods_cost: price, total_cost: total,
})
const BOMBER = {
  suppliers: [
    quoted(1, 'Sunrise Garments Pvt Ltd', '1420', 7, '0', '1420', '1'),
    quoted(2, 'Royal Textiles', '1450', 3, '100', '1550', '0'),
    quoted(3, 'Fashion Wholesale Hub', '1480', 10, '150', '1630', '1'),
  ],
  lowest_price: 1, lowest_feasible: 1, lowest_current_quotation: 1, lowest_feasible_quotation: 1, recommended: 1,
  common_required_qty: '1', common_qty_lead_time_days: 7,
  ranking_basis: "total cost (unit price × quantity + order charge; MOQ-adjusted where the supplier's minimum is higher)",
  recommendation_basis: 'lowest total-cost current quotation (price list) that can meet the required date',
  price_confirmation_required: false, arrives_late: false, required_date: '2027-01-05', total_cost_note: null, tie_notes: [], no_supplier_reason: null, historical_label: null,
}

const cells = (name) => within(screen.getByText(name).closest('tr')).getAllByRole('cell').map((c) => c.textContent)

describe('supplier comparison', () => {
  it('shows every supplier on the same quantity with its total cost, and the recommendation', () => {
    render(<SupplierComparison s={BOMBER} />)
    expect(screen.getByTestId('common-quantity')).toHaveTextContent('same required quantity, 1')
    expect(screen.getByTestId('common-quantity')).toHaveTextContent('Ranked by total cost')
    for (const [name, total] of [['Sunrise Garments Pvt Ltd', '1,420'], ['Royal Textiles', '1,550'], ['Fashion Wholesale Hub', '1,630']]) {
      const row = cells(name)
      expect(row[5]).toMatch(/^1/) // quantity 1, never 0
      expect(row[8]).toContain(total)
    }
    expect(cells('Royal Textiles')[5]).toContain('need for this lead time alone: 0') // kept as evidence
    expect(within(screen.getByText('Sunrise Garments Pvt Ltd').closest('tr')).getByText('Recommended')).toBeInTheDocument()
    expect(within(screen.getByText('Royal Textiles').closest('tr')).queryByText('Recommended')).toBeNull()
  })

  // Fashion Wholesale Hub with a minimum order of 5, as the API now returns it: need 1, supplies 5.
  const fwhMoq = {
    ...quoted(3, 'Fashion Wholesale Hub', '1480', 10, '150', '7550', '1'), base_quantity: '1', quantity: '5', goods_cost: '7400',
    price_list: { source: 'price_list_variant', unit_price: '1480', date: '2026-12-21', valid_until: '2027-12-31', min_order_qty: '5', pack_size: '1' },
    used: { source: 'price_list_variant', unit_price: '1480', date: '2026-12-21', valid_until: '2027-12-31', min_order_qty: '5', pack_size: '1' },
    moq: { min_order_qty: '5', adjusted_qty: '5', extra_units: '4', extra_cost: '5920', decision: 'needs manager decision', adjusted_total_cost: '7550' },
  }

  it('MOQ above the need: quantity, goods and total are at the minimum, with the extra units and the decision shown', () => {
    render(<SupplierComparison s={{ ...BOMBER, suppliers: [BOMBER.suppliers[0], BOMBER.suppliers[1], fwhMoq] }} />)
    const row = cells('Fashion Wholesale Hub')
    expect(row[5]).toMatch(/^5/)
    expect(screen.getByTestId('moq-extra-3')).toHaveTextContent('1 needed + 4 extra (minimum order)')
    expect(row[6]).toContain('Min 5: +4 units, +₹5,920.00')
    expect(row[6]).toContain('the manager decides when approving')
    expect(row[7]).toContain('7,400')
    expect(row[8]).toContain('7,550')
    expect(within(screen.getByText('Sunrise Garments Pvt Ltd').closest('tr')).getByText('Recommended')).toBeInTheDocument()
  })

  it('MOQ equal to the need or none: no extra units and no decision note', () => {
    render(<SupplierComparison s={{ ...BOMBER, suppliers: [BOMBER.suppliers[2]] }} />)
    const row = cells('Fashion Wholesale Hub')
    expect(row[5]).toMatch(/^1/)
    expect(screen.queryByTestId('moq-extra-3')).toBeNull()
    expect(row[6]).not.toContain('manager decides')
    expect(row[8]).toContain('1,630')
  })
})

const PO_ITEM = { id: 1, variant_id: 11, sku: 'TSH-BLK-M', product_name: 'Crew T-Shirt', size: 'M', color: 'Black', quantity: '2', unit_cost: '300', received_qty: '0', short_closed_qty: '0', remaining_qty: '2', line_total: '600' }
const PO = { id: 31, number: 'PO/2627/000001', supplier_id: 1, supplier_name: 'Charge Co', status: 'draft', expected_date: null, expected_date_source: null, notes: '', order_charge: '75.00', total: '675.00', created_by: 2, created_at: '2026-12-14T06:00:00Z', approved_at: null, status_reason: '', version: 1, item_count: 1, items: [PO_ITEM], receipts: [] }
const V = { id: 11, product_id: 1, size: 'M', color: 'Black', sku: 'TSH-BLK-M', barcode: '2000000000015', price: '699.00', avg_cost: '300.0000', stock_qty: '9.000', reorder_level: '5.000', is_active: true, product_name: 'Crew T-Shirt', unit: 'pcs', mrp: '799.00' }

describe('purchase order charge', () => {
  it('validates the charge', () => {
    const lines = [{ sku: 'A', quantity: '1', unit: 'pcs', unit_cost: '10' }]
    expect(validatePO({ supplier_id: '1', order_charge: '-5' }, lines)).toBe('Order charge cannot be negative.')
    expect(validatePO({ supplier_id: '1', order_charge: '' }, lines)).toBe('')
    expect(validatePO({ supplier_id: '1', order_charge: '40' }, lines)).toBe('')
  })

  it("fills in the supplier's recorded charge, adds it to the total and sends it", async () => {
    const calls = mockApi({
      'GET /auth/me': [200, USERS.manager],
      'GET /suppliers': [200, { items: [{ id: 1, name: 'Charge Co', order_charge: '75.00', is_active: true }, { id: 2, name: 'Free Co', order_charge: null, is_active: true }], total: 2, page: 1, page_size: 200 }],
      'GET /variants/search': [200, [V]],
      'POST /purchase-orders': [201, PO],
      'GET /purchase-orders/31': [200, PO],
    })
    renderApp('/purchases/orders/new', { as: 'manager' })
    const supplier = await screen.findByRole('combobox', { name: 'Supplier' })
    await waitFor(() => expect(within(supplier).getAllByRole('option')).toHaveLength(3))
    await userEvent.selectOptions(supplier, '1')
    expect(screen.getByLabelText('Order charge (₹)')).toHaveValue(75)
    await userEvent.type(screen.getByPlaceholderText(/Scan barcode/), 'TSH-BLK-M{Enter}')
    await userEvent.clear(await screen.findByRole('spinbutton', { name: /^Quantity TSH-BLK-M/ }))
    await userEvent.type(screen.getByRole('spinbutton', { name: /^Quantity TSH-BLK-M/ }), '2')
    expect(screen.getByTestId('po-total')).toHaveTextContent('Goods ₹600.00 + order charge ₹75.00')
    expect(screen.getByTestId('po-total')).toHaveTextContent('Total ₹675.00')
    await userEvent.selectOptions(supplier, '2') // no recorded charge: blank, not invented
    expect(screen.getByLabelText('Order charge (₹)')).toHaveValue(null)
    await userEvent.selectOptions(supplier, '1')
    await userEvent.click(screen.getByRole('button', { name: 'Save draft' }))
    await waitFor(() => expect(calls.find((c) => c.method === 'POST' && c.path === '/purchase-orders').body).toMatchObject({ supplier_id: 1, order_charge: '75' }))
  })

  it('shows the charge on the order', async () => {
    mockApi({ 'GET /auth/me': [200, USERS.manager], 'GET /purchase-orders/31': [200, PO] })
    renderApp('/purchases/orders/31', { as: 'manager' })
    expect(await screen.findByTestId('po-order-charge')).toHaveTextContent('₹75.00')
  })
})
