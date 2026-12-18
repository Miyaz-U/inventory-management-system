import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { formatValue, ToolData } from './Assistant.jsx'

// Shape of the backend supplier_options tool output (backend/app/ai/replenishment_tools.py).
const SUPPLIERS = {
  sku: 'TSH100-BLA-S',
  required_date: '2026-12-26',
  stock_out_date: '2026-12-26',
  recommended_qty: '4',
  order_needed: true,
  suppliers: [
    { supplier: 'Old Purchase Ltd', eligible: false, exclusion_reasons: ['purchase history from 2026-05-01 is 230 days old (max 180)'] },
    {
      supplier: 'ABC Fashion Traders', eligible: true, exclusion_reasons: [], unit_price: '310', price_source: 'price_list_variant',
      price_date: '2026-12-16', price_type: 'current price list',
      price_list_price: { unit_price: '310', source: 'price_list_variant', date: '2026-12-16' },
      purchase_history_price: { unit_price: '300', source: 'purchase_history', date: '2026-12-14' },
      lead_time_days: 14, lead_time_source: 'default', lead_time_note: 'assumed (configured default)', arrival_date: '2026-12-31',
      feasibility: "can't meet date", quantity: '4', min_order_qty: '50', moq_source: 'price list',
      moq: { min_order_qty: '50', adjusted_qty: '50', extra_units: '46', extra_cost: '14260', decision: 'needs manager decision' },
      on_time: 'insufficient evidence (n=0)',
    },
    {
      supplier: 'Sunrise Garments Pvt Ltd', eligible: true, exclusion_reasons: [], unit_price: '280', price_source: 'purchase_history',
      price_date: '2026-11-17', price_type: 'historical purchase price (not a current quotation)', price_list_price: null,
      purchase_history_price: { unit_price: '280', source: 'purchase_history', date: '2026-11-17' },
      lead_time_days: 7, lead_time_source: 'supplier', lead_time_note: 'recorded', arrival_date: '2026-12-24',
      feasibility: 'can meet date', quantity: '4', min_order_qty: null, moq_source: 'none recorded (purchase history)', moq: null,
      order_charge: '150', goods_cost: '1120', total_cost: '1270',
      on_time: '3 of 4',
    },
  ],
  // Only a current quotation (price list) backs a recommendation: ABC's, although it arrives late.
  recommended: 'ABC Fashion Traders', recommendation_basis: 'lowest current quotation (price list); none can meet the required date',
  lowest_price: 'Sunrise Garments Pvt Ltd', lowest_current_quotation: 'ABC Fashion Traders', lowest_feasible: 'Sunrise Garments Pvt Ltd',
  arrives_late: true, tie_notes: [], total_cost_note: 'total cost not comparable – order charge missing for ABC Fashion Traders',
  no_supplier_reason: null,
}

const cells = (row) => within(row).getAllByRole('cell').map((c) => c.textContent)

describe('formatValue', () => {
  it('never prints raw objects, null or undefined', () => {
    expect(formatValue(null)).toBe('—')
    expect(formatValue(undefined)).toBe('—')
    expect(formatValue(true)).toBe('Yes')
    expect(formatValue(['a', 'b'])).toBe('a; b')
    expect(formatValue([])).toBe('—')
    expect(formatValue({ unit_price: '300', source: 'purchase_history', note: null })).toBe('Unit price: 300 · Source: purchase_history')
    expect(formatValue({ a: { b: 1 } })).toBe('A: B: 1')
  })
})

