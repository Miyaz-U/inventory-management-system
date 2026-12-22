import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { FESTIVAL_SOURCE, SETTING_GROUPS, validateFestival, validatePrice, validateReceipt, validateSettings } from '../lib/replenishment.js'
import { mockApi, renderApp, USERS } from '../test/utils.jsx'
import { validatePO } from './PurchaseOrders.jsx'
import { validateSupplier } from './Suppliers.jsx'

afterEach(() => {
  vi.restoreAllMocks()
  sessionStorage.clear()
})

// The Replenishment page is lazy-loaded: load its code up front so slow machines don't hit findBy's wait limit.
beforeAll(() => import('./Replenishment.jsx'), 30_000)

const me = (role = 'manager') => ({ 'GET /auth/me': [200, USERS[role]] })
const page = (items) => ({ items, total: items.length, page: 1, page_size: 25 })

// ---------------------------------------------------------------- fixtures (shapes as returned by the API)

const supplierRow = (over) => ({
  supplier_id: 1, supplier_name: 'Sunrise Garments', price_list: null,
  purchase_history: { source: 'purchase_history', unit_price: '300', date: '2026-11-15', age_days: 30, min_order_qty: '1', pack_size: '1' },
  used: { source: 'purchase_history', unit_price: '300', date: '2026-11-15', age_days: 30, min_order_qty: '1', pack_size: '1' },
  eligible: true, exclusion_reasons: [], lead_time_days: 14, lead_time_source: 'default', lead_time_note: 'assumed (configured default)',
  arrival_date: '2026-12-29', feasibility: "can't meet date", on_time: { completed_orders: 0, on_time: 0, rate: null, used: false, note: 'insufficient evidence (n=0)' },
  required_qty: '9.9', quantity: '10', moq: null, order_charge: null, goods_cost: '3000', total_cost: null, ...over,
})

// a current price-list quotation (the only kind of price a supplier can be recommended on)
const QUOTED = {
  price_list: { source: 'price_list_variant', unit_price: '320', date: '2026-12-01', valid_until: null, min_order_qty: '1', pack_size: '1' },
  used: { source: 'price_list_variant', unit_price: '320', date: '2026-12-01', valid_until: null, min_order_qty: '1', pack_size: '1' },
  goods_cost: '3200',
}

const analysis = (over = {}) => ({
  variant_id: 11, sku: 'TSH-BLK-M', label: 'Crew T-Shirt M · Black', category_id: 1, forecast_level: 'variant', has_forecast: true, overdue: false,
  figures: {
    on_hand: '6', incoming: '4', incoming_orders: [{ order_id: 3, expected_date: '2026-12-20', quantity: '4' }], stock_position: '10',
    r: '0.5', t: '1', si_current_month: '1', today_sold: '1', today_demand_remaining: '0.25', required_qty: '9.9', recommended_qty: '10',
    window_start: '2026-12-15', window_end: '2027-01-12', window_days: '28', window_reasons: ['lead time 14 + review 14 days'], window_demand: '16.4', safety_stock: '3.5',
  },
  rate: {
    recent: { start: '2026-11-17', end: '2026-12-14', units: '13', days_in_stock: '28', rate: '0.464', s_hat: '1', rate_adjusted: '0.464', note: null },
    long: { start: '2026-09-16', end: '2026-12-14', units: '40', days_in_stock: '80', rate: '0.5', s_hat: '1', rate_adjusted: '0.5', note: null },
    r: '0.478', note: null,
  },
  trend: { recent: '0.46', previous: '0.5', t_raw: '0.92', t: '0.92', limited: false, note: null },
  seasonal: { valid_months: ['2 of 12 (window 1)'], complete_months: 2, years_of_history: '0 year(s) 2 month(s) (2 complete months)', windows_used: 0, limited: [], missing_months: ['Oct 2026: 12 in-stock days (needs 15)'], status: 'Neutral 1.0 – insufficient history (2 of 12 valid months)' },
  festivals: [{ festival: 'Pongal sale', lineage_id: 4, recorded_at: '2026-12-01T00:00:00Z', simulated: false, u: '1.5', source: 'configured assumption', evidence: null }],
  notes: [], stock_out: { stock_out_date: '2026-12-28', late_deliveries: [] }, required_arrival: '2026-12-28', order_by: '2026-12-14', priority: 'critical', lost_sales_value: '0',
  support: { level: 'moderate', reasons: ['29.5 days in stock (strong needs 60)'], weekly_cv: '1.6', days_in_stock: '29.5', units: '13' },
  suppliers: {
    suppliers: [supplierRow({ supplier_id: 3, supplier_name: 'Old Traders', arrival_date: '2026-12-29' }), supplierRow(QUOTED)],
    lowest_price: 3, lowest_current_quotation: 1, lowest_feasible: null, lowest_feasible_quotation: null, recommended: 1, recommendation_basis: 'lowest current quotation (cannot meet date)',
    price_confirmation_required: false, arrives_late: true, required_date: '2026-12-28', total_cost_note: 'total cost not comparable – order charge missing for Sunrise Garments', tie_notes: [], no_supplier_reason: null, historical_label: null,
  },
  lead_time_days: 14, lead_time_source: 'default', indicators: {}, spike_evidence: [],
  labels: { figures: 'calculated', data: 'simulated', calendar: 'configured', prices: 'configured / actual purchase history' },
  ...over,
})

const rec = (id, over = {}, data = {}) => ({
  id, plan_id: 7, variant_id: data.variant_id ?? 11, status: 'open', priority: 'critical', recommended_qty: '10', supplier_id: 1, lead_time_days: 14, lead_time_source: 'default',
  order_charge: null, moq_decision: null, decided_by: null, decided_at: null, reason: '', data: analysis(data), ...over,
})

const MOQ_SUPPLIERS = {
  suppliers: [supplierRow({ ...QUOTED, supplier_id: 2, supplier_name: 'Bulk Mills', price_list: { ...QUOTED.price_list, unit_price: '300', min_order_qty: '24' }, used: { ...QUOTED.used, unit_price: '300', min_order_qty: '24' }, moq: { min_order_qty: '24', adjusted_qty: '24', extra_units: '14', extra_cost: '4200', decision: null } })],
  lowest_price: 2, lowest_current_quotation: 2, lowest_feasible: 2, lowest_feasible_quotation: 2, recommended: 2, price_confirmation_required: false, arrives_late: false, required_date: '2026-12-28', total_cost_note: '', tie_notes: [], no_supplier_reason: null, historical_label: null,
}

