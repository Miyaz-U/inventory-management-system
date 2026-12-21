import { CheckCircle2, Minus, Plus, Printer, Trash2, UserPlus, X } from 'lucide-react'
import QRCode from 'qrcode'
import { useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { Alert, Badge, Button, Card, Input, Modal, PageHeader, Select } from '../components/ui.jsx'
import { VariantPicker, variantLabel } from '../components/widgets.jsx'
import { api } from '../lib/api.js'
import { useAuth } from '../lib/auth.jsx'
import { formatINR, formatNumber } from '../lib/format.js'
import { useDebounced } from '../lib/hooks.js'
import { addToCart, cartRequest, newKey, paymentSummary, swapVariant, upiLink } from '../lib/pos.js'
import { useApi } from '../lib/useApi.js'

const DISC_TYPES = [
  { value: 'percent', label: '%' },
  { value: 'amount', label: '₹' },
]

/** Loads the quote for the current cart from the server (debounced). */
export function useQuote(cart, billDiscount) {
  const body = useMemo(() => (cart.length ? JSON.stringify(cartRequest(cart, billDiscount)) : ''), [cart, billDiscount])
  const debounced = useDebounced(body, 200)
  const [state, setState] = useState({ quote: null, error: '', loading: false })
  useEffect(() => {
    if (!debounced) return setState({ quote: null, error: '', loading: false })
    const ctrl = new AbortController()
    setState((s) => ({ ...s, loading: true }))
    api('/pos/quote', { method: 'POST', body: JSON.parse(debounced), signal: ctrl.signal })
      .then((quote) => setState({ quote, error: '', loading: false }))
      .catch((e) => e.name !== 'AbortError' && setState({ quote: null, error: e.message, loading: false }))
    return () => ctrl.abort()
  }, [debounced])
  const stale = body !== debounced
  return { ...state, stale }
}

function VariantSwap({ line, onSwap }) {
  const [variants, setVariants] = useState(null)
  const load = () =>
    !variants && api(`/products/${line.product_id}`).then((p) => setVariants(p.variants.filter((v) => v.is_active))).catch(() => setVariants([]))
  return (
    <select
      aria-label={`Size and colour for ${line.sku}`}
      value={line.variant_id}
      onFocus={load}
      onMouseDown={load}
      onChange={(e) => {
        const v = variants.find((x) => x.id === Number(e.target.value))
        if (v) onSwap({ ...v, product_name: line.name })
      }}
      className="rounded-md border-0 py-1 pl-2 pr-7 text-xs ring-1 ring-field focus:ring-2 focus:ring-brand-500"
    >
      {(variants ?? [{ id: line.variant_id, size: line.size, color: line.color, stock_qty: null }]).map((v) => (
        <option key={v.id} value={v.id}>
          {variantLabel(v)}
          {v.stock_qty !== null && v.stock_qty !== undefined ? ` (${formatNumber(v.stock_qty)} in stock)` : ''}
        </option>
      ))}
    </select>
  )
}

function CartTable({ cart, quote, setCart }) {
  const set = (i, patch) => setCart(cart.map((l, j) => (j === i ? { ...l, ...patch } : l)))
  if (!cart.length)
    return <p className="py-14 text-center text-sm text-slate-500">Scan a barcode or search to add items to the bill.</p>
  return (
    <ul className="divide-y divide-slate-100" aria-label="Cart">
      {cart.map((l, i) => {
        const q = quote?.lines?.[i]
        return (
          <li key={`${l.variant_id}-${i}`} className="flex flex-wrap items-center gap-3 py-3" data-testid="cart-line">
            <div className="min-w-0 flex-1">
              <p className="truncate font-medium text-slate-900">{l.name}</p>
              <div className="mt-1 flex flex-wrap items-center gap-2">
                <VariantSwap line={l} onSwap={(v) => setCart(swapVariant(cart, i, v))} />
                <span className="text-xs text-slate-500">{l.sku}</span>
              </div>
            </div>
            <div className="flex items-center gap-1">
              <button aria-label={`Decrease ${l.sku}`} className="rounded p-1 ring-1 ring-slate-300 hover:bg-slate-50" onClick={() => set(i, { quantity: Math.max(1, Number(l.quantity) - 1) })}>
                <Minus className="size-3.5" />
              </button>
              <input
                aria-label={`Quantity ${l.sku}`}
                inputMode="decimal"
                value={l.quantity}
                onChange={(e) => set(i, { quantity: e.target.value.replace(/[^0-9.]/g, '') || '' })}
                onBlur={() => !(Number(l.quantity) > 0) && set(i, { quantity: 1 })}
                className="w-12 rounded-md border-0 py-1 text-center text-sm ring-1 ring-field"
              />
              <button aria-label={`Increase ${l.sku}`} className="rounded p-1 ring-1 ring-slate-300 hover:bg-slate-50" onClick={() => set(i, { quantity: Number(l.quantity) + 1 })}>
                <Plus className="size-3.5" />
              </button>
            </div>
            <div className="flex items-center gap-1">
              <input
                aria-label={`Discount ${l.sku}`}
                placeholder="Disc"
                inputMode="decimal"
                value={l.discount.value}
                onChange={(e) => set(i, { discount: { ...l.discount, value: e.target.value.replace(/[^0-9.]/g, '') } })}
                className="w-16 rounded-md border-0 py-1 text-right text-sm ring-1 ring-field"
              />
              <select
                aria-label={`Discount type ${l.sku}`}
                value={l.discount.type}
                onChange={(e) => set(i, { discount: { ...l.discount, type: e.target.value } })}
                className="rounded-md border-0 py-1 pl-2 pr-6 text-sm ring-1 ring-field"
              >
                {DISC_TYPES.map((d) => <option key={d.value} value={d.value}>{d.label}</option>)}
              </select>
            </div>
            <div className="w-28 text-right">
              <p className="font-semibold text-slate-900">{formatINR(q?.net_amount ?? Number(l.price) * Number(l.quantity))}</p>
              <p className="text-xs text-slate-500">
                {formatINR(l.price)} each{q && Number(q.discount) > 0 ? ` · −${formatINR(q.discount)}` : ''}
              </p>
              {q && <p className="text-xs text-slate-500">GST {formatNumber(q.gst_rate)}%</p>}
            </div>
            <button aria-label={`Remove ${l.sku}`} className="rounded p-1 text-slate-500 hover:bg-red-50 hover:text-red-600" onClick={() => setCart(cart.filter((_, j) => j !== i))}>
              <Trash2 className="size-4" />
            </button>
          </li>
        )
      })}
    </ul>
  )
}

export function CustomerBox({ customer, setCustomer }) {
  const [phone, setPhone] = useState('')
  const [name, setName] = useState('')
  const [mode, setMode] = useState('find') // find | add
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function find(e) {
    e.preventDefault()
    setError('')
    if (!/^[6-9]\d{9}$/.test(phone)) return setError('Enter a 10-digit mobile number.')
    setBusy(true)
    try {
      setCustomer(await api(`/customers/lookup?phone=${phone}`))
    } catch (err) {
      if (err.status === 404) setMode('add')
      else setError(err.message)
    } finally {
      setBusy(false)
    }
  }
  async function add(e) {
    e.preventDefault()
    if (!name.trim()) return setError('Enter the customer name.')
    setBusy(true)
    try {
      setCustomer(await api('/customers', { method: 'POST', body: { phone, name: name.trim() } }))
      setMode('find')
      setName('')
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  if (customer)
    return (
      <div className="flex items-center justify-between rounded-lg bg-brand-50 px-3 py-2 text-sm">
        <span>
          <span className="font-medium text-slate-900">{customer.name}</span> <span className="text-slate-500">{customer.phone}</span>
        </span>
        <button aria-label="Remove customer" onClick={() => { setCustomer(null); setPhone('') }} className="text-slate-500 hover:text-slate-800">
          <X className="size-4" />
        </button>
      </div>
    )
  return (
    <form onSubmit={mode === 'find' ? find : add} className="space-y-2">
      <div className="flex gap-2">
        <input
          aria-label="Customer phone"
          placeholder="Customer mobile (optional)"
          inputMode="numeric"
          value={phone}
          onChange={(e) => { setPhone(e.target.value.replace(/\D/g, '').slice(0, 10)); setMode('find'); setError('') }}
          className="block w-full rounded-lg border-0 py-2 px-3 text-sm ring-1 ring-field focus:ring-2 focus:ring-brand-500"
        />
        {mode === 'find' && <Button variant="secondary" type="submit" loading={busy}>Find</Button>}
      </div>
      {mode === 'add' && (
        <div className="flex gap-2">
          <input
            aria-label="New customer name"
            placeholder="New customer — name"
            value={name}
            autoFocus
            onChange={(e) => setName(e.target.value)}
            className="block w-full rounded-lg border-0 py-2 px-3 text-sm ring-1 ring-field focus:ring-2 focus:ring-brand-500"
          />
          <Button type="submit" variant="secondary" loading={busy}><UserPlus className="size-4" aria-hidden /> Add</Button>
        </div>
      )}
      {error && <p className="text-xs text-red-600" role="alert">{error}</p>}
    </form>
  )
}

export function Totals({ quote }) {
  if (!quote) return null
  const row = (label, v, strong) => (
    <div className={`flex justify-between ${strong ? 'text-lg font-semibold text-slate-900' : 'text-sm text-slate-600'}`}>
      <span>{label}</span>
      <span data-testid={`total-${label}`}>{v}</span>
    </div>
  )
  return (
    <div className="space-y-1">
      {row(`Subtotal (${formatNumber(quote.item_count)} items)`, formatINR(quote.subtotal))}
      {Number(quote.discount_total) > 0 && row(`Discount (${formatNumber(quote.discount_pct)}%)`, `−${formatINR(quote.discount_total)}`)}
      {row('Taxable value', formatINR(quote.taxable_total))}
      {row('CGST + SGST', formatINR(Number(quote.cgst) + Number(quote.sgst)))}
      {Number(quote.round_off) !== 0 && row('Round off', formatINR(quote.round_off))}
      <div className="border-t border-slate-200 pt-2">{row('Total', formatINR(quote.total, { whole: true }), true)}</div>
    </div>
  )
}

function UpiQr({ store, amount, note }) {
  const [src, setSrc] = useState('')
  const link = store?.upi_id && amount > 0 ? upiLink({ upiId: store.upi_id, payee: store.store_name, amount, note }) : ''
  useEffect(() => {
    if (!link) return setSrc('')
    QRCode.toDataURL(link, { margin: 1, width: 180 }).then(setSrc).catch(() => setSrc(''))
  }, [link])
  if (!store?.upi_id) return <p className="text-xs text-slate-500">No UPI ID set in Store settings — ask the customer to pay to the store UPI ID.</p>
  return (
    <div className="flex items-start gap-3">
      {/* always black on white so phones can scan it, in either theme */}
      {src && (
        <span data-theme="light" data-testid="upi-qr" className="shrink-0 rounded bg-white p-1 ring-1 ring-slate-200">
          <img src={src} alt={`UPI QR for ${formatINR(amount)}`} className="size-32" />
        </span>
      )}
      <p className="text-xs text-amber-800">
        <strong>Showing this QR is not payment.</strong> Check that {formatINR(amount)} reached <span className="font-mono">{store.upi_id}</span> in
        the store's UPI app, note the UTR, then tick “Payment received”.
      </p>
    </div>
  )
}

const METHODS = [
  { value: 'cash', label: 'Cash' },
  { value: 'upi', label: 'UPI' },
  { value: 'card', label: 'Card' },
]

/** Collects split payments for `due`. Calls onSubmit(payments) with server-ready rows. */
export function PaymentPanel({ due, store, note, busy, error, onSubmit, submitLabel = 'Complete sale', allowZero = false }) {
  const [rows, setRows] = useState([{ method: 'cash', amount: due > 0 ? String(due) : '', reference: '', confirmed: false }])
  useEffect(() => {
    setRows((r) => (r.length === 1 && !r[0].reference ? [{ ...r[0], amount: due > 0 ? String(due) : '' }] : r))
  }, [due])
  const live = due > 0 ? rows : []
  const sum = paymentSummary(live, due)
  const set = (i, patch) => setRows(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)))
  const remainingFor = (i) => Math.max(0, due - rows.filter((_, j) => j !== i).reduce((s, r) => s + (Number(r.amount) || 0), 0))

  return (
    <div className="space-y-4">
      <div className="rounded-xl bg-ink-900 px-4 py-3 text-chalk">
        <p className="text-xs uppercase tracking-wide text-ink-300">Amount due</p>
        <p className="text-3xl font-semibold" data-testid="amount-due">{formatINR(due, { whole: true })}</p>
      </div>
      {due > 0 &&
        rows.map((r, i) => (
          <div key={i} className="space-y-2 rounded-lg p-3 ring-1 ring-slate-200" data-testid="payment-row">
            <div className="flex items-end gap-2">
              <div className="w-28">
                <Select label="Method" value={r.method} options={METHODS} onChange={(e) => set(i, { method: e.target.value, confirmed: false })} />
              </div>
              <div className="flex-1">
                <Input label="Amount" inputMode="decimal" value={r.amount} onChange={(e) => set(i, { amount: e.target.value.replace(/[^0-9.]/g, '') })} />
              </div>
              {rows.length > 1 && (
                <button aria-label="Remove payment" className="mb-2 rounded p-1 text-slate-500 hover:text-red-600" onClick={() => setRows(rows.filter((_, j) => j !== i))}>
                  <Trash2 className="size-4" />
                </button>
              )}
            </div>
            {r.method !== 'cash' && (
              <Input
                label={r.method === 'upi' ? 'UPI reference / UTR (optional)' : 'Card approval code (optional)'}
                value={r.reference}
                maxLength={60}
                onChange={(e) => set(i, { reference: e.target.value })}
              />
            )}
            {r.method === 'upi' && (
              <>
                <UpiQr store={store} amount={Number(r.amount) || 0} note={note} />
                <label className="flex items-center gap-2 text-sm font-medium text-slate-800">
                  <input type="checkbox" checked={r.confirmed} onChange={(e) => set(i, { confirmed: e.target.checked })} className="size-4 rounded border-field text-brand-600" />
                  Payment received (checked in UPI app)
                </label>
              </>
            )}
          </div>
        ))}
      {due > 0 && (
        <Button variant="secondary" onClick={() => setRows([...rows, { method: 'upi', amount: String(remainingFor(rows.length)), reference: '', confirmed: false }])} disabled={rows.length >= 4}>
          <Plus className="size-4" aria-hidden /> Split payment
        </Button>
      )}
      <div className="space-y-1 text-sm">
        <div className="flex justify-between"><span>Paid</span><span>{formatINR(sum.paid)}</span></div>
        {sum.change > 0 && (
          <div className="flex justify-between text-base font-semibold text-emerald-700"><span>Change to return</span><span data-testid="change-due">{formatINR(sum.change)}</span></div>
        )}
      </div>
      {due > 0 && sum.errors.length > 0 && <p className="text-xs text-amber-700">{sum.errors.join(' ')}</p>}
      {error && <Alert>{error}</Alert>}
      <Button
        className="w-full py-3 text-base"
        loading={busy}
        disabled={due > 0 ? !sum.ok : !allowZero && due < 0}
        onClick={() => onSubmit(live.map((r) => ({ method: r.method, amount: Number(r.amount).toFixed(2), reference: r.reference.trim(), confirmed: r.confirmed })))}
      >
        {submitLabel}
      </Button>
    </div>
  )
}

export default function POS() {
  const { user } = useAuth()
  const store = useApi('/pos/store').data
  const [cart, setCart] = useState([])
  const [billDiscount, setBillDiscount] = useState({ type: 'percent', value: '' })
  const [customer, setCustomer] = useState(null)
  const [paying, setPaying] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [done, setDone] = useState(null)
  const key = useRef(newKey())
  const { quote, error: quoteError, loading, stale } = useQuote(cart, billDiscount)

  // A new key whenever the cart changes; retries of the same cart reuse the key, so a bill is never duplicated.
  useEffect(() => {
    key.current = newKey()
  }, [cart, billDiscount, customer])

  const ready = quote && !stale && !loading && quote.errors.length === 0 && cart.length > 0

  async function checkout(payments) {
    setBusy(true)
    setError('')
    try {
      const sale = await api('/pos/checkout', {
        method: 'POST',
        body: { ...cartRequest(cart, billDiscount), customer_id: customer?.id ?? null, payments, idempotency_key: key.current },
      })
      setDone(sale)
      setPaying(false)
      setCart([])
      setBillDiscount({ type: 'percent', value: '' })
      setCustomer(null)
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div>
      <PageHeader
        title="POS billing"
        subtitle={`Cashier: ${user.full_name}${store?.store_code ? ` · ${store.store_name} (${store.store_code}) · selling from ${store.sales_location_name}` : ''}`}
      />
      {done && (
        <div className="mb-4 flex flex-wrap items-center gap-3 rounded-xl bg-emerald-50 px-4 py-3 text-emerald-800 ring-1 ring-emerald-200" role="status">
          <CheckCircle2 className="size-5" aria-hidden />
          <span className="flex-1">
            Bill <strong data-testid="last-invoice">{done.invoice_no}</strong> saved — {formatINR(done.total, { whole: true })}
            {Number(done.change_due) > 0 && <> · <strong>Change {formatINR(done.change_due)}</strong></>}
          </span>
          <Link to={`/sales/${done.id}/invoice`} className="inline-flex items-center gap-1 rounded-lg bg-white px-3 py-1.5 text-sm font-medium ring-1 ring-emerald-300 hover:bg-emerald-100">
            <Printer className="size-4" aria-hidden /> Print invoice
          </Link>
          <button aria-label="Dismiss" onClick={() => setDone(null)}><X className="size-4" /></button>
        </div>
      )}
      <div className="grid gap-6 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <VariantPicker autoFocus onPick={(v) => { setCart((c) => addToCart(c, v)); setDone(null) }} />
          <div className="mt-2">
            <CartTable cart={cart} quote={stale ? null : quote} setCart={setCart} />
          </div>
        </Card>
        <div className="space-y-4">
          <Card title="Customer">
            <CustomerBox customer={customer} setCustomer={setCustomer} />
          </Card>
          <Card title="Bill">
            <div className="mb-4 flex items-end gap-2">
              <div className="flex-1">
                <Input label="Bill discount" inputMode="decimal" placeholder="0" value={billDiscount.value} onChange={(e) => setBillDiscount({ ...billDiscount, value: e.target.value.replace(/[^0-9.]/g, '') })} />
              </div>
              <div className="w-20">
                <Select label="Type" value={billDiscount.type} options={DISC_TYPES} onChange={(e) => setBillDiscount({ ...billDiscount, type: e.target.value })} />
              </div>
            </div>
            {store && user.role === 'cashier' && (
              <p className="mb-3 text-xs text-slate-500">Cashier discount limit: {formatNumber(store.cashier_max_discount_pct)}% of the bill.</p>
            )}
            {cart.length > 0 && !quote && loading && <p className="text-sm text-slate-500">Calculating…</p>}
            <Totals quote={quote} />
            {quoteError && <Alert>{quoteError}</Alert>}
            {quote?.errors?.length > 0 && (
              <div className="mt-3 space-y-1">
                {quote.errors.map((e) => <Alert key={e}>{e}</Alert>)}
              </div>
            )}
            <div className="mt-4 flex gap-2">
              <Button className="flex-1 py-3 text-base" disabled={!ready} onClick={() => { setError(''); setPaying(true) }}>
                Pay {quote && !stale ? formatINR(quote.total, { whole: true }) : ''}
              </Button>
              {cart.length > 0 && (
                <Button variant="secondary" onClick={() => { setCart([]); setBillDiscount({ type: 'percent', value: '' }) }}>Clear</Button>
              )}
            </div>
            {quote && <p className="mt-2 text-center text-xs text-slate-500"><Badge>Prices include GST</Badge></p>}
          </Card>
        </div>
      </div>
      <Modal open={paying} title="Payment" onClose={() => !busy && setPaying(false)}>
        {quote && <PaymentPanel due={Number(quote.total)} store={store} note="Bill payment" busy={busy} error={error} onSubmit={checkout} />}
      </Modal>
    </div>
  )
}
