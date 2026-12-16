import { ArrowLeftRight, Printer, Undo2 } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { Alert, Badge, Button, Card, EmptyState, Input, Modal, PageHeader, Select } from '../components/ui.jsx'
import { DetailSkeleton, TableSkeleton } from '../components/Skeleton.jsx'
import { Pagination, SearchBox, Table, Td, VariantPicker, variantLabel } from '../components/widgets.jsx'
import { api } from '../lib/api.js'
import { useAuth } from '../lib/auth.jsx'
import { formatDateTime, formatINR, formatNumber, toNumber } from '../lib/format.js'
import { qs, useListParams } from '../lib/hooks.js'
import { addToCart, cartRequest, newKey } from '../lib/pos.js'
import { useApi } from '../lib/useApi.js'
import { PaymentPanel, Totals, useQuote } from './POS.jsx'

export const SALE_STATUS = {
  completed: ['Completed', 'green'],
  partially_returned: ['Part returned', 'amber'],
  returned: ['Returned', 'red'],
}
const METHOD_LABEL = { cash: 'Cash', upi: 'UPI', card: 'Card', exchange: 'Exchange credit' }


const SALE_HEAD = ['Invoice', 'Date', { label: 'Customer', className: 'hidden md:table-cell' }, { label: 'Items', right: true }, { label: 'Paid by', className: 'hidden sm:table-cell' }, { label: 'Total', right: true }, 'Status']

export function SaleList() {
  const lp = useListParams()
  const { data, error, loading } = useApi(
    `/sales${qs({ q: lp.get('q'), start: lp.get('start'), end: lp.get('end'), status: lp.get('status'), page: lp.page, page_size: 25 })}`,
  )
  const keep = { q: lp.get('q'), start: lp.get('start'), end: lp.get('end'), status: lp.get('status') }
  return (
    <>
      <PageHeader title="Sales history" subtitle="Bills, invoices, returns and exchanges" actions={<Link to="/pos"><Button>New sale</Button></Link>} />
      <Card>
        <div className="mb-4 flex flex-col gap-2 lg:flex-row lg:items-center">
          <SearchBox value={lp.get('q')} onChange={(q) => lp.set({ ...keep, q })} placeholder="Invoice no., customer phone or name" label="Search sales" />
          <input type="date" aria-label="From date" value={lp.get('start')} onChange={(e) => lp.set({ ...keep, start: e.target.value })} className="rounded-lg border-0 py-2 px-3 text-sm ring-1 ring-field" />
          <input type="date" aria-label="To date" value={lp.get('end')} onChange={(e) => lp.set({ ...keep, end: e.target.value })} className="rounded-lg border-0 py-2 px-3 text-sm ring-1 ring-field" />
          <select aria-label="Status" value={lp.get('status')} onChange={(e) => lp.set({ ...keep, status: e.target.value })} className="rounded-lg border-0 py-2 pl-3 pr-8 text-sm ring-1 ring-field">
            <option value="">All statuses</option>
            {Object.entries(SALE_STATUS).map(([k, [l]]) => <option key={k} value={k}>{l}</option>)}
          </select>
        </div>
        {error ? <Alert>{error}</Alert> : loading ? <TableSkeleton head={SALE_HEAD} /> : (
          <>
            <Table
              head={SALE_HEAD}
              empty={data.items.length === 0 && <EmptyState>No sales found.</EmptyState>}
            >
              {data.items.map((s) => {
                const [label, color] = SALE_STATUS[s.status] ?? [s.status, 'slate']
                return (
                  <tr key={s.id}>
                    <Td><Link to={`/sales/${s.id}`} className="font-medium text-brand-700 hover:underline">{s.invoice_no}</Link></Td>
                    <Td className="whitespace-nowrap text-slate-500">{formatDateTime(s.created_at)}</Td>
                    <Td className="hidden md:table-cell">{s.customer_name ? <>{s.customer_name} <span className="text-slate-500">{s.customer_phone}</span></> : <span className="text-slate-500">Walk-in</span>}</Td>
                    <Td right>{formatNumber(s.item_count)}</Td>
                    <Td className="hidden sm:table-cell">{s.payment_methods.map((m) => METHOD_LABEL[m] ?? m).join(', ')}</Td>
                    <Td right className="font-medium">{formatINR(s.total)}</Td>
                    <Td><Badge color={color}>{label}</Badge></Td>
                  </tr>
                )
              })}
            </Table>
            <Pagination page={data.page} pageSize={data.page_size} total={data.total} onPage={(page) => lp.set({ ...keep, page })} />
          </>
        )}
      </Card>
    </>
  )
}