const PLAN = {
  id: 7, as_of: '2026-12-14T06:00:00Z', as_of_date: '2026-12-14', config: {},
  summary: {
    variants_analysed: 73, recommendations: 2, by_priority: { critical: 1, high: 0, medium: 1, low: 0 },
    no_forecast: [{ variant_id: 50, sku: 'NEW-1', reason: 'fewer than 14 in-stock days and no category history' }],
    falling_demand: [{ variant_id: 12, sku: 'JNS-32', label: 'Slim Jeans 32 · Blue', flag: true, t_raw: '0.6', threshold: '0.8', evidence: { recent: { units: '3', days_in_stock: '28' }, previous: { units: '5', days_in_stock: '28' } }, recommendation: 'Reduce or skip the next order; review the range' }],
    excess_stock: [{ variant_id: 13, sku: 'KUR-L', label: 'Kurta L · Red', flag: true, stock_position: '40', lookahead_demand: '6', safety_stock: '1', excess_units: '33', days_of_cover: '400', value: '9900', recommendation: 'Hold purchases; consider a markdown or promotion' }],
    dead_stock: [{ variant_id: 14, sku: 'SCF-1', label: 'Scarf · Green', flag: true, last_sale: null, stock: '8', value: '1600', recommendation: 'Markdown / clearance review' }],
    data: 'simulated', store_state: null,
  },
  recommendations: [rec(101), rec(102, { priority: 'medium', supplier_id: 2, recommended_qty: '10' }, { variant_id: 15, sku: 'TSH-WHT-S', label: 'Crew T-Shirt S · White', suppliers: MOQ_SUPPLIERS })],
}

const planRoutes = (plan = PLAN) => ({
  'GET /replenishment/plans': [200, page(plan ? [{ id: plan.id }] : [])],
  [`GET /replenishment/plans/${PLAN.id}`]: [200, plan],
})

// multi-store Phase 3: another store can spare 6 of the 10 to buy (as a manager sees it: no `details`)
const TRANSFERS = {
  transfer_days: 2, arrival_date: '2026-12-16', required_arrival: '2026-12-28', arrival_basis: 'assumed transfer time of 2 day(s) (a configurable assumption)', purchase_qty: '10',
  options: [
    { store_id: 2, store_code: 'ALP', store_name: 'Alpha Store', transferable_qty: '6', suggested_qty: '6', covers_need: false, purchase_remaining_qty: '4', arrival_date: '2026-12-16', can_meet_date: true,
      source_locations: [{ id: 21, code: 'ALP-STOCK', name: 'Stock' }, { id: 22, code: 'ALP-BACK', name: 'Backroom' }], default_location_id: 22 },
    { store_id: 3, store_code: 'BET', store_name: 'Beta Store', transferable_qty: '3', suggested_qty: '3', covers_need: false, purchase_remaining_qty: '7', arrival_date: '2026-12-16', can_meet_date: true,
      source_locations: [{ id: 31, code: 'BET-STOCK', name: 'Stock' }], default_location_id: 31 },
  ],
}
const planWith = (r) => ({ ...PLAN, recommendations: [r] })

// ---------------------------------------------------------------- validators

describe('replenishment validators', () => {
  it('checks planning settings, including min < max pairs', () => {
    const ok = { recent_days: '28', long_days: '90', trend_min: '0.7', trend_max: '1.3', seasonal_min: '0.5', seasonal_max: '2' }
    const full = Object.fromEntries(Object.keys(ok).map((k) => [k, ok[k]]))
    // every other field: a valid number
    const e1 = validateSettings({ ...full, review_days: 'x' })
    expect(e1.review_days).toBe('Enter a number.')
    const e2 = validateSettings({ ...full, trend_min: '1.3', trend_max: '1.3', seasonal_min: '2', seasonal_max: '1', recent_days: '90', long_days: '28', safety_days: '-1' })
    expect(e2).toMatchObject({ trend_max: 'Must be above the minimum.', seasonal_max: 'Must be above the minimum.', long_days: 'Must be longer than the recent window.', safety_days: 'Zero or more.' })
  })

  it('checks festival entries', () => {
    const f = { name: 'Diwali', start_date: '2027-10-20', end_date: '2027-10-25', expected_change_pct: '40', prep_days: '21' }
    expect(validateFestival(f)).toEqual({})
    expect(validateFestival({ ...f, name: ' ', end_date: '2027-10-01', expected_change_pct: '-95', prep_days: '2.5' })).toEqual({
      name: 'Name is required.', end_date: 'Ends before it starts.', expected_change_pct: 'Between −90 and 500.', prep_days: 'Whole number of days.',
    })
    expect(validateFestival({ ...f, expected_change_pct: '' })).toEqual({})
  })

  it('checks supplier prices, receipts, purchase orders and supplier lead times', () => {
    const p = { target: { variant_id: 1 }, unit_price: '300', min_order_qty: '1', pack_size: '1', valid_from: '2026-12-01', valid_until: '' }
    expect(validatePrice(p)).toEqual({})
    expect(Object.keys(validatePrice({ ...p, target: null, unit_price: '', min_order_qty: '0', pack_size: '0', valid_until: '2026-11-01' })).sort()).toEqual(['min_order_qty', 'pack_size', 'target', 'unit_price', 'valid_until'])
    const lines = [{ sku: 'A', remaining: '5', quantity: '6' }]
    expect(validateReceipt({ delivery_reference: ' ', received_date: '2026-12-14' }, lines)).toMatch(/delivery reference/)
    expect(validateReceipt({ delivery_reference: 'DN-1', received_date: '2026-12-14' }, lines)).toBe('A: more than the 5 still due.')
    expect(validateReceipt({ delivery_reference: 'DN-1', received_date: '2026-12-14' }, [{ ...lines[0], quantity: '0' }])).toMatch(/at least one/)
    expect(validateReceipt({ delivery_reference: 'DN-1', received_date: '2026-12-14' }, [{ ...lines[0], quantity: '5' }])).toBe('')
    expect(validatePO({ supplier_id: '' }, [])).toBe('Choose a supplier.')
    expect(validatePO({ supplier_id: '1' }, [{ sku: 'A', unit: 'pcs', quantity: '1.5', unit_cost: '1' }])).toBe('A: whole numbers only.')
    expect(validateSupplier({ name: 'X', lead_time_days: '400', order_charge: '-1' })).toEqual({ lead_time_days: 'Whole days, 0–365 (blank = unknown).', order_charge: 'Zero or more (blank = unknown).' })
    expect(validateSupplier({ name: 'X', lead_time_days: '', order_charge: '' })).toEqual({})
  })

  it('labels festival sources without mixing assumptions and evidence', () => {
    expect(FESTIVAL_SOURCE('historical evidence (2 past occurrences)')).toBe('actual')
    expect(FESTIVAL_SOURCE('configured assumption (simulated demo entry)')).toBe('simulated')
    expect(FESTIVAL_SOURCE('configured assumption')).toBe('configured')
  })
})

// ---------------------------------------------------------------- replenishment plan