describe('supplier comparison table', () => {
  it('shows every supplier with labelled price type, MOQ, lead time, feasibility and exclusions', () => {
    const { container } = render(<ToolData name="supplier_options" data={SUPPLIERS} />)
    expect(container.textContent).not.toMatch(/\[object Object\]|null|undefined/)
    const table = screen.getByRole('table', { name: 'Supplier comparison' })
    const rows = within(table).getAllByRole('row').slice(1)
    expect(rows).toHaveLength(3)

    const [old, abc, sunrise] = rows
    expect(within(old).getByRole('rowheader')).toHaveTextContent('Old Purchase Ltd')
    expect(cells(old)).toEqual(['No', '—', '—', '—', '—', '—', '—', '—', '—', '—', '—', '—',
      'purchase history from 2026-05-01 is 230 days old (max 180)'])

    expect(within(abc).getByRole('rowheader')).toHaveTextContent('ABC Fashion Traders')
    const a = cells(abc)
    expect(a[0]).toBe('Yes')
    expect(a[1]).toMatch(/310/)
    expect(a[2]).toBe('Current price list')
    expect(a[3]).toBe('2026-12-16')
    expect(a[4]).toBe("₹300.00 (historical purchase, 2026-12-14)")
    expect(a[5]).toMatch(/^Min 50: order 50 \(\+46 units/)
    expect(a[6]).toBe('Not recorded') // order charge: never invented
    expect(a[7]).toBe('—') // no comparable total without a recorded order charge
    expect(a[8]).toBe('14 days (assumed default)')
    expect(a[10]).toBe("Can't meet date")

    const s = cells(sunrise)
    expect(s[2]).toBe('Historical purchase price (not a quotation)')
    expect(s[4]).toBe('—')
    expect(s[5]).toBe('Not recorded')
    expect(s[6]).toBe('₹150.00')
    expect(s[7]).toBe('₹1,270.00 (historical)')
    expect(s[8]).toBe('7 days (recorded)')
    expect(s[10]).toBe('Can meet date')
    expect(s[11]).toBe('3 of 4')

    expect(screen.getByText('Lowest price').nextSibling).toHaveTextContent('Sunrise Garments Pvt Ltd')
    expect(screen.getByText('Order needed').nextSibling).toHaveTextContent('Yes')
    expect(screen.getByText(/order charge missing for ABC Fashion Traders/)).toBeInTheDocument()
  })

  it('shows a price-list minimum of 1 as no minimum, not a recorded minimum order', () => {
    const abc = { ...SUPPLIERS.suppliers[1], min_order_qty: '1', moq_source: 'no minimum (price list minimum 1)', moq: null,
      order_charge: '200', goods_cost: '1240', total_cost: '1440' }
    render(<ToolData name="supplier_options" data={{ ...SUPPLIERS, suppliers: [abc] }} />)
    const c = cells(within(screen.getByRole('table', { name: 'Supplier comparison' })).getAllByRole('row')[1])
    expect(c[5]).toBe('No minimum (price list minimum 1)')
    expect(c[6]).toBe('₹200.00')
    expect(c[7]).toBe('₹1,440.00')
  })

  it('states when no supplier has price information', () => {
    render(<ToolData name="supplier_options" data={{ ...SUPPLIERS, suppliers: [], recommended: null, lowest_price: null,
      lowest_feasible: null, total_cost_note: null, no_supplier_reason: 'No supplier can be recommended: no price information for this item' }} />)
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    expect(screen.getByText('No supplier has price information for this SKU.')).toBeInTheDocument()
    expect(screen.getByText(/no price information for this item/)).toBeInTheDocument()
    expect(screen.getByText('Recommended supplier').nextSibling).toHaveTextContent(/^None$/)
  })

  it('names a recommended supplier only when a current quotation backs it, and labels a historical lowest price', () => {
    render(<ToolData name="supplier_options" data={SUPPLIERS} />)
    expect(screen.getByText('Recommended supplier').nextSibling).toHaveTextContent(
      'ABC Fashion Traders (lowest current quotation (price list); none can meet the required date)')
    expect(screen.getByText('Lowest price').nextSibling).toHaveTextContent(
      'Sunrise Garments Pvt Ltd (historical purchase price, reference only)')
    expect(screen.getByText('Lowest current quotation').nextSibling).toHaveTextContent('ABC Fashion Traders')
  })

  it('shows no recommended supplier when only historical prices exist', () => {
    const historical = SUPPLIERS.suppliers.map((r) => (r.supplier === 'ABC Fashion Traders'
      ? { ...r, unit_price: '300', price_source: 'purchase_history', price_type: 'historical purchase price (not a current quotation)',
        price_list_price: null, min_order_qty: null, moq_source: 'none recorded (purchase history)', moq: null }
      : r))
    render(<ToolData name="supplier_options" data={{ ...SUPPLIERS, suppliers: historical, recommended: null,
      recommendation_basis: null, lowest_current_quotation: null, arrives_late: false,
      no_supplier_reason: 'No supplier can be recommended based on current pricing: historical supplier information is available for ABC Fashion Traders, Sunrise Garments Pvt Ltd, but current quotation data is missing' }} />)
    const rec = screen.getByText('Recommended supplier').nextSibling
    expect(rec).toHaveTextContent(/^None: no current quotation$/)
    expect(rec).not.toHaveTextContent(/ABC|Sunrise/)
    expect(screen.getByText('Lowest current quotation').nextSibling).toHaveTextContent(/^None$/)
    expect(screen.getByText('Lowest price').nextSibling).toHaveTextContent('(historical purchase price, reference only)')
    expect(screen.getByText(/current quotation data is missing/)).toBeInTheDocument()
    const abc = within(screen.getByRole('table', { name: 'Supplier comparison' })).getAllByRole('row')[2]
    expect(cells(abc)[2]).toBe('Historical purchase price (not a quotation)')
    expect(cells(abc)[5]).toBe('Not recorded')
    expect(cells(abc)[6]).toBe('Not recorded') // order charge
    expect(cells(abc)[8]).toBe('14 days (assumed default)')
  })
})

describe('generic tool tables', () => {
  it('aligns cells by column when rows have different keys, and formats nested values', () => {
    const data = {
      days: 30,
      note: null,
      settings: { review_days: 14, extra: null, nested: { a: 1 } },
      tie_notes: ['first note', 'second note'],
      rows: [{ sku: 'A-B-C', qty: '1' }, { sku: 'D-E-F', qty: '2', detail: { price: '10' }, tags: ['x', 'y'] }],
    }
    const { container } = render(<ToolData name="some_tool" data={data} />)
    expect(container.textContent).not.toMatch(/\[object Object\]|null|undefined/)
    expect(screen.getByText(/Settings: Review days: 14 · Nested: A: 1/)).toBeInTheDocument()
    expect(screen.getByText('Tie notes: first note; second note')).toBeInTheDocument()
    const table = screen.getByRole('table')
    expect(within(table).getAllByRole('columnheader').map((h) => h.textContent)).toEqual(['Sku', 'Qty', 'Detail', 'Tags'])
    const [, first, second] = within(table).getAllByRole('row')
    expect(cells(first)).toEqual(['A-B-C', '1', '—', '—'])
    expect(cells(second)).toEqual(['D-E-F', '2', 'Price: 10', 'x; y'])
  })
})
