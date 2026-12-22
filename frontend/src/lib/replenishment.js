// Shared helpers for the replenishment screens (labels, colours, validation). Figures always come from the API.

export const PRIORITY = {
  critical: ['Critical', 'red'],
  high: ['High', 'amber'],
  medium: ['Medium', 'blue'],
  low: ['Low', 'slate'],
  none: ['None', 'slate'],
}

export const REC_STATUS = {
  open: ['Open', 'slate'],
  approved: ['Approved', 'green'],
  dismissed: ['Dismissed', 'slate'],
  ordered: ['Draft PO created', 'brand'],
}

export const PO_STATUS = {
  draft: ['Draft', 'slate'],
  pending: ['Pending approval', 'amber'],
  approved: ['Approved', 'blue'],
  rejected: ['Rejected', 'red'],
  partially_received: ['Partially received', 'amber'],
  received: ['Received', 'green'],
  cancelled: ['Cancelled', 'slate'],
  closed_short: ['Closed short', 'slate'],
}

/** What kind of information a figure is — shown next to it so nothing is mistaken for something else. */
export const SOURCE = {
  calculated: ['Calculated', 'blue', 'Worked out by the deterministic replenishment calculation'],
  actual: ['Actual history', 'green', 'Recorded sales, stock and purchases'],
  configured: ['Configured assumption', 'amber', 'Entered by a manager (calendar, settings, supplier data)'],
  simulated: ['Simulated', 'red', 'Demo data — not real business history'],
  default: ['Assumed default', 'amber', 'No value recorded; the configured default is used'],
}

export const DATA_LABEL = {
  actual: ['Actual data', 'green', ''],
  simulated: ['Simulated demo data', 'red', 'All sales so far are simulated demo data: figures show how the method works, not real demand.'],
  mixed: ['Mixed demo + real data', 'amber', 'Demo data is mixed with real sales: treat figures with caution.'],
}

export const PRICE_SOURCE = {
  price_list_variant: 'Current price list (variant)',
  price_list_product: 'Current price list (product)',
  purchase_history: 'Historical purchase price (not a quotation)',
}

/** A current quotation: the price comes from a valid price list, not purchase history. */
export const isQuotation = (row) => Boolean(row?.used?.source?.startsWith('price_list'))

/** Minimum order as recorded: a price-list minimum of 1 is the stored default, so it means no minimum. */
export function moqLabel(row) {
  if (!row?.used) return '—'
  if (!isQuotation(row)) return 'Not recorded'
  const m = Number(row.used.min_order_qty)
  return m > 1 ? `Min ${m}` : 'No minimum'
}

export const FESTIVAL_SOURCE = (s = '') => {
  if (s.startsWith('historical evidence')) return 'actual'
  if (s.includes('simulated')) return 'simulated'
  if (s.startsWith('configured')) return 'configured'
  return null
}

export const num = (v) => (v === null || v === undefined || v === '' ? null : Number(v))