describe('replenishment plan', () => {
  it('generates a plan and shows labelled evidence and the supplier comparison', async () => {
    const calls = mockApi({ ...me(), ...planRoutes(null), 'POST /replenishment/plans': [201, { created: true, plan: PLAN }] })
    renderApp('/replenishment', { as: 'manager' })
    expect(await screen.findByText(/Generate a plan to see/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /generate plan/i }))
    expect(await screen.findByText('New plan generated.')).toBeInTheDocument()
    expect(calls.filter((c) => c.method === 'POST' && c.path === '/replenishment/plans')).toHaveLength(1)
    expect(screen.getByTestId('data-label')).toHaveTextContent('Simulated demo data')
    expect(screen.getByTestId('stat-Variants analysed')).toHaveTextContent('73')
    expect(screen.getByTestId('stat-Critical / high')).toHaveTextContent('1 / 0')
    expect(screen.getByText(/fewer than 14 in-stock days/)).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Show details for TSH-BLK-M' }))
    const ev = screen.getByTestId('evidence')
    expect(within(ev).getByText('Why this quantity')).toBeInTheDocument()
    expect(within(ev).getByText(/PO #3: 4 due/)).toBeInTheDocument()
    // seasonal evidence: valid months, history length, windows used and missing months are all shown
    expect(within(ev).getByText(/Neutral 1.0 – insufficient history \(2 of 12 valid months\) · valid months 2 of 12 \(window 1\) · history 0 year\(s\) 2 month\(s\).* · 0 historical window\(s\) · missing or incomplete: Oct 2026/)).toBeInTheDocument()
    expect(within(ev).getByText('Pongal sale')).toBeInTheDocument()
    expect(within(ev).getAllByText('Configured assumption').length).toBeGreaterThan(0)
    expect(within(ev).getAllByText('Simulated').length).toBeGreaterThan(0) // on-hand figures come from simulated data
    const cmp = within(ev).getByTestId('supplier-comparison')
    expect(within(cmp).getByText('Recommended')).toBeInTheDocument()
    // the cheaper historical price is reference only; the recommendation is the current quotation
    expect(within(cmp).getByText('Lowest price (historical)')).toBeInTheDocument()
    expect(within(cmp).getByText('Recommended').closest('tr')).toHaveTextContent('Sunrise Garments')
    expect(within(cmp).getByText('Lowest price (historical)').closest('tr')).toHaveTextContent('Old Traders')
    expect(within(cmp).getByText(/Historical purchase price \(not a quotation\) · 15 Nov 2026 \(30 days old\)/)).toBeInTheDocument()
    expect(within(cmp).getAllByText('Assumed default').length).toBe(2)
    expect(within(cmp).getByText(/No current quotation can deliver before the projected stock-out/)).toBeInTheDocument()
    expect(within(cmp).getByText(/order charge missing/)).toBeInTheDocument()
  })

  it('tells the user when generation returned the existing plan', async () => {
    mockApi({ ...me('admin'), ...planRoutes(), 'POST /replenishment/plans': [200, { created: false, plan: PLAN }] })
    renderApp('/replenishment', { as: 'admin' })
    await userEvent.click(await screen.findByRole('button', { name: /generate plan/i }))
    expect(await screen.findByText(/showing the existing plan/)).toBeInTheDocument()
  })

  it('says when a saved plan is out of date and clears the notice after generating a new plan', async () => {
    const stale = {
      ...PLAN, out_of_date: true,
      changes_since: [{ kind: 'purchase_orders', count: 1, message: '1 purchase order(s) approved, cancelled or closed short since this plan' }],
    }
    const fresh = { ...PLAN, id: 8, out_of_date: false, changes_since: [], recommendations: [] }
    const calls = mockApi({ ...me('admin'), ...planRoutes(stale), 'POST /replenishment/plans': [201, { created: true, plan: fresh }] })
    renderApp('/replenishment', { as: 'admin' })
    const banner = await screen.findByTestId('plan-out-of-date')
    expect(banner).toHaveTextContent(/out of date: generate a new plan/)
    expect(banner).toHaveTextContent(/1 purchase order\(s\) approved/)
    await userEvent.click(screen.getByRole('button', { name: /generate plan/i }))
    expect(await screen.findByText('New plan generated.')).toBeInTheDocument()
    expect(screen.queryByTestId('plan-out-of-date')).not.toBeInTheDocument()
    expect(calls.some((c) => c.method === 'POST' && c.path === '/replenishment/plans')).toBe(true)
  })

  it('shows no out-of-date notice for a current plan', async () => {
    mockApi({ ...me('admin'), ...planRoutes({ ...PLAN, out_of_date: false, changes_since: [] }) })
    renderApp('/replenishment', { as: 'admin' })
    expect(await screen.findByText(/Plan #7/)).toBeInTheDocument()
    expect(screen.queryByTestId('plan-out-of-date')).not.toBeInTheDocument()
  })

  it('approves a recommendation with the chosen supplier', async () => {
    const calls = mockApi({ ...me(), ...planRoutes(), 'POST /replenishment/recommendations/101/approve': [200, rec(101, { status: 'approved' })] })
    renderApp('/replenishment', { as: 'manager' })
    await userEvent.click(await screen.findByRole('button', { name: 'Show details for TSH-BLK-M' }))
    await userEvent.click(screen.getByRole('button', { name: 'Approve…' }))
    const dialog = screen.getByRole('dialog', { name: 'Approve TSH-BLK-M' })
    // the current quotation is prefilled as the confirmed price and named as the reference
    expect(within(dialog).getByLabelText(/Confirmed unit price/)).toHaveValue(320)
    expect(within(dialog).getByTestId('price-reference')).toHaveTextContent(/current quotation ₹320.00/)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Approve 10 units' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(calls.find((c) => c.path === '/replenishment/recommendations/101/approve').body).toEqual({ supplier_id: 1, unit_price: '320', reason: '' })
  })

  it('makes the manager decide on a minimum order quantity, showing extra units and cost', async () => {
    const calls = mockApi({ ...me(), ...planRoutes(), 'POST /replenishment/recommendations/102/approve': [200, rec(102)] })
    renderApp('/replenishment', { as: 'manager' })
    await userEvent.click(await screen.findByRole('button', { name: 'Show details for TSH-WHT-S' }))
    expect(screen.getByText(/Min 24: \+14 units, \+₹4,200.00/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Approve…' }))
    const dialog = screen.getByRole('dialog')
    expect(within(dialog).getByRole('note')).toHaveTextContent(/ordering 24 means 14 extra units costing ₹4,200.00 more/)
    expect(within(dialog).queryByRole('button', { name: /^Approve \d/ })).not.toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Accept 24 units' }))
    await waitFor(() => expect(calls.some((c) => c.path.endsWith('/102/approve'))).toBe(true))
    expect(calls.find((c) => c.path.endsWith('/102/approve')).body).toMatchObject({ supplier_id: 2, unit_price: '300', accept_moq: true })
  })

  it('requires a supplier choice and a confirmed price when only historical prices exist', async () => {
    const HIST = { suppliers: [supplierRow()], lowest_price: 1, lowest_current_quotation: null, lowest_feasible: null, lowest_feasible_quotation: null, recommended: null,
      recommendation_basis: null, price_confirmation_required: true, arrives_late: false, required_date: '2026-12-28', total_cost_note: '', tie_notes: [],
      no_supplier_reason: 'No supplier can be recommended based on current pricing: historical supplier information is available for Sunrise Garments, but current quotation data is missing', historical_label: null }
    const plan = { ...PLAN, recommendations: [rec(101, { supplier_id: null }, { suppliers: HIST })] }
    const calls = mockApi({ ...me(), ...planRoutes(plan), 'POST /replenishment/recommendations/101/approve': [200, rec(101, { status: 'approved' })] })
    renderApp('/replenishment', { as: 'manager' })
    expect(await screen.findByText('Price confirmation required')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Show details for TSH-BLK-M' }))
    expect(screen.queryByText('Recommended')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Approve…' }))
    const dialog = screen.getByRole('dialog', { name: 'Approve TSH-BLK-M' })
    expect(within(dialog).getByRole('note')).toHaveTextContent(/Price confirmation required/)
    const price = within(dialog).getByLabelText(/Confirmed unit price/)
    expect(price).toHaveValue(null) // a historical price is never prefilled as the order price
    await userEvent.click(within(dialog).getByRole('button', { name: 'Approve' }))
    expect(within(dialog).getByText('Choose a supplier.')).toBeInTheDocument()
    await userEvent.selectOptions(within(dialog).getByLabelText('Supplier'), '1')
    expect(within(dialog).getByTestId('price-reference')).toHaveTextContent(/Reference only: historical purchase price ₹300.00.*not a quotation/)
    expect(price).toHaveValue(null)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Approve 10 units' }))
    expect(within(dialog).getByText('Enter the confirmed unit price.')).toBeInTheDocument()
    expect(calls.some((c) => c.path.endsWith('/approve'))).toBe(false)
    await userEvent.type(price, '305.5')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Approve 10 units' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(calls.find((c) => c.path.endsWith('/101/approve')).body).toEqual({ supplier_id: 1, unit_price: '305.5', reason: '' })
  })

  it('asks to confirm the price of a line approved before confirmation was required', async () => {
    const plan = { ...PLAN, recommendations: [rec(101, { status: 'approved' }, { approved: { supplier_id: 1, unit_price: '300' } })] }
    mockApi({ ...me(), ...planRoutes(plan) })
    renderApp('/replenishment', { as: 'manager' })
    expect(await screen.findByText('Price not confirmed')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Show details for TSH-BLK-M' }))
    expect(screen.getByText(/Approved before price confirmation was required/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Confirm price…' })).toBeInTheDocument()
  })

  it('requires a reason to dismiss', async () => {
    const calls = mockApi({ ...me(), ...planRoutes(), 'POST /replenishment/recommendations/101/dismiss': [200, rec(101, { status: 'dismissed' })] })
    renderApp('/replenishment', { as: 'manager' })
    await userEvent.click(await screen.findByRole('button', { name: 'Show details for TSH-BLK-M' }))
    await userEvent.click(screen.getByRole('button', { name: 'Dismiss…' }))
    const dialog = screen.getByRole('dialog')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Dismiss recommendation' }))
    expect(within(dialog).getByText('Enter a reason for dismissing.')).toBeInTheDocument()
    expect(calls.some((c) => c.path.endsWith('/dismiss'))).toBe(false)
    await userEvent.type(within(dialog).getByLabelText('Reason'), 'Range discontinued')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Dismiss recommendation' }))
    await waitFor(() => expect(calls.find((c) => c.path.endsWith('/dismiss')).body).toEqual({ reason: 'Range discontinued' }))
  })

  it('creates draft purchase orders and links to them; reports a superseded plan', async () => {
    const approved = { ...PLAN, recommendations: [rec(101, { status: 'approved' }), PLAN.recommendations[1]] }
    let n = 0
    mockApi({
      ...me(), ...planRoutes(approved),
      'POST /replenishment/plans/7/draft-orders': () => (++n === 1 ? [201, { purchase_order_ids: [31] }] : [409, { detail: { code: 'superseded_plan', message: 'This plan has been superseded by a newer plan. Use the latest plan.' } }]),
    })
    renderApp('/replenishment', { as: 'manager' })
    const btn = await screen.findByRole('button', { name: 'Create draft purchase orders' })
    expect(screen.getByText(/1 approved/)).toBeInTheDocument()
    await userEvent.click(btn)
    expect(await screen.findByRole('link', { name: 'PO #31' })).toHaveAttribute('href', '/purchases/orders/31')
    await userEvent.click(screen.getByRole('button', { name: 'Create draft purchase orders' }))
    expect(await screen.findByText(/superseded by a newer plan.*Generate or reload/)).toBeInTheDocument()
  })

  it('shows falling demand separately from excess and dead stock', async () => {
    mockApi({ ...me(), ...planRoutes() })
    renderApp('/replenishment?tab=falling', { as: 'manager' })
    expect(await screen.findByText('Slim Jeans 32 · Blue')).toBeInTheDocument()
    expect(screen.queryByText('Kurta L · Red')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('tab', { name: 'Excess & dead stock' }))
    expect(await screen.findByText('Kurta L · Red')).toBeInTheDocument()
    expect(screen.getByText('Scarf · Green')).toBeInTheDocument()
    expect(screen.getByText('Never sold')).toBeInTheDocument()
    expect(screen.queryByText('Slim Jeans 32 · Blue')).not.toBeInTheDocument()
  })

  it('keeps cashiers out of replenishment', async () => {
    mockApi({ ...me('cashier'), 'GET /pos/store': [200, {}] })
    renderApp('/replenishment', { as: 'cashier' })
    await waitFor(() => expect(screen.queryByRole('heading', { name: 'Replenishment' })).not.toBeInTheDocument())
    expect(screen.queryByRole('link', { name: 'Replenishment' })).not.toBeInTheDocument()
  })
})

// ---------------------------------------------------------------- calendar, settings, forecast check

const FEST = { id: 5, lineage_id: 4, name: 'Pongal sale', type: 'promotion', start_date: '2027-01-14', end_date: '2027-01-16', states: ['TN'], category_ids: [1], expected_change_pct: '50.00', prep_days: 10, notes: '', is_active: true, is_simulated: false, recorded_at: '2026-12-01T00:00:00Z', superseded_at: null, recorded_by: 2 }
const SIM = { ...FEST, id: 6, lineage_id: 6, name: 'Demo festival (simulated)', is_simulated: true, states: [], category_ids: [] }
const calRoutes = { 'GET /festivals': [200, page([FEST, SIM])], 'GET /replenishment/states': [200, [{ code: 'KA', name: 'Karnataka' }, { code: 'TN', name: 'Tamil Nadu' }]], 'GET /categories': [200, [{ id: 1, name: 'T-Shirts' }, { id: 2, name: 'Jeans' }]] }

describe('transfer suggestions', () => {
  it('shows what another store can spare, keeps the purchase quantity and labels arrival as an assumption', async () => {
    mockApi({ ...me(), ...planRoutes(planWith(rec(101, {}, { transfers: TRANSFERS }))) })
    renderApp('/replenishment', { as: 'manager' })
    expect(await screen.findByText('2 transfer options')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Show details for TSH-BLK-M' }))
    const box = screen.getByTestId('transfer-options')
    expect(box).toHaveTextContent(/purchase quantity stays 10/)
    expect(box).toHaveTextContent(/assumption \(2-day transfer time/)
    const row = within(box).getByText('Alpha Store').closest('tr')
    expect(within(row).getAllByRole('cell').map((c) => c.textContent)).toEqual(['Alpha Store', '6', '6', '4', expect.stringMatching(/in time/)])
    expect(within(box).queryByTestId('transfer-details')).not.toBeInTheDocument() // managers do not get another store's figures
  })

  it("shows the other store's figures to administrators when the API sends them", async () => {
    const details = { on_hand: '40', reserved_out: '5', available: '35', incoming: '0', lookahead_demand: '20', lookahead_days: 60, safety_stock: '3', location_balances: {} }
    const t = { ...TRANSFERS, options: [{ ...TRANSFERS.options[0], details }] }
    mockApi({ ...me('admin'), ...planRoutes(planWith(rec(101, {}, { transfers: t }))) })
    renderApp('/replenishment', { as: 'admin' })
    await userEvent.click(await screen.findByRole('button', { name: 'Show details for TSH-BLK-M' }))
    expect(screen.getByTestId('transfer-details')).toHaveTextContent('On hand 40 (5 reserved) · incoming 0 · next 60 days\' demand 20 · safety 3')
  })

  it('creates a draft transfer from the chosen store and location', async () => {
    const created = rec(101, { transfer: { id: 9, number: 'TRF/2627/000009', status: 'draft' } }, { transfers: TRANSFERS })
    let after = false
    const calls = mockApi({
      ...me(),
      'GET /replenishment/plans': [200, page([{ id: 7 }])],
      'GET /replenishment/plans/7': () => [200, planWith(after ? created : rec(101, {}, { transfers: TRANSFERS }))],
      'POST /replenishment/recommendations/101/transfer': () => {
        after = true
        return [201, { transfer: created.transfer, recommendation: created }]
      },
    })
    renderApp('/replenishment', { as: 'manager' })
    await userEvent.click(await screen.findByRole('button', { name: 'Show details for TSH-BLK-M' }))
    await userEvent.click(screen.getByRole('button', { name: 'Create draft transfer…' }))
    const dialog = screen.getByRole('dialog', { name: 'Transfer TSH-BLK-M' })
    expect(within(dialog).getByLabelText('Send from location')).toHaveValue('22') // the largest balance, preselected
    expect(within(dialog).getByLabelText(/Quantity/)).toHaveValue(6)
    expect(within(dialog).getByTestId('transfer-remaining')).toHaveTextContent('Then buy 4 of the 10 recommended')
    // switching store resets location and quantity to that store's suggestion
    await userEvent.selectOptions(within(dialog).getByLabelText('From store'), '3')
    expect(within(dialog).getByLabelText('Send from location')).toHaveValue('31')
    expect(within(dialog).getByLabelText(/Quantity/)).toHaveValue(3)
    await userEvent.selectOptions(within(dialog).getByLabelText('From store'), '2')
    const q = within(dialog).getByLabelText(/Quantity/)
    await userEvent.clear(q)
    await userEvent.type(q, '7')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Create draft transfer' }))
    expect(within(dialog).getByText('At most 6 can be moved from Alpha Store.')).toBeInTheDocument()
    expect(calls.some((c) => c.path.endsWith('/101/transfer'))).toBe(false)
    await userEvent.clear(q)
    await userEvent.type(q, '5')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Create draft transfer' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(calls.find((c) => c.path.endsWith('/101/transfer')).body).toEqual({ from_location_id: 22, quantity: '5', notes: '' })
    expect(await screen.findByRole('link', { name: 'TRF/2627/000009' })).toHaveAttribute('href', '/transfers/9')
    expect(screen.queryByRole('button', { name: 'Create draft transfer…' })).not.toBeInTheDocument()
  })

  it('shows a server refusal in the dialog', async () => {
    mockApi({ ...me(), ...planRoutes(planWith(rec(101, {}, { transfers: TRANSFERS }))),
      'POST /replenishment/recommendations/101/transfer': [409, { detail: { code: 'transfer_exists', message: 'Transfer TRF/1 was already created for this line' } }] })
    renderApp('/replenishment', { as: 'manager' })
    await userEvent.click(await screen.findByRole('button', { name: 'Show details for TSH-BLK-M' }))
    await userEvent.click(screen.getByRole('button', { name: 'Create draft transfer…' }))
    await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Create draft transfer' }))
    expect(await within(screen.getByRole('dialog')).findByText('Transfer TRF/1 was already created for this line')).toBeInTheDocument()
  })

  it('shows approved transfers and reservations in the calculation, and nothing for single-store plans', async () => {
    const figures = { ...analysis().figures, on_hand: '6', reserved_out: '2', available: '4', incoming: '9', in_transit: '1', transfer_in: '4' }
    mockApi({ ...me(), ...planRoutes(planWith(rec(101, {}, { figures, transfers: null }))) })
    renderApp('/replenishment', { as: 'manager' })
    await userEvent.click(await screen.findByRole('button', { name: 'Show details for TSH-BLK-M' }))
    const ev = screen.getByTestId('evidence')
    const value = (label) => within(ev).getByText(label).closest('div').parentElement.textContent
    expect(value('+ Reserved for approved transfers to other stores')).toMatch(/2/)
    expect(value('− Incoming (approved purchase orders only)')).toMatch(/4/) // 9 − 1 in transit − 4 transfers
    expect(value('− In transit to this store')).toMatch(/1/)
    expect(value('− Approved transfers to this store')).toMatch(/4/)
    expect(screen.queryByTestId('transfer-options')).not.toBeInTheDocument()
    expect(screen.queryByText(/transfer option/)).not.toBeInTheDocument()
  })
})

describe('festival calendar', () => {
  it('lists entries with regions and categories; simulated entries are labelled and read-only', async () => {
    mockApi({ ...me(), ...calRoutes })
    renderApp('/replenishment?tab=calendar', { as: 'manager' })
    const row = (await screen.findByText('Pongal sale')).closest('tr')
    expect(within(row).getByText('Tamil Nadu')).toBeInTheDocument()
    expect(within(row).getByText('T-Shirts')).toBeInTheDocument()
    expect(within(row).getByText('+50%')).toBeInTheDocument()
    const sim = screen.getByText('Demo festival (simulated)').closest('tr')
    expect(within(sim).getByText('Simulated')).toBeInTheDocument()
    expect(within(sim).getByText('All states')).toBeInTheDocument()
    expect(within(sim).queryByRole('button', { name: 'Edit' })).not.toBeInTheDocument()
  })

  it('adds an entry after validation', async () => {
    const calls = mockApi({ ...me(), ...calRoutes, 'POST /festivals': [201, FEST] })
    renderApp('/replenishment?tab=calendar', { as: 'manager' })
    await userEvent.click(await screen.findByRole('button', { name: /add entry/i }))
    const dialog = screen.getByRole('dialog')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    expect(within(dialog).getByText('Name is required.')).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
    await userEvent.type(within(dialog).getByLabelText('Name'), 'Onam')
    await userEvent.type(within(dialog).getByLabelText('Start date'), '2027-08-25')
    await userEvent.type(within(dialog).getByLabelText('End date'), '2027-08-30')
    await userEvent.type(within(dialog).getByLabelText('Expected demand change (%)'), '30')
    await userEvent.click(within(dialog).getByLabelText('Karnataka'))
    await userEvent.click(within(dialog).getByLabelText('Jeans'))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
    expect(calls.find((c) => c.method === 'POST').body).toEqual({
      name: 'Onam', type: 'festival', start_date: '2027-08-25', end_date: '2027-08-30', states: ['KA'], category_ids: [2],
      expected_change_pct: '30', prep_days: 0, notes: '', is_active: true,
    })
  })

  it('edits by saving a new version and shows the history', async () => {
    const calls = mockApi({ ...me(), ...calRoutes, 'PUT /festivals/5': [200, FEST], 'GET /festivals/4/history': [200, [{ ...FEST, id: 3, superseded_at: '2026-12-05T00:00:00Z', expected_change_pct: '40' }, FEST]] })
    renderApp('/replenishment?tab=calendar', { as: 'manager' })
    const row = (await screen.findByText('Pongal sale')).closest('tr')
    await userEvent.click(within(row).getByRole('button', { name: 'Edit' }))
    const dialog = screen.getByRole('dialog')
    await userEvent.click(within(dialog).getByLabelText('Active'))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    expect(calls.find((c) => c.method === 'PUT').body).toMatchObject({ is_active: false, states: ['TN'], expected_change_pct: '50' })
    await userEvent.click(within(screen.getByText('Pongal sale').closest('tr')).getByRole('button', { name: 'History' }))
    const hist = await screen.findByRole('dialog', { name: /History/ })
    expect(within(hist).getAllByRole('listitem')).toHaveLength(2)
    expect(within(hist).getByText(/replaced/)).toBeInTheDocument()
  })
})

describe('planning settings and forecast check', () => {
  // every setting the API returns; the planning periods and the min/max pairs get their real defaults
  const DEFAULTS = {
    ...Object.fromEntries(SETTING_GROUPS.flatMap(([, fields]) => fields.map(([k]) => [k, 1]))),
    review_days: 14, safety_days: 7, lookahead_days: 60, recent_days: 28, long_days: 90, recent_weight: '0.6', trend_min: '0.7', trend_max: '1.3', seasonal_min: '0.5', seasonal_max: '2.0',
  }

  it('saves settings, marks customised values and resets to defaults', async () => {
    const config = { ...DEFAULTS, safety_days: 10 }
    const calls = mockApi({ ...me(), 'GET /replenishment/settings': [200, { config, defaults: DEFAULTS, customised: ['safety_days'] }], 'PUT /replenishment/settings': (b) => [200, { config: b, defaults: DEFAULTS, customised: [] }] })
    renderApp('/replenishment?tab=settings', { as: 'manager' })
    const safety = await screen.findByLabelText('Safety stock (days of demand) •')
    expect(safety).toHaveValue(10)
    expect(screen.getByText('Default 7')).toBeInTheDocument()
    expect(screen.getByLabelText('Demand review period (days)')).toHaveValue(14)
    expect(screen.getByLabelText('Look-ahead period (days)')).toHaveValue(60)
    await userEvent.clear(screen.getByLabelText('Trend factor maximum'))
    await userEvent.type(screen.getByLabelText('Trend factor maximum'), '0.5')
    await userEvent.click(screen.getByRole('button', { name: 'Save settings' }))
    expect(screen.getByText('Must be above the minimum.')).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'PUT')).toBe(false)
    await userEvent.click(screen.getByRole('button', { name: /reset to defaults/i }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    expect(calls.find((c) => c.method === 'PUT').body).toMatchObject({ review_days: '14', safety_days: '7', lookahead_days: '60' })
    expect(await screen.findByText(/apply to the next plan/)).toBeInTheDocument()
  })

  it('runs the forecast check and labels the retrospective part separately', async () => {
    const m = (n) => ({ n, mae: '1.25', wape: '0.4', bias: '-0.2' })
    mockApi({
      ...me(),
      'GET /replenishment/backtest': [200, {
        horizon_days: 28, origins: ['2026-10-01', '2026-11-01'], data: 'simulated', data_note: 'Simulated demo data — not real business history', supplier_settings_note: 'Feasibility for past dates uses current supplier settings', status: 'ok',
        point_in_time: { groups: { all: { model: m(40), baseline_last_28_days: m(40) }, sufficient: { model: m(30), baseline_last_28_days: m(30) }, insufficient: { model: m(10), baseline_last_28_days: m(10) } }, no_forecast_samples: 5, samples: [] },
        retrospective: { label: "Retrospective (uses today's calendar) – not evidence of live accuracy", groups: { all: { model: m(40), baseline_last_28_days: m(40) } }, no_forecast_samples: 5, samples: [] },
      }],
    })
    renderApp('/replenishment?tab=check', { as: 'manager' })
    await userEvent.click(await screen.findByRole('button', { name: 'Run forecast check' }))
    const bt = await screen.findByTestId('backtest')
    expect(within(bt).getByText(/Point-in-time results/)).toBeInTheDocument()
    expect(within(bt).getAllByText(/n=40 · MAE 1.25 · WAPE 40.0% · bias -0.20/).length).toBe(4)
    expect(within(bt).getByText(/5 cases had no forecast/)).toBeInTheDocument()
    expect(within(bt).getByText(/Retrospective analysis — not a measure of live accuracy/)).toBeInTheDocument()
    expect(within(bt).getByTestId('data-label')).toHaveTextContent('Simulated demo data')
    expect(screen.getByText(/not proof of future accuracy/)).toBeInTheDocument()
  })

  it('reports insufficient history plainly', async () => {
    mockApi({ ...me(), 'GET /replenishment/backtest': [200, { horizon_days: 28, origins: [], data: 'simulated', data_note: null, supplier_settings_note: 'x', status: 'Insufficient history: no origin with 28 days before and 28 days after', point_in_time: null, retrospective: null }] })
    renderApp('/replenishment?tab=check', { as: 'manager' })
    await userEvent.click(await screen.findByRole('button', { name: 'Run forecast check' }))
    expect(await screen.findByText(/Insufficient history: no origin/)).toBeInTheDocument()
    expect(screen.queryByText(/Point-in-time results/)).not.toBeInTheDocument()
  })
})

// ---------------------------------------------------------------- purchase orders

const item = (over = {}) => ({ id: 1, variant_id: 11, sku: 'TSH-BLK-M', product_name: 'Crew T-Shirt', size: 'M', color: 'Black', quantity: '10', unit_cost: '300', received_qty: '0', short_closed_qty: '0', remaining_qty: '10', line_total: '3000', ...over })
const PO = { id: 31, number: 'PO/2627/000001', supplier_id: 1, supplier_name: 'Sunrise Garments', status: 'draft', expected_date: null, expected_date_source: null, notes: '', total: '3000', created_by: 2, created_at: '2026-12-14T06:00:00Z', approved_at: null, status_reason: '', version: 1, item_count: 1, items: [item()], receipts: [] }

describe('purchase orders', () => {
  it('shows the Purchase orders tab beside direct purchases', async () => {
    mockApi({ ...me(), 'GET /purchases': [200, page([])], 'GET /purchase-orders': [200, page([PO])] })
    renderApp('/purchases', { as: 'manager' })
    expect(await screen.findByText('No purchases yet.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('tab', { name: 'Purchase orders' }))
    expect(await screen.findByRole('link', { name: 'PO/2627/000001' })).toHaveAttribute('href', '/purchases/orders/31')
    expect(within(screen.getByRole('link', { name: 'PO/2627/000001' }).closest('tr')).getByText('Draft')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /new purchase order/i })).toBeInTheDocument()
  })

  it('submits a draft and approves a pending order', async () => {
    let status = 'draft'
    const calls = mockApi({
      ...me(),
      'GET /purchase-orders/31': () => [200, { ...PO, status }],
      'POST /purchase-orders/31/submit': () => ((status = 'pending'), [200, { ...PO, status }]),
      'POST /purchase-orders/31/approve': () => ((status = 'approved'), [200, { ...PO, status }]),
    })
    renderApp('/purchases/orders/31', { as: 'manager' })
    await userEvent.click(await screen.findByRole('button', { name: 'Submit for approval' }))
    expect(await screen.findByText('Pending approval')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Approve' }))
    expect(await screen.findByText(/now count as incoming stock/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Receive goods…' })).toBeInTheDocument()
    expect(calls.map((c) => c.method + ' ' + c.path)).toContain('POST /purchase-orders/31/approve')
  })

  it('rejects only with a reason', async () => {
    const calls = mockApi({ ...me(), 'GET /purchase-orders/31': [200, { ...PO, status: 'pending' }], 'POST /purchase-orders/31/reject': [200, { ...PO, status: 'rejected' }] })
    renderApp('/purchases/orders/31', { as: 'manager' })
    await userEvent.click(await screen.findByRole('button', { name: 'Reject…' }))
    const dialog = screen.getByRole('dialog', { name: 'Reject purchase order' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Confirm' }))
    expect(within(dialog).getByText('A reason is required.')).toBeInTheDocument()
    await userEvent.type(within(dialog).getByLabelText('Reason'), 'Price too high')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Confirm' }))
    await waitFor(() => expect(calls.find((c) => c.path.endsWith('/reject')).body).toEqual({ reason: 'Price too high' }))
  })

  it('receives part of an order with a delivery reference, then closes it short', async () => {
    let po = { ...PO, status: 'approved' }
    const calls = mockApi({
      ...me(),
      'GET /purchase-orders/31': () => [200, po],
      'POST /purchase-orders/31/receive': (b) => {
        po = { ...po, status: 'partially_received', items: [item({ received_qty: '4', remaining_qty: '6' })], receipts: [{ id: 1, delivery_reference: b.delivery_reference, received_date: b.received_date, purchase_id: 9, purchase_number: 'PUR/2627/000009', user_id: 2, created_at: '', lines: b.lines }] }
        return [201, { replayed: false, receipt: po.receipts[0], purchase_order: po }]
      },
      'POST /purchase-orders/31/close-short': (b) => ((po = { ...po, status: 'closed_short', status_reason: b.reason, items: [item({ received_qty: '4', short_closed_qty: '6', remaining_qty: '0' })] }), [200, po]),
    })
    renderApp('/purchases/orders/31', { as: 'manager' })
    await userEvent.click(await screen.findByRole('button', { name: 'Receive goods…' }))
    let dialog = screen.getByRole('dialog')
    const qtyInput = within(dialog).getByLabelText('Received TSH-BLK-M')
    expect(qtyInput).toHaveValue(10)
    await userEvent.clear(qtyInput)
    await userEvent.type(qtyInput, '12')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Record delivery' }))
    expect(within(dialog).getByText(/delivery reference/)).toBeInTheDocument()
    await userEvent.type(within(dialog).getByLabelText('Delivery reference'), 'DN-7781')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Record delivery' }))
    expect(within(dialog).getByText('TSH-BLK-M: more than the 10 still due.')).toBeInTheDocument()
    await userEvent.clear(qtyInput)
    await userEvent.type(qtyInput, '4')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Record delivery' }))
    expect(await screen.findByText(/Delivery DN-7781 received: stock updated \(PUR\/2627\/000009\)/)).toBeInTheDocument()
    expect(calls.find((c) => c.path.endsWith('/receive')).body).toMatchObject({ delivery_reference: 'DN-7781', lines: [{ variant_id: 11, quantity: '4' }] })
    expect(screen.getByText('Partially received')).toBeInTheDocument()
    expect(screen.getByText('DN-7781')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Close short…' }))
    dialog = screen.getByRole('dialog', { name: 'Close short' })
    expect(within(dialog).getByText(/remainder \(6 units\) is written off permanently/)).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Confirm' }))
    expect(within(dialog).getByText('A reason is required.')).toBeInTheDocument()
    await userEvent.type(within(dialog).getByLabelText('Reason'), 'Supplier out of stock')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Confirm' }))
    expect(await screen.findByText('Reason: Supplier out of stock')).toBeInTheDocument()
    expect(screen.getAllByText('Closed short').length).toBe(2) // status badge + column header
    expect(screen.queryByRole('button', { name: 'Receive goods…' })).not.toBeInTheDocument()
  })

  it('says when a repeated delivery was already recorded', async () => {
    const po = { ...PO, status: 'partially_received', items: [item({ received_qty: '4', remaining_qty: '6' })] }
    mockApi({ ...me(), 'GET /purchase-orders/31': [200, po], 'POST /purchase-orders/31/receive': [200, { replayed: true, receipt: { delivery_reference: 'DN-7781' }, purchase_order: po }] })
    renderApp('/purchases/orders/31', { as: 'manager' })
    await userEvent.click(await screen.findByRole('button', { name: 'Receive goods…' }))
    await userEvent.type(screen.getByLabelText('Delivery reference'), 'DN-7781')
    await userEvent.click(screen.getByRole('button', { name: 'Record delivery' }))
    expect(await screen.findByText(/already recorded: nothing changed/)).toBeInTheDocument()
  })

  it('keeps cashiers out of purchase orders', async () => {
    mockApi({ ...me('cashier'), 'GET /pos/store': [200, {}] })
    renderApp('/purchases/orders/31', { as: 'cashier' })
    await waitFor(() => expect(screen.queryByText(/Purchase order PO/)).not.toBeInTheDocument())
  })
})

// ---------------------------------------------------------------- suppliers, store state, assistant

describe('suppliers, store state and assistant', () => {
  const SUP = { id: 1, name: 'Sunrise Garments', phone: '', email: '', gstin: '', address: '', is_active: true, lead_time_days: null, order_charge: null }

  it('edits supplier lead time and order charge; blank means unknown', async () => {
    const calls = mockApi({ ...me(), 'GET /suppliers': [200, page([SUP, { ...SUP, id: 2, name: 'Bulk Mills', lead_time_days: 7, order_charge: '250.00' }])], 'PATCH /suppliers/1': [200, SUP] })
    renderApp('/suppliers', { as: 'manager' })
    const row = (await screen.findByText('Sunrise Garments')).closest('tr')
    expect(within(row).getAllByText('unknown')).toHaveLength(2)
    const bulk = screen.getByText('Bulk Mills').closest('tr')
    expect(within(bulk).getByText('7 days')).toBeInTheDocument()
    expect(within(bulk).getByText('₹250.00')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Edit Sunrise Garments' }))
    const dialog = screen.getByRole('dialog')
    await userEvent.type(within(dialog).getByLabelText('Lead time (days)'), '10')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PATCH')).toBe(true))
    expect(calls.find((c) => c.method === 'PATCH').body).toMatchObject({ lead_time_days: 10, order_charge: null })
  })

  it('adds a variant price and a whole-product price to the supplier price list', async () => {
    const V = { id: 11, product_id: 3, sku: 'TSH-BLK-M', barcode: '8900000000017', product_name: 'Crew T-Shirt', size: 'M', color: 'Black', unit: 'pcs', price: '499', avg_cost: '300', stock_qty: '6' }
    const PRICE = { id: 8, lineage_id: 8, supplier_id: 1, product_id: null, variant_id: 11, unit_price: '280.0000', min_order_qty: '12.000', pack_size: '6.000', valid_from: '2026-12-01', valid_until: null, note: '', is_active: true, recorded_at: '2026-12-01T00:00:00Z', superseded_at: null, recorded_by: 2, target_label: 'Crew T-Shirt M · Black (TSH-BLK-M)' }
    const calls = mockApi({ ...me(), 'GET /suppliers': [200, page([SUP])], 'GET /suppliers/1/prices': [200, page([PRICE])], 'POST /suppliers/1/prices': [201, PRICE], [`GET /variants/barcode/${V.barcode}`]: [200, V] })
    renderApp('/suppliers', { as: 'manager' })
    await userEvent.click(await screen.findByRole('button', { name: 'Prices from Sunrise Garments' }))
    const dialog = screen.getByRole('dialog', { name: /Price list/ })
    expect(await within(dialog).findByText('Crew T-Shirt M · Black (TSH-BLK-M)')).toBeInTheDocument()
    expect(within(dialog).getByText(/₹280.00 · min order 12 · pack 6/)).toBeInTheDocument()

    await userEvent.click(within(dialog).getByRole('button', { name: /add price/i }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save price' }))
    expect(within(dialog).getByText('Choose an item.')).toBeInTheDocument()
    await userEvent.type(within(dialog).getByLabelText('Find product variant'), `${V.barcode}{Enter}`)
    expect(await within(dialog).findByText('Crew T-Shirt M · Black (TSH-BLK-M)')).toBeInTheDocument()
    await userEvent.selectOptions(within(dialog).getByLabelText('Price applies to'), 'product')
    expect(within(dialog).getByTestId('price-target')).toHaveTextContent('Crew T-Shirt (whole product)')
    await userEvent.type(within(dialog).getByLabelText('Unit price (₹, excl. GST)'), '275')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save price' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
    expect(calls.find((c) => c.method === 'POST').body).toMatchObject({ product_id: 3, variant_id: null, unit_price: '275', min_order_qty: '1', pack_size: '1' })
  })

  it('lets an admin set the store state', async () => {
    const SETTINGS = { store_name: 'Trendz', address: '', phone: '', gstin: '', invoice_prefix: 'INV', gst_slab_threshold: '2500.00', gst_rate_low: '5.00', gst_rate_high: '18.00', cashier_max_discount_pct: '10.00', return_window_days: 30, default_reorder_level: 5, upi_id: '', state_code: null }
    const calls = mockApi({ ...me('admin'), 'GET /settings': [200, SETTINGS], 'GET /replenishment/states': [200, [{ code: 'KA', name: 'Karnataka' }, { code: 'TN', name: 'Tamil Nadu' }]], 'PUT /settings': (b) => [200, b] })
    renderApp('/settings', { as: 'admin' })
    const sel = await screen.findByLabelText('Store state')
    await waitFor(() => expect(within(sel).getByRole('option', { name: 'Karnataka' })).toBeInTheDocument())
    expect(sel).toHaveValue('')
    await userEvent.selectOptions(sel, 'KA')
    await userEvent.click(screen.getByRole('button', { name: 'Save settings' }))
    await waitFor(() => expect(calls.find((c) => c.method === 'PUT').body).toMatchObject({ state_code: 'KA' }))
  })

  it('keeps store settings (and the store state) admin-only', async () => {
    mockApi({ ...me(), 'GET /dashboard': [200, {}] })
    renderApp('/settings', { as: 'manager' })
    await waitFor(() => expect(screen.queryByLabelText('Store state')).not.toBeInTheDocument())
    expect(screen.queryByRole('link', { name: 'Store settings' })).not.toBeInTheDocument()
  })

  it('lists all four agents on the assistant page', async () => {
    await import('./Assistant.jsx')
    mockApi({
      ...me(),
      'GET /ai/status': [200, { provider: 'none', model: null, mode: 'deterministic', note: '', agents: {}, tools: {}, limits: { daily_requests: 30, daily_tokens: 20000, tokens_per_question: 6000, llm_calls_per_question: 6, tool_calls_per_agent: 4, timeout_seconds: 30, max_question_chars: 500 }, usage_today: { requests: 0, tokens: 0 } }],
      'GET /ai/runs': [200, page([])],
    })
    renderApp('/assistant', { as: 'manager' })
    const list = await screen.findByRole('list', { name: 'Agents' })
    expect(within(list).getAllByRole('listitem').map((li) => li.textContent)).toEqual(['Retail Supervisor Agent', 'Inventory Intelligence Agent', 'Sales Intelligence Agent', 'Stock Replenishment Agent'])
    expect(screen.getByText(/Four agents answer/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'What should I reorder before the next festival?' })).toBeInTheDocument()
  })
})

describe('R5: phone layout and simulated-data banner', () => {
  const phone = (matches) =>
    vi.stubGlobal('matchMedia', (q) => ({ media: q, matches, addEventListener: () => {}, removeEventListener: () => {} }))
  afterEach(() => vi.unstubAllGlobals())

  it('shows recommendation cards with full-width evidence on a phone', async () => {
    phone(false)
    mockApi({ ...me(), ...planRoutes() })
    renderApp('/replenishment', { as: 'manager' })
    const list = await screen.findByRole('list', { name: 'Recommendations' })
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    const card = within(list).getAllByRole('listitem')[0]
    expect(card).toHaveTextContent(/TSH-BLK-M/)
    expect(card).toHaveTextContent(/Order by/)
    await userEvent.click(within(card).getByRole('button', { name: 'Show details for TSH-BLK-M' }))
    const ev = within(card).getByTestId('evidence')
    expect(within(ev).getByText('Why this quantity')).toBeInTheDocument()
    expect(within(ev).getByTestId('supplier-comparison')).toBeInTheDocument()
    expect(within(card).getByRole('button', { name: /approve/i })).toBeInTheDocument()
  })

  it('keeps the table on wide screens', async () => {
    phone(true)
    mockApi({ ...me(), ...planRoutes() })
    renderApp('/replenishment', { as: 'manager' })
    expect(await screen.findByRole('button', { name: 'Show details for TSH-BLK-M' })).toBeInTheDocument()
    expect(screen.getAllByRole('table').length).toBeGreaterThan(0)
    expect(screen.queryByRole('list', { name: 'Recommendations' })).not.toBeInTheDocument()
  })

  const DASH = { 'GET /dashboard': [500, { detail: { code: 'x', message: 'not needed' } }] }
  it.each([
    [{ label: 'simulated', kind: 'default', days: 30, seeded_at: '2026-12-01T00:00:00Z', real_sales: 0 }, /Simulated demo data.*30 days/],
    [{ label: 'mixed', kind: 'extended', days: 400, seeded_at: '2026-12-01T00:00:00Z', real_sales: 3 }, /Mixed data.*3 real sale/],
  ])('labels %o data on every page', async (status, text) => {
    mockApi({ ...me(), ...DASH, 'GET /demo-data': [200, status] })
    renderApp('/', { as: 'manager' })
    expect(await screen.findByTestId('demo-banner')).toHaveTextContent(text)
  })

  it('shows no banner for actual business data', async () => {
    const calls = mockApi({ ...me(), ...DASH, 'GET /demo-data': [200, { label: 'actual', kind: null, days: null, seeded_at: null, real_sales: null }] })
    renderApp('/', { as: 'manager' })
    await waitFor(() => expect(calls.some((c) => c.path === '/demo-data')).toBe(true))
    expect(screen.queryByTestId('demo-banner')).not.toBeInTheDocument()
  })
})