/** Estimated refund for returning `qty` of a sale item (the server computes the exact figure). */
export function estimateRefund(item, qty) {
  const remaining = toNumber(item.quantity) - toNumber(item.returned_qty)
  if (!(qty > 0) || qty > remaining) return 0
  return Math.round((toNumber(item.net_amount) * qty * 100) / toNumber(item.quantity)) / 100
}

export function validateReturn(sale, qtys, reason) {
  const e = {}
  let any = false
  for (const it of sale.items) {
    const q = qtys[it.id]
    if (q === '' || q === undefined || Number(q) === 0) continue
    any = true
    const remaining = toNumber(it.quantity) - toNumber(it.returned_qty)
    if (!(Number(q) > 0) || Number(q) > remaining) e[it.id] = `0–${formatNumber(remaining)}`
  }
  if (!any) e.items = 'Choose at least one item to return.'
  if (!reason.trim()) e.reason = 'Reason is required.'
  return e
}

function ReturnDialog({ sale, mode, onClose, onDone }) {
  const store = useApi('/pos/store').data
  const [qtys, setQtys] = useState({})
  const [reason, setReason] = useState('')
  const [refundMethod, setRefundMethod] = useState('cash')
  const [reference, setReference] = useState('')
  const [newCart, setNewCart] = useState([])
  const [errors, setErrors] = useState({})
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [key] = useState(newKey)
  const { quote } = useQuote(mode === 'exchange' ? newCart : [], null)

  const items = sale.items.filter((it) => toNumber(it.quantity) > toNumber(it.returned_qty))
  // The server rounds a refund to the rupee (like the bill), so the estimate does too.
  const credit = useMemo(() => Math.round(items.reduce((s, it) => s + estimateRefund(it, Number(qtys[it.id] || 0)), 0)), [items, qtys])
  const returnLines = Object.entries(qtys)
    .filter(([, q]) => Number(q) > 0)
    .map(([id, q]) => ({ sale_item_id: Number(id), quantity: String(q) }))
  const balance = quote ? Number(quote.total) - credit : null

  async function submit(payments = []) {
    const e = validateReturn(sale, qtys, reason)
    if (mode === 'exchange' && newCart.length === 0) e.items = 'Add the replacement items.'
    setErrors(e)
    if (Object.keys(e).length) return
    setBusy(true)
    setError('')
    try {
      if (mode === 'refund') {
        await api(`/sales/${sale.id}/returns`, { method: 'POST', body: { items: returnLines, reason, refund_method: refundMethod, refund_reference: reference } })
        onDone()
      } else {
        const out = await api(`/sales/${sale.id}/exchange`, {
          method: 'POST',
          body: { return_items: returnLines, reason, new_lines: cartRequest(newCart).lines, payments, refund_method: refundMethod, idempotency_key: key },
        })
        onDone(out.sale.id)
      }
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal open title={mode === 'refund' ? `Return items — ${sale.invoice_no}` : `Exchange — ${sale.invoice_no}`} onClose={onClose}>
      <div className="space-y-4">
        <div className="space-y-2">
          <p className="text-sm font-medium text-slate-700">Items to take back</p>
          {items.map((it) => (
            <div key={it.id} className="flex items-center gap-3 text-sm">
              <div className="min-w-0 flex-1">
                <p className="truncate font-medium">{it.name}</p>
                <p className="text-xs text-slate-500">{it.size} · {it.color} · sold {formatNumber(it.quantity)}{toNumber(it.returned_qty) > 0 && `, returned ${formatNumber(it.returned_qty)}`} · {formatINR(it.net_amount)}</p>
              </div>
              <input
                aria-label={`Return quantity ${it.sku}`}
                inputMode="decimal"
                placeholder="0"
                value={qtys[it.id] ?? ''}
                onChange={(e) => setQtys({ ...qtys, [it.id]: e.target.value.replace(/[^0-9.]/g, '') })}
                className={`w-16 rounded-md border-0 py-1 text-center ring-1 ${errors[it.id] ? 'ring-red-600' : 'ring-field'}`}
              />
            </div>
          ))}
          {errors.items && <p className="text-xs text-red-600" role="alert">{errors.items}</p>}
        </div>
        <Input label="Reason" value={reason} error={errors.reason} onChange={(e) => setReason(e.target.value)} placeholder="e.g. Size too small" maxLength={200} />
        <p className="text-sm">Estimated credit: <strong data-testid="return-credit">{formatINR(credit)}</strong> <span className="text-xs text-slate-500">(final amount is calculated by the server)</span></p>

        {mode === 'exchange' && (
          <div className="space-y-2">
            <p className="text-sm font-medium text-slate-700">Replacement items</p>
            <VariantPicker onPick={(v) => setNewCart((c) => addToCart(c, v))} />
            {newCart.map((l, i) => (
              <div key={l.variant_id} className="flex items-center justify-between text-sm">
                <span>{l.name} <span className="text-slate-500">{variantLabel(l)}</span></span>
                <span className="flex items-center gap-2">
                  <input aria-label={`New quantity ${l.sku}`} value={l.quantity} onChange={(e) => setNewCart(newCart.map((x, j) => (j === i ? { ...x, quantity: e.target.value.replace(/[^0-9.]/g, '') } : x)))} className="w-12 rounded-md border-0 py-1 text-center ring-1 ring-field" />
                  {formatINR(l.price)}
                  <button className="text-xs text-red-600" onClick={() => setNewCart(newCart.filter((_, j) => j !== i))}>Remove</button>
                </span>
              </div>
            ))}
            {quote && <Totals quote={quote} />}
            {quote?.errors?.map((e) => <Alert key={e}>{e}</Alert>)}
          </div>
        )}

        {(mode === 'refund' || (balance !== null && balance < 0)) && (
          <div className="grid grid-cols-2 gap-3">
            <Select label="Refund by" value={refundMethod} onChange={(e) => setRefundMethod(e.target.value)} options={[{ value: 'cash', label: 'Cash' }, { value: 'upi', label: 'UPI' }, { value: 'card', label: 'Card reversal' }]} />
            {mode === 'refund' && <Input label="Reference (optional)" value={reference} onChange={(e) => setReference(e.target.value)} maxLength={60} />}
          </div>
        )}
        {mode === 'exchange' && balance !== null && balance < 0 && <p className="text-sm text-emerald-700">Refund to customer (est.): {formatINR(-balance)}</p>}

        {mode === 'exchange' && balance !== null && balance > 0 ? (
          <PaymentPanel due={Math.round(balance * 100) / 100} store={store} note={`Exchange ${sale.invoice_no}`} busy={busy} error={error} submitLabel="Complete exchange" onSubmit={submit} />
        ) : (
          <>
            {error && <Alert>{error}</Alert>}
            <Button className="w-full" loading={busy} disabled={mode === 'exchange' && (!quote || quote.errors.length > 0)} onClick={() => submit([])}>
              {mode === 'refund' ? 'Confirm return and refund' : 'Complete exchange'}
            </Button>
          </>
        )}
      </div>
    </Modal>
  )
}

export function SaleDetail() {
  const { id } = useParams()
  const { user } = useAuth()
  const navigate = useNavigate()
  const { data: s, error, loading, reload } = useApi(`/sales/${id}`)
  const [dialog, setDialog] = useState(null)
  const [notice, setNotice] = useState('')
  if (error) return <Alert>{error}</Alert>
  if (loading && !s) return <DetailSkeleton head={['Item', { label: 'Qty', right: true }, { label: 'Price', right: true }, { label: 'Total', right: true }]} label="Loading sale…" />
  const [label, color] = SALE_STATUS[s.status] ?? [s.status, 'slate']
  const canReturn = user.role !== 'cashier' && s.status !== 'returned'
  return (
    <>
      <PageHeader
        title={s.invoice_no}
        subtitle={`${formatDateTime(s.created_at)} · Cashier ${s.cashier_name}`}
        actions={
          <>
            <Link to={`/sales/${s.id}/invoice`}><Button variant="secondary"><Printer className="size-4" aria-hidden /> Invoice</Button></Link>
            {canReturn && <Button variant="secondary" onClick={() => setDialog('refund')}><Undo2 className="size-4" aria-hidden /> Return</Button>}
            {canReturn && <Button variant="secondary" onClick={() => setDialog('exchange')}><ArrowLeftRight className="size-4" aria-hidden /> Exchange</Button>}
          </>
        }
      />
      {notice && <div className="mb-4"><Alert type="success" onClose={() => setNotice('')}>{notice}</Alert></div>}
      <div className="grid gap-6 lg:grid-cols-3">
        <Card title="Items" className="lg:col-span-2" action={<Badge color={color}>{label}</Badge>}>
          <Table head={['Item', { label: 'Qty', right: true }, { label: 'Price', right: true }, { label: 'Discount', right: true }, { label: 'GST', right: true, className: 'hidden sm:table-cell' }, { label: 'Amount', right: true }]}>
            {s.items.map((it) => (
              <tr key={it.id}>
                <Td>
                  <span className="font-medium">{it.name}</span> <span className="text-slate-500">{it.size} · {it.color}</span>
                  <span className="block font-mono text-xs text-slate-500">{it.sku}</span>
                  {toNumber(it.returned_qty) > 0 && <Badge color="amber">Returned {formatNumber(it.returned_qty)}</Badge>}
                </Td>
                <Td right>{formatNumber(it.quantity)}</Td>
                <Td right>{formatINR(it.unit_price)}</Td>
                <Td right>{toNumber(it.discount) > 0 ? `−${formatINR(it.discount)}` : '—'}</Td>
                <Td right className="hidden sm:table-cell">{formatNumber(it.gst_rate)}%</Td>
                <Td right className="font-medium">{formatINR(it.net_amount)}</Td>
              </tr>
            ))}
          </Table>
        </Card>
        <div className="space-y-6">
          <Card title="Summary">
            <Totals quote={{ ...s, item_count: s.item_count, discount_pct: toNumber(s.subtotal) ? (toNumber(s.discount_total) * 100) / toNumber(s.subtotal) : 0 }} />
            <p className="mt-3 text-sm text-slate-600">Customer: {s.customer_name ? `${s.customer_name} (${s.customer_phone})` : 'Walk-in'}</p>
          </Card>
          <Card title="Payments">
            <ul className="space-y-1 text-sm">
              {s.payments.map((p) => (
                <li key={p.id} className="flex justify-between">
                  <span>{METHOD_LABEL[p.method] ?? p.method}{p.reference && <span className="text-slate-500"> · {p.reference}</span>}</span>
                  <span>{formatINR(p.amount)}</span>
                </li>
              ))}
            </ul>
          </Card>
          {s.returns.length > 0 && (
            <Card title="Returns">
              <ul className="space-y-2 text-sm">
                {s.returns.map((r) => (
                  <li key={r.id}>
                    <div className="flex justify-between font-medium"><span>{r.number}</span><span>−{formatINR(r.refund_total)}</span></div>
                    <p className="text-xs text-slate-500">{formatDateTime(r.created_at)} · {r.reason} · {METHOD_LABEL[r.refund_method] ?? r.refund_method}</p>
                  </li>
                ))}
              </ul>
            </Card>
          )}
        </div>
      </div>
      {dialog && (
        <ReturnDialog
          sale={s}
          mode={dialog}
          onClose={() => setDialog(null)}
          onDone={(newId) => {
            setDialog(null)
            if (newId) navigate(`/sales/${newId}`)
            else {
              setNotice('Return recorded and stock restored.')
              reload()
            }
          }}
        />
      )}
    </>
  )
}
