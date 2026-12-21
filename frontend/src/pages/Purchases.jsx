import { Plus, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { Link, useLocation, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { NewPOButton, POList } from './PurchaseOrders.jsx'
import { Pagination, SearchBox, Table, Td, VariantPicker, variantLabel } from '../components/widgets.jsx'
import { Alert, Button, Card, EmptyState, Input, PageHeader, Select } from '../components/ui.jsx'
import { DetailSkeleton, TableSkeleton } from '../components/Skeleton.jsx'
import { api } from '../lib/api.js'
import { formatDate, formatINR, formatNumber, toNumber } from '../lib/format.js'
import { qs, useListParams } from '../lib/hooks.js'
import { useApi } from '../lib/useApi.js'
import { ReceivingLocationSelect } from '../lib/store.jsx'

const PURCHASE_TABS = [['purchases', 'Purchases'], ['orders', 'Purchase orders']]

/** Purchases page: direct purchase records (unchanged) and, in a separate tab, purchase orders. */
export function PurchaseList() {
  const [params, setParams] = useSearchParams()
  const navigate = useNavigate()
  const tab = params.get('tab') === 'orders' ? 'orders' : 'purchases'
  return (
    <>
      <PageHeader
        title="Purchases"
        subtitle={tab === 'orders' ? 'Orders placed with suppliers: draft → approval → receiving' : 'Goods received from suppliers'}
        actions={tab === 'orders' ? <NewPOButton /> : <Button onClick={() => navigate('/purchases/new')}><Plus className="size-4" aria-hidden /> New purchase</Button>}
      />
      <div role="tablist" aria-label="Purchases sections" className="mb-4 flex gap-1 border-b border-slate-200">
        {PURCHASE_TABS.map(([k, label]) => (
          <button key={k} role="tab" aria-selected={tab === k} onClick={() => setParams(k === 'orders' ? { tab: 'orders' } : {})} className={`whitespace-nowrap border-b-2 px-3 py-2 text-sm font-medium ${tab === k ? 'border-brand-600 text-brand-700' : 'border-transparent text-slate-500 hover:text-slate-800'}`}>
            {label}
          </button>
        ))}
      </div>
      {tab === 'orders' ? <POList /> : <DirectPurchases />}
    </>
  )
}


const PURCHASE_HEAD = ['Number', 'Date', 'Supplier', { label: 'Supplier invoice', className: 'hidden md:table-cell' }, { label: 'Items', right: true }, { label: 'Total', right: true }]

function DirectPurchases() {
  const lp = useListParams()
  const { data, error, loading } = useApi(`/purchases${qs({ q: lp.get('q'), page: lp.page, page_size: 25 })}`)
  return (
    <>
      <Card>
        <div className="mb-4"><SearchBox value={lp.get('q')} onChange={(q) => lp.set({ q })} placeholder="Number, supplier or invoice" label="Search purchases" /></div>
        {error ? <Alert>{error}</Alert> : loading ? <TableSkeleton head={PURCHASE_HEAD} /> : (
          <>
            <Table head={PURCHASE_HEAD} empty={data.items.length === 0 && <EmptyState>No purchases yet.</EmptyState>}>
              {data.items.map((p) => (
                <tr key={p.id} className="hover:bg-slate-50">
                  <Td><Link className="font-medium hover:text-brand-600" to={`/purchases/${p.id}`}>{p.number}</Link></Td>
                  <Td>{formatDate(p.purchase_date, { dateStyle: 'medium' })}</Td>
                  <Td>{p.supplier_name}</Td>
                  <Td className="hidden md:table-cell">{p.supplier_invoice_no || '—'}</Td>
                  <Td right>{p.item_count}</Td>
                  <Td right className="font-medium">{formatINR(p.total)}</Td>
                </tr>
              ))}
            </Table>
            <Pagination page={data.page} pageSize={data.page_size} total={data.total} onPage={(page) => lp.set({ page, q: lp.get('q') })} />
          </>
        )}
      </Card>
    </>
  )
}

const today = () => new Date().toLocaleDateString('en-CA', { timeZone: 'Asia/Kolkata' })

export function validatePurchase(f, lines) {
  if (!f.supplier_id) return 'Choose a supplier.'
  if (!f.purchase_date) return 'Enter the purchase date.'
  if (!lines.length) return 'Add at least one item.'
  for (const l of lines) {
    const q = Number(l.quantity)
    if (!(q > 0)) return `${l.sku}: quantity must be more than zero.`
    if (l.unit !== 'm' && !Number.isInteger(q)) return `${l.sku}: whole numbers only.`
    if (l.unit_cost === '' || !(Number(l.unit_cost) >= 0)) return `${l.sku}: enter a unit cost.`
  }
  return ''
}

export function PurchaseNew() {
  const navigate = useNavigate()
  const suppliers = useApi('/suppliers?active=true&page_size=200')
  const [f, setF] = useState({ supplier_id: '', supplier_invoice_no: '', purchase_date: today(), notes: '' })
  const [lines, setLines] = useState([])
  const [locationId, setLocationId] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const add = (v) => {
    setLines((ls) => (ls.some((l) => l.variant_id === v.id)
      ? ls.map((l) => (l.variant_id === v.id ? { ...l, quantity: String(Number(l.quantity || 0) + 1) } : l))
      : [...ls, { variant_id: v.id, sku: v.sku, name: v.product_name, label: variantLabel(v), unit: v.unit, quantity: '1', unit_cost: String(toNumber(v.avg_cost) || '') }]))
  }
  const update = (id, k, val) => setLines((ls) => ls.map((l) => (l.variant_id === id ? { ...l, [k]: val } : l)))
  const total = lines.reduce((s, l) => s + toNumber(l.quantity) * toNumber(l.unit_cost), 0)

  async function submit(e) {
    e.preventDefault()
    const v = validatePurchase(f, lines)
    if (v) return setError(v)
    setBusy(true)
    setError('')
    try {
      const p = await api('/purchases', { method: 'POST', body: { ...f, supplier_id: Number(f.supplier_id), ...(locationId ? { location_id: locationId } : {}), items: lines.map((l) => ({ variant_id: l.variant_id, quantity: String(l.quantity), unit_cost: String(l.unit_cost) })) } })
      navigate(`/purchases/${p.id}`, { state: { notice: `Purchase ${p.number} saved and stock updated.` } })
    } catch (err) {
      setError(err.message)
      setBusy(false)
    }
  }

  const supplierOpts = [{ value: '', label: suppliers.loading ? 'Loading…' : 'Choose supplier' }, ...(suppliers.data?.items ?? []).map((s) => ({ value: s.id, label: s.name }))]
  return (
    <form onSubmit={submit} noValidate>
      <PageHeader title="New purchase" subtitle="Record goods received — stock and average cost update on save" actions={<><Button type="button" variant="secondary" onClick={() => navigate('/purchases')}>Cancel</Button><Button type="submit" loading={busy}>Save purchase</Button></>} />
      {error && <div className="mb-4"><Alert>{error}</Alert></div>}
      <Card title="Supplier" className="mb-6">
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <Select label="Supplier" value={f.supplier_id} options={supplierOpts} onChange={(e) => setF({ ...f, supplier_id: e.target.value })} />
          <Input label="Supplier invoice no." value={f.supplier_invoice_no} onChange={(e) => setF({ ...f, supplier_invoice_no: e.target.value })} />
          <Input label="Purchase date" type="date" value={f.purchase_date} onChange={(e) => setF({ ...f, purchase_date: e.target.value })} />
          <ReceivingLocationSelect value={locationId} onChange={setLocationId} />
        </div>
        {suppliers.data?.items.length === 0 && <p className="mt-3 text-sm text-amber-700">No active suppliers. <Link className="underline" to="/suppliers">Add one first.</Link></p>}
      </Card>
      <Card title="Items">
        <div className="mb-4"><VariantPicker onPick={add} /></div>
        <Table head={['Item', { label: 'Quantity', right: true }, { label: 'Unit cost (₹)', right: true }, { label: 'Line total', right: true }, '']} empty={!lines.length && <EmptyState>Scan or search to add items.</EmptyState>}>
          {lines.map((l) => (
            <tr key={l.variant_id}>
              <Td><span className="font-medium">{l.name}</span> <span className="text-slate-500">{l.label}</span><span className="block font-mono text-xs text-slate-500">{l.sku}</span></Td>
              <Td right><input aria-label={`Quantity ${l.sku}`} type="number" min="0" value={l.quantity} onChange={(e) => update(l.variant_id, 'quantity', e.target.value)} className="w-20 rounded-lg border-0 px-2 py-1 text-right ring-1 ring-field" /></Td>
              <Td right><input aria-label={`Unit cost ${l.sku}`} type="number" min="0" step="0.01" value={l.unit_cost} onChange={(e) => update(l.variant_id, 'unit_cost', e.target.value)} className="w-28 rounded-lg border-0 px-2 py-1 text-right ring-1 ring-field" /></Td>
              <Td right>{formatINR(toNumber(l.quantity) * toNumber(l.unit_cost))}</Td>
              <Td right><button type="button" aria-label={`Remove ${l.sku}`} onClick={() => setLines(lines.filter((x) => x !== l))} className="p-1 text-slate-500 hover:text-red-600"><Trash2 className="size-4" /></button></Td>
            </tr>
          ))}
        </Table>
        <div className="mt-4 flex justify-end gap-6 border-t border-slate-100 pt-4 text-sm">
          <span>{lines.length} item(s) · {formatNumber(lines.reduce((s, l) => s + toNumber(l.quantity), 0))} units</span>
          <span className="font-semibold" data-testid="purchase-total">Total {formatINR(total)}</span>
        </div>
      </Card>
    </form>
  )
}

export function PurchaseDetail() {
  const { id } = useParams()
  const { data: p, error, loading } = useApi(`/purchases/${id}`)
  const location = useLocation()
  const [notice, setNotice] = useState(location.state?.notice ?? '')
  if (loading) return <DetailSkeleton head={['SKU', { label: 'Qty', right: true }, { label: 'Unit cost', right: true }, { label: 'Amount', right: true }]} label="Loading purchase…" />
  if (error) return <Alert>{error}</Alert>
  return (
    <>
      <PageHeader title={`Purchase ${p.number}`} subtitle={`${p.supplier_name} · ${formatDate(p.purchase_date, { dateStyle: 'medium' })}${p.supplier_invoice_no ? ` · Invoice ${p.supplier_invoice_no}` : ''}${p.location_code ? ` · Received into ${p.location_code}` : ''}`} actions={<Link to="/purchases"><Button variant="secondary">All purchases</Button></Link>} />
      {notice && <div className="mb-4"><Alert type="success" onClose={() => setNotice('')}>{notice}</Alert></div>}
      <Card>
        <Table head={['Item', 'SKU', { label: 'Qty', right: true }, { label: 'Unit cost', right: true }, { label: 'Line total', right: true }]}>
          {p.items.map((i) => (
            <tr key={i.id}>
              <Td><span className="font-medium">{i.product_name}</span> <span className="text-slate-500">{i.size} · {i.color}</span></Td>
              <Td className="font-mono text-xs">{i.sku}</Td>
              <Td right>{formatNumber(i.quantity)}</Td>
              <Td right>{formatINR(i.unit_cost)}</Td>
              <Td right>{formatINR(i.line_total)}</Td>
            </tr>
          ))}
        </Table>
        <p className="mt-4 border-t border-slate-100 pt-4 text-right font-semibold">
          {toNumber(p.order_charge) > 0 && <span className="mr-4 font-normal text-slate-500" data-testid="purchase-order-charge">incl. order charge {formatINR(p.order_charge)}</span>}
          Total {formatINR(p.total)}
        </p>
        {p.notes && <p className="mt-2 text-sm text-slate-500">Notes: {p.notes}</p>}
      </Card>
    </>
  )
}