export const SETTING_GROUPS = [
  ['Planning periods', [
    ['review_days', 'Demand review period (days)', 'Days of demand each order covers after it arrives'],
    ['safety_days', 'Safety stock (days of demand)', ''],
    ['lookahead_days', 'Look-ahead period (days)', 'How far ahead festivals and stock-outs are checked'],
    ['default_lead_time_days', 'Default supplier lead time (days)', 'Used, and labelled as an assumption, when a supplier has none'],
    ['urgency_high_days', 'High priority if order-by is within (days)', ''],
    ['transfer_days', 'Transfer time between stores (days)', 'An assumption: used for the arrival of transfers from other stores'],
  ]],
  ['Sales rate and trend', [
    ['recent_days', 'Recent window (days)', ''],
    ['long_days', 'Long window (days)', ''],
    ['recent_weight', 'Weight of the recent window (0–1)', 'The long window gets the rest'],
    ['min_history_days', 'Minimum in-stock days for an own rate', 'Fewer: product or category rate, marked weak'],
    ['partial_day_weight', 'Weight of a partly in-stock day (0–1)', ''],
    ['trend_min', 'Trend factor minimum', ''],
    ['trend_max', 'Trend factor maximum', ''],
    ['falling_threshold', 'Falling demand below trend', ''],
    ['dead_stock_days', 'Dead stock after (days without a sale)', ''],
  ]],
  ['Seasonality and festivals', [
    ['seasonal_min', 'Seasonal factor minimum', ''],
    ['seasonal_max', 'Seasonal factor maximum', ''],
    ['seasonal_min_valid_months', 'Valid months needed (of 12)', ''],
    ['seasonal_min_month_days', 'In-stock days for a valid month', ''],
    ['evidence_units', 'Units needed for festival evidence', 'Below this the configured % is used'],
  ]],
  ['Unusual sales days (spikes)', [
    ['spike_mad_k', 'Spread multiplier (k)', ''],
    ['spike_min_multiple', 'Minimum multiple of the median', ''],
    ['spike_min_units', 'Minimum extra units', ''],
    ['spike_persist_days', 'High days that confirm a real change', ''],
    ['spike_persist_window', '… within this many days', ''],
    ['spike_lookback_days', 'Look-back window (days)', ''],
    ['spike_min_lookback_days', 'Minimum look-back (days)', ''],
  ]],
  ['Suppliers, support and checks', [
    ['price_max_age_days', 'Maximum age of a purchase-history price (days)', ''],
    ['min_on_time_orders', 'Completed orders before on-time rate counts', ''],
    ['support_strong_days', 'Strong support: in-stock days', ''],
    ['support_strong_units', 'Strong support: units sold', ''],
    ['support_max_cv', 'Strong support: maximum weekly variation', ''],
    ['backtest_horizon_days', 'Forecast check horizon (days)', ''],
  ]],
]

export function validateSettings(f) {
  const e = {}
  for (const [, fields] of SETTING_GROUPS) {
    for (const [k] of fields) {
      if (f[k] === '' || f[k] === null || f[k] === undefined || Number.isNaN(Number(f[k]))) e[k] = 'Enter a number.'
      else if (Number(f[k]) < 0) e[k] = 'Zero or more.'
    }
  }
  if (!e.trend_min && !e.trend_max && Number(f.trend_min) >= Number(f.trend_max)) e.trend_max = 'Must be above the minimum.'
  if (!e.seasonal_min && !e.seasonal_max && Number(f.seasonal_min) >= Number(f.seasonal_max)) e.seasonal_max = 'Must be above the minimum.'
  if (!e.recent_days && !e.long_days && Number(f.recent_days) >= Number(f.long_days)) e.long_days = 'Must be longer than the recent window.'
  return e
}

export function validateFestival(f) {
  const e = {}
  if (!f.name.trim()) e.name = 'Name is required.'
  if (!f.start_date) e.start_date = 'Start date is required.'
  if (!f.end_date) e.end_date = 'End date is required.'
  else if (f.start_date && f.end_date < f.start_date) e.end_date = 'Ends before it starts.'
  if (f.expected_change_pct !== '') {
    const n = Number(f.expected_change_pct)
    if (Number.isNaN(n) || n < -90 || n > 500) e.expected_change_pct = 'Between −90 and 500.'
  }
  if (!/^\d+$/.test(String(f.prep_days))) e.prep_days = 'Whole number of days.'
  return e
}

export function validatePrice(f) {
  const e = {}
  if (!f.target) e.target = 'Choose an item.'
  if (f.unit_price === '' || !(Number(f.unit_price) >= 0)) e.unit_price = 'Enter a price.'
  if (!(Number(f.min_order_qty) > 0)) e.min_order_qty = 'More than zero.'
  if (!(Number(f.pack_size) > 0)) e.pack_size = 'More than zero.'
  if (!f.valid_from) e.valid_from = 'Required.'
  if (f.valid_until && f.valid_from && f.valid_until < f.valid_from) e.valid_until = 'Ends before it starts.'
  return e
}

export function validateReceipt(f, lines) {
  if (!f.delivery_reference.trim()) return 'Enter the delivery reference (delivery note / challan number).'
  if (!f.received_date) return 'Enter the received date.'
  const sent = lines.filter((l) => Number(l.quantity) > 0)
  if (!sent.length) return 'Enter a received quantity for at least one item.'
  for (const l of sent) if (Number(l.quantity) > Number(l.remaining)) return `${l.sku}: more than the ${Number(l.remaining)} still due.`
  return ''
}
