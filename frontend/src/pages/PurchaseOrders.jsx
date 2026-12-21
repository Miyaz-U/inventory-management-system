import { Plus, Trash2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom'
import { Alert, Badge, Button, Card, EmptyState, Input, Modal, PageHeader, Select } from '../components/ui.jsx'
import { DetailSkeleton, FormSkeleton, TableSkeleton } from '../components/Skeleton.jsx'
import { Pagination, Table, Td, VariantPicker, variantLabel } from '../components/widgets.jsx'
import { api } from '../lib/api.js'
import { formatDate, formatDateTime, formatINR, formatNumber, toNumber } from '../lib/format.js'
import { qs, useListParams } from '../lib/hooks.js'
import { PO_STATUS, validateReceipt } from '../lib/replenishment.js'
import { useApi } from '../lib/useApi.js'
import { ReceivingLocationSelect } from '../lib/store.jsx'

const today = () => new Date().toLocaleDateString('en-CA', { timeZone: 'Asia/Kolkata' })
const day = (iso) => (iso ? formatDate(iso, { dateStyle: 'medium' }) : '—')
const qty = (v) => formatNumber(Number(Number(v ?? 0).toFixed(3)))

export function POStatusBadge({ status }) {
  const [label, color] = PO_STATUS[status] ?? [status, 'slate']
  return <Badge color={color}>{label}</Badge>
}

/** Purchase orders list — shown in the Purchase orders tab of the Purchases page. */

const PO_HEAD = ['Number', 'Supplier', 'Status', { label: 'Expected', className: 'hidden md:table-cell' }, { label: 'Items', right: true }, { label: 'Total', right: true }]

export function POList() {
  const lp = useListParams()
  const status = lp.get('status')
  const { data, error, loading } = useApi(`/purchase-orders${qs({ status, page: lp.page, page_size: 25 })}`)
  return (
    <Card>
      <p className="mb-3 text-sm text-slate-500">
        Orders placed with suppliers. Only <strong>approved</strong> or <strong>partially received</strong> orders count as incoming stock in replenishment plans, and stock changes only when goods are received.
      </p>
      <div className="mb-4 w-56">
        <Select
          label="Status"
          value={status}
          onChange={(e) => lp.set({ status: e.target.value })}
          options={[{ value: '', label: 'All statuses' }, ...Object.entries(PO_STATUS).map(([k, [l]]) => ({ value: k, label: l }))]}
        />
      </div>
      {error ? (
        <Alert>{error}</Alert>
      ) : loading ? (
        <TableSkeleton head={PO_HEAD} />
      ) : (
        <>
          <Table
            head={PO_HEAD}
            empty={data.items.length === 0 && <EmptyState>No purchase orders{status ? ' with this status' : ''}.</EmptyState>}
          >
            {data.items.map((p) => (
              <tr key={p.id} className="hover:bg-slate-50">
                <Td>
                  <Link className="font-medium hover:text-brand-600" to={`/purchases/orders/${p.id}`}>
                    {p.number}
                  </Link>
                  <div className="text-xs text-slate-500">{formatDateTime(p.created_at)}</div>
                </Td>
                <Td>{p.supplier_name}</Td>
                <Td>
                  <POStatusBadge status={p.status} />
                </Td>
                <Td className="hidden md:table-cell">{day(p.expected_date)}</Td>
                <Td right>{p.item_count}</Td>
                <Td right className="font-medium">
                  {formatINR(p.total)}
                </Td>
              </tr>
            ))}
          </Table>
          <Pagination page={data.page} pageSize={data.page_size} total={data.total} onPage={(page) => lp.set({ page, status })} />
        </>
      )}
    </Card>
  )
}

export function validatePO(f, lines) {
  if (!f.supplier_id) return 'Choose a supplier.'
  if (!lines.length) return 'Add at least one item.'
  for (const l of lines) {
    const q = Number(l.quantity)
    if (!(q > 0)) return `${l.sku}: quantity must be more than zero.`
    if (l.unit !== 'm' && !Number.isInteger(q)) return `${l.sku}: whole numbers only.`
    if (l.unit_cost === '' || !(Number(l.unit_cost) >= 0)) return `${l.sku}: enter a unit cost.`
  }
  if (f.order_charge !== undefined && f.order_charge !== '' && !(Number(f.order_charge) >= 0)) return 'Order charge cannot be negative.'
  return ''
}

/** Create a purchase order, or edit one that is still a draft. */
export function POForm() {
  const { id } = useParams()
  const navigate = useNavigate()
  const suppliers = useApi('/suppliers?active=true&page_size=200')
  const [f, setF] = useState({ supplier_id: '', expected_date: '', notes: '', order_charge: '' })
  const [lines, setLines] = useState([])
  const [locationId, setLocationId] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [loaded, setLoaded] = useState(!id)

  useEffect(() => {
    if (!id) return
    api(`/purchase-orders/${id}`)
      .then((po) => {
        if (po.status !== 'draft') return navigate(`/purchases/orders/${id}`, { replace: true })
        setF({ supplier_id: String(po.supplier_id), expected_date: po.expected_date ?? '', notes: po.notes, order_charge: String(Number(po.order_charge ?? 0)) })
        setLocationId(po.location_id ?? null)
        setLines(po.items.map((i) => ({ variant_id: i.variant_id, sku: i.sku, name: i.product_name, label: `${i.size} · ${i.color}`, unit: 'pcs', quantity: String(Number(i.quantity)), unit_cost: String(Number(i.unit_cost)) })))
        setLoaded(true)
      })
      .catch((e) => {
        setError(e.message)
        setLoaded(true)
      })
  }, [id, navigate])

  const add = (v) =>
    setLines((ls) =>
      ls.some((l) => l.variant_id === v.id)
        ? ls.map((l) => (l.variant_id === v.id ? { ...l, quantity: String(Number(l.quantity || 0) + 1) } : l))
        : [...ls, { variant_id: v.id, sku: v.sku, name: v.product_name, label: variantLabel(v), unit: v.unit, quantity: '1', unit_cost: String(toNumber(v.avg_cost) || '') }],
    )
  const update = (vid, k, val) => setLines((ls) => ls.map((l) => (l.variant_id === vid ? { ...l, [k]: val } : l)))
  const goods = lines.reduce((s, l) => s + toNumber(l.quantity) * toNumber(l.unit_cost), 0)
  const total = goods + toNumber(f.order_charge)
  // Choosing a supplier fills in its recorded per-order charge (still editable); blank means no charge.
  const chooseSupplier = (sid) => {
    const sup = (suppliers.data?.items ?? []).find((x) => String(x.id) === sid)
    const charge = sup?.order_charge !== null && sup?.order_charge !== undefined ? String(Number(sup.order_charge)) : ''
    setF((x) => ({ ...x, supplier_id: sid, order_charge: charge }))
  }

  async function submit(e) {
    e.preventDefault()
    const v = validatePO(f, lines)
    if (v) return setError(v)
    setBusy(true)
    setError('')
    const body = {
      supplier_id: Number(f.supplier_id),
      expected_date: f.expected_date || null,
      notes: f.notes,
      order_charge: f.order_charge === '' ? '0' : String(f.order_charge),
      ...(locationId ? { location_id: locationId } : {}),
      items: lines.map((l) => ({ variant_id: l.variant_id, quantity: String(l.quantity), unit_cost: String(l.unit_cost) })),
    }
    try {
      const po = await api(id ? `/purchase-orders/${id}` : '/purchase-orders', { method: id ? 'PUT' : 'POST', body })
      navigate(`/purchases/orders/${po.id}`, { state: { notice: `Purchase order ${po.number} saved as a draft. Submit it for approval when ready.` } })
    } catch (err) {
      setError(err.message)
      setBusy(false)
    }
  }

  if (!loaded) return <FormSkeleton title="Order details" label="Loading purchase order…" />
  const supplierOpts = [{ value: '', label: suppliers.loading ? 'Loading…' : 'Choose supplier' }, ...(suppliers.data?.items ?? []).map((s) => ({ value: String(s.id), label: s.name }))]
  return (
    <form onSubmit={submit} noValidate>
      <PageHeader
        title={id ? 'Edit purchase order' : 'New purchase order'}
        subtitle="Saved as a draft. Nothing counts as incoming stock until the order is approved."
        actions={
          <>
            <Button type="button" variant="secondary" onClick={() => navigate(id ? `/purchases/orders/${id}` : '/purchases?tab=orders')}>
              Cancel
            </Button>
            <Button type="submit" loading={busy}>
              Save draft
            </Button>
          </>
        }
      />
      {error && (
        <div className="mb-4">
          <Alert>{error}</Alert>
        </div>
      )}
      <Card title="Order" className="mb-6">
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <Select label="Supplier" value={f.supplier_id} options={supplierOpts} onChange={(e) => chooseSupplier(e.target.value)} />
          <Input label="Expected delivery" type="date" value={f.expected_date} onChange={(e) => setF({ ...f, expected_date: e.target.value })} hint="Blank: worked out from the supplier lead time on approval" />
          <Input label="Notes" value={f.notes} maxLength={300} onChange={(e) => setF({ ...f, notes: e.target.value })} />
          <Input label="Order charge (₹)" type="number" min="0" step="0.01" value={f.order_charge} onChange={(e) => setF({ ...f, order_charge: e.target.value })} hint="Supplier's delivery/handling charge for the whole order; billed with the first delivery" />
          <ReceivingLocationSelect value={locationId} onChange={setLocationId} />
        </div>
      </Card>
      <Card title="Items">
        <div className="mb-4">
          <VariantPicker onPick={add} />
        </div>
        <Table head={['Item', { label: 'Quantity', right: true }, { label: 'Unit cost (₹)', right: true }, { label: 'Line total', right: true }, '']} empty={!lines.length && <EmptyState>Scan or search to add items.</EmptyState>}>
          {lines.map((l) => (
            <tr key={l.variant_id}>
              <Td>
                <span className="font-medium">{l.name}</span> <span className="text-slate-500">{l.label}</span>
                <span className="block font-mono text-xs text-slate-500">{l.sku}</span>
              </Td>
              <Td right>
                <input aria-label={`Quantity ${l.sku}`} type="number" min="0" value={l.quantity} onChange={(e) => update(l.variant_id, 'quantity', e.target.value)} className="w-20 rounded-lg border-0 px-2 py-1 text-right ring-1 ring-field" />
              </Td>
              <Td right>
                <input aria-label={`Unit cost ${l.sku}`} type="number" min="0" step="0.01" value={l.unit_cost} onChange={(e) => update(l.variant_id, 'unit_cost', e.target.value)} className="w-28 rounded-lg border-0 px-2 py-1 text-right ring-1 ring-field" />
              </Td>
              <Td right>{formatINR(toNumber(l.quantity) * toNumber(l.unit_cost))}</Td>
              <Td right>
                <button type="button" aria-label={`Remove ${l.sku}`} onClick={() => setLines(lines.filter((x) => x !== l))} className="p-1 text-slate-500 hover:text-red-600">
                  <Trash2 className="size-4" />
                </button>
              </Td>
            </tr>
          ))}
        </Table>
        <div className="mt-4 flex justify-end border-t border-slate-100 pt-4 text-sm font-semibold" data-testid="po-total">
          {toNumber(f.order_charge) > 0 && <span className="mr-4 font-normal text-slate-500">Goods {formatINR(goods)} + order charge {formatINR(toNumber(f.order_charge))}</span>}
          Total {formatINR(total)}
        </div>
      </Card>
    </form>
  )
}

/** One purchase order: status actions, receiving with a delivery reference, close short, receipts. */
export function PODetail() {
  const { id } = useParams()
  const location = useLocation()
  const navigate = useNavigate()
  const { data: po, error, loading, reload } = useApi(`/purchase-orders/${id}`)
  const [notice, setNotice] = useState(location.state?.notice ?? '')
  const [actionError, setActionError] = useState('')
  const [busy, setBusy] = useState(false)
  const [dialog, setDialog] = useState(null)

  if (loading && !po) return <DetailSkeleton head={['SKU', { label: 'Ordered', right: true }, { label: 'Received', right: true }, { label: 'Remaining', right: true }]} label="Loading purchase order…" />
  if (error) return <Alert>{error}</Alert>

  const act = async (path, body, message) => {
    setBusy(true)
    setActionError('')
    try {
      await api(`/purchase-orders/${id}/${path}`, { method: 'POST', body })
      setDialog(null)
      setNotice(message)
      await reload()
    } catch (e) {
      setActionError(e.message)
    } finally {
      setBusy(false)
    }
  }
  const s = po.status
  const canReceive = s === 'approved' || s === 'partially_received'

  return (
    <>
      <PageHeader
        title={`Purchase order ${po.number}`}
        subtitle={`${po.supplier_name} · created ${formatDateTime(po.created_at)}`}
        actions={
          <Button variant="secondary" onClick={() => navigate('/purchases?tab=orders')}>
            All orders
          </Button>
        }
      />
      <div className="space-y-4">
        {notice && (
          <Alert type="success" onClose={() => setNotice('')}>
            {notice}
          </Alert>
        )}
        {actionError && <Alert onClose={() => setActionError('')}>{actionError}</Alert>}
        <Card>
          <div className="flex flex-wrap items-start justify-between gap-4">
            <dl className="grid grid-cols-2 gap-x-6 gap-y-2 text-sm sm:grid-cols-4">
              <div>
                <dt className="text-slate-500">Status</dt>
                <dd>
                  <POStatusBadge status={s} />
                </dd>
              </div>
              <div>
                <dt className="text-slate-500">Expected</dt>
                <dd>
                  {day(po.expected_date)}
                  {po.expected_date_source && <span className="block text-xs text-slate-500">{po.expected_date_source}</span>}
                </dd>
              </div>
              {po.location_code && (
                <div>
                  <dt className="text-slate-500">Receive into</dt>
                  <dd>{po.location_code}</dd>
                </div>
              )}
              <div>
                <dt className="text-slate-500">Order charge</dt>
                <dd data-testid="po-order-charge">{formatINR(po.order_charge ?? 0)}</dd>
              </div>
              <div>
                <dt className="text-slate-500">Total</dt>
                <dd className="font-semibold">{formatINR(po.total)}</dd>
              </div>
              <div>
                <dt className="text-slate-500">Approved</dt>
                <dd>{po.approved_at ? formatDateTime(po.approved_at) : '—'}</dd>
              </div>
            </dl>
            <div className="flex flex-wrap gap-2">
              {s === 'draft' && (
                <>
                  <Button variant="secondary" onClick={() => navigate(`/purchases/orders/${id}/edit`)}>
                    Edit
                  </Button>
                  <Button onClick={() => act('submit', undefined, 'Submitted for approval.')} loading={busy}>
                    Submit for approval
                  </Button>
                </>
              )}
              {s === 'pending' && (
                <>
                  <Button onClick={() => act('approve', {}, 'Approved: the remaining quantities now count as incoming stock.')} loading={busy}>
                    Approve
                  </Button>
                  <Button variant="secondary" onClick={() => setDialog('reject')}>
                    Reject…
                  </Button>
                </>
              )}
              {canReceive && <Button onClick={() => setDialog('receive')}>Receive goods…</Button>}
              {s === 'partially_received' && (
                <Button variant="secondary" onClick={() => setDialog('close')}>
                  Close short…
                </Button>
              )}
              {['draft', 'pending', 'approved'].includes(s) && (
                <Button variant="ghost" onClick={() => setDialog('cancel')}>
                  Cancel order…
                </Button>
              )}
            </div>
          </div>
          {po.status_reason && <p className="mt-3 text-sm text-slate-600">Reason: {po.status_reason}</p>}
          {po.notes && <p className="mt-1 text-sm text-slate-500">Notes: {po.notes}</p>}
        </Card>
        <Card title="Items">
          <Table head={['Item', { label: 'Ordered', right: true }, { label: 'Received', right: true }, { label: 'Closed short', right: true, className: 'hidden sm:table-cell' }, { label: 'Still due', right: true }, { label: 'Unit cost', right: true, className: 'hidden md:table-cell' }, { label: 'Line total', right: true, className: 'hidden md:table-cell' }]}>
            {po.items.map((i) => (
              <tr key={i.id}>
                <Td>
                  <span className="font-medium">{i.product_name}</span> <span className="text-slate-500">{i.size} · {i.color}</span>
                  <span className="block font-mono text-xs text-slate-500">{i.sku}</span>
                  <span className="block text-xs text-slate-500 md:hidden">
                    {formatINR(i.unit_cost)} each{toNumber(i.short_closed_qty) > 0 ? ` · closed short ${qty(i.short_closed_qty)}` : ''}
                  </span>
                </Td>
                <Td right>{qty(i.quantity)}</Td>
                <Td right>{qty(i.received_qty)}</Td>
                <Td right className="hidden sm:table-cell">{qty(i.short_closed_qty)}</Td>
                <Td right className="font-medium">
                  {qty(i.remaining_qty)}
                </Td>
                <Td right className="hidden md:table-cell">{formatINR(i.unit_cost)}</Td>
                <Td right className="hidden md:table-cell">{formatINR(i.line_total)}</Td>
              </tr>
            ))}
          </Table>
        </Card>
        <Card title="Deliveries received">
          {po.receipts.length === 0 ? (
            <EmptyState>Nothing received yet.</EmptyState>
          ) : (
            <Table head={['Delivery reference', 'Received', 'Purchase record', { label: 'Units', right: true }]}>
              {po.receipts.map((r) => (
                <tr key={r.id}>
                  <Td className="font-mono text-xs">{r.delivery_reference}</Td>
                  <Td>{day(r.received_date)}</Td>
                  <Td>
                    <Link className="hover:text-brand-600" to={`/purchases/${r.purchase_id}`}>
                      {r.purchase_number}
                    </Link>
                  </Td>
                  <Td right>{qty(r.lines.reduce((t, l) => t + toNumber(l.quantity), 0))}</Td>
                </tr>
              ))}
            </Table>
          )}
        </Card>
      </div>
      <ReasonDialog open={dialog === 'reject'} title="Reject purchase order" label="Reason" required busy={busy} onClose={() => setDialog(null)} onSubmit={(reason) => act('reject', { reason }, 'Purchase order rejected.')} />
      <ReasonDialog open={dialog === 'cancel'} title="Cancel purchase order" label="Reason (optional)" busy={busy} onClose={() => setDialog(null)} onSubmit={(reason) => act('cancel', { reason }, 'Purchase order cancelled.')} />
      <ReasonDialog
        open={dialog === 'close'}
        title="Close short"
        label="Reason"
        required
        busy={busy}
        note={`The undelivered remainder (${qty(po.items.reduce((t, i) => t + toNumber(i.remaining_qty), 0))} units) is written off permanently and no longer counts as incoming stock. Received goods and stock are kept.`}
        onClose={() => setDialog(null)}
        onSubmit={(reason) => act('close-short', { reason }, 'Order closed short: the remainder is written off.')}
      />
      {dialog === 'receive' && (
        <ReceiveDialog
          po={po}
          onClose={() => setDialog(null)}
          onDone={(r) => {
            setDialog(null)
            setNotice(r.replayed ? `Delivery ${r.receipt.delivery_reference} was already recorded: nothing changed.` : `Delivery ${r.receipt.delivery_reference} received: stock updated (${r.receipt.purchase_number}).`)
            reload()
          }}
        />
      )}
    </>
  )
}

function ReasonDialog({ open, title, label, required, note, busy, onClose, onSubmit }) {
  const [reason, setReason] = useState('')
  const [err, setErr] = useState('')
  return (
    <Modal open={open} title={title} onClose={onClose}>
      <form
        className="space-y-4"
        noValidate
        onSubmit={(e) => {
          e.preventDefault()
          if (required && !reason.trim()) return setErr('A reason is required.')
          onSubmit(reason.trim())
        }}
      >
        {note && <p className="text-sm text-slate-600">{note}</p>}
        <Input label={label} value={reason} onChange={(e) => setReason(e.target.value)} maxLength={300} error={err} />
        <div className="flex justify-end">
          <Button type="submit" loading={busy}>
            Confirm
          </Button>
        </div>
      </form>
    </Modal>
  )
}

function ReceiveDialog({ po, onClose, onDone }) {
  const [f, setF] = useState({ delivery_reference: '', received_date: today(), supplier_invoice_no: '', notes: '' })
  const [lines, setLines] = useState(po.items.filter((i) => toNumber(i.remaining_qty) > 0).map((i) => ({ variant_id: i.variant_id, sku: i.sku, remaining: i.remaining_qty, quantity: String(Number(i.remaining_qty)) })))
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  const submit = async (e) => {
    e.preventDefault()
    const v = validateReceipt(f, lines)
    if (v) return setErr(v)
    setBusy(true)
    setErr('')
    try {
      const r = await api(`/purchase-orders/${po.id}/receive`, {
        method: 'POST',
        body: { ...f, delivery_reference: f.delivery_reference.trim(), lines: lines.filter((l) => Number(l.quantity) > 0).map((l) => ({ variant_id: l.variant_id, quantity: String(l.quantity) })) },
      })
      onDone(r)
    } catch (x) {
      setErr(x.message)
      setBusy(false)
    }
  }
  return (
    <Modal open title={`Receive goods — ${po.number}`} onClose={onClose}>
      <form className="space-y-4" onSubmit={submit} noValidate>
        <p className="text-sm text-slate-600">Enter what actually arrived. Each delivery needs its own unique reference; re-sending the same delivery never adds stock twice.</p>
        <div className="grid grid-cols-2 gap-3">
          <Input label="Delivery reference" value={f.delivery_reference} onChange={(e) => setF({ ...f, delivery_reference: e.target.value })} maxLength={50} />
          <Input label="Received date" type="date" value={f.received_date} onChange={(e) => setF({ ...f, received_date: e.target.value })} />
          <Input label="Supplier invoice no." value={f.supplier_invoice_no} onChange={(e) => setF({ ...f, supplier_invoice_no: e.target.value })} maxLength={50} />
          <Input label="Notes" value={f.notes} onChange={(e) => setF({ ...f, notes: e.target.value })} maxLength={300} />
        </div>
        <Table head={['Item', { label: 'Still due', right: true }, { label: 'Received now', right: true }]}>
          {lines.map((l) => (
            <tr key={l.variant_id}>
              <Td className="font-mono text-xs">{l.sku}</Td>
              <Td right>{qty(l.remaining)}</Td>
              <Td right>
                <input
                  aria-label={`Received ${l.sku}`}
                  type="number"
                  min="0"
                  value={l.quantity}
                  onChange={(e) => setLines(lines.map((x) => (x === l ? { ...x, quantity: e.target.value } : x)))}
                  className="w-24 rounded-lg border-0 px-2 py-1 text-right ring-1 ring-field"
                />
              </Td>
            </tr>
          ))}
        </Table>
        {err && <Alert>{err}</Alert>}
        <div className="flex justify-end">
          <Button type="submit" loading={busy}>
            Record delivery
          </Button>
        </div>
      </form>
    </Modal>
  )
}

export function NewPOButton() {
  const navigate = useNavigate()
  return (
    <Button onClick={() => navigate('/purchases/orders/new')}>
      <Plus className="size-4" aria-hidden /> New purchase order
    </Button>
  )
}
