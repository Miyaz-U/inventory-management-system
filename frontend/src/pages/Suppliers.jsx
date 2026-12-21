import { History, Pencil, Plus, Tag } from 'lucide-react'
import { useState } from 'react'
import { Pagination, SearchBox, Table, Td, VariantPicker, variantLabel } from '../components/widgets.jsx'
import { Alert, Badge, Button, Card, EmptyState, Input, Modal, PageHeader, Select } from '../components/ui.jsx'
import { ListSkeleton, TableSkeleton } from '../components/Skeleton.jsx'
import { api } from '../lib/api.js'
import { formatDate, formatDateTime, formatINR } from '../lib/format.js'
import { qs, useListParams } from '../lib/hooks.js'
import { validatePrice } from '../lib/replenishment.js'
import { useApi } from '../lib/useApi.js'

export function validateSupplier(f) {
  const e = {}
  if (!f.name.trim()) e.name = 'Name is required.'
  if (f.phone && !/^[0-9+ -]{6,20}$/.test(f.phone)) e.phone = 'Digits, spaces, + or - only.'
  if (f.email && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(f.email)) e.email = 'Enter a valid email.'
  if (f.gstin && !/^[0-9]{2}[A-Z0-9]{13}$/.test(f.gstin)) e.gstin = '15 characters, starting with the state code.'
  if (f.lead_time_days !== undefined && f.lead_time_days !== '' && !(/^\d+$/.test(String(f.lead_time_days)) && Number(f.lead_time_days) <= 365)) e.lead_time_days = 'Whole days, 0–365 (blank = unknown).'
  if (f.order_charge !== undefined && f.order_charge !== '' && !(Number(f.order_charge) >= 0)) e.order_charge = 'Zero or more (blank = unknown).'
  return e
}

function SupplierForm({ supplier, onDone }) {
  const [f, setF] = useState({
    name: '', phone: '', email: '', gstin: '', address: '', is_active: true,
    ...supplier,
    lead_time_days: supplier?.lead_time_days ?? '',
    order_charge: supplier?.order_charge === null || supplier?.order_charge === undefined ? '' : String(Number(supplier.order_charge)),
  })
  const [errors, setErrors] = useState({})
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const set = (k) => (e) => setF({ ...f, [k]: e.target.type === 'checkbox' ? e.target.checked : k === 'gstin' ? e.target.value.toUpperCase() : e.target.value })
  async function submit(e) {
    e.preventDefault()
    const v = validateSupplier(f)
    setErrors(v)
    if (Object.keys(v).length) return
    setBusy(true)
    const body = {
      name: f.name.trim(), phone: f.phone, email: f.email, gstin: f.gstin, address: f.address, is_active: f.is_active,
      lead_time_days: f.lead_time_days === '' ? null : Number(f.lead_time_days),
      order_charge: f.order_charge === '' ? null : String(f.order_charge),
    }
    try {
      await api(supplier ? `/suppliers/${supplier.id}` : '/suppliers', { method: supplier ? 'PATCH' : 'POST', body })
      onDone(supplier ? 'Supplier updated.' : 'Supplier added.')
    } catch (err) {
      setError(err.message)
      setBusy(false)
    }
  }
  return (
    <form onSubmit={submit} className="space-y-4" noValidate>
      {error && <Alert>{error}</Alert>}
      <Input label="Supplier name" value={f.name} error={errors.name} onChange={set('name')} />
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <Input label="Phone" value={f.phone} error={errors.phone} onChange={set('phone')} />
        <Input label="Email" value={f.email} error={errors.email} onChange={set('email')} />
      </div>
      <Input label="GSTIN" value={f.gstin} error={errors.gstin} onChange={set('gstin')} />
      <Input label="Address" value={f.address} onChange={set('address')} />
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <Input label="Lead time (days)" type="number" min="0" value={f.lead_time_days} error={errors.lead_time_days} onChange={set('lead_time_days')} hint="Order to delivery. Blank = unknown (the default is assumed and labelled)" />
        <Input label="Order charge (₹ per order)" type="number" min="0" step="0.01" value={f.order_charge} error={errors.order_charge} onChange={set('order_charge')} hint="Shipping or handling per order. Blank = unknown" />
      </div>
      {supplier && <label className="flex items-center gap-2 text-sm"><input type="checkbox" className="size-4 accent-brand-600" checked={f.is_active} onChange={set('is_active')} /> Active</label>}
      <div className="flex justify-end"><Button type="submit" loading={busy}>{supplier ? 'Save' : 'Add supplier'}</Button></div>
    </form>
  )
}


const SUPPLIER_HEAD = ['Name', { label: 'Phone', className: 'hidden sm:table-cell' }, { label: 'Email', className: 'hidden md:table-cell' }, { label: 'GSTIN', className: 'hidden lg:table-cell' }, { label: 'Lead time', right: true, className: 'hidden sm:table-cell' }, { label: 'Order charge', right: true, className: 'hidden sm:table-cell' }, 'Status', '']

export default function Suppliers() {
  const lp = useListParams()
  const { data, error, loading, reload } = useApi(`/suppliers${qs({ q: lp.get('q'), page: lp.page, page_size: 25 })}`)
  const [editing, setEditing] = useState(null)
  const [pricing, setPricing] = useState(null)
  const [notice, setNotice] = useState('')
  return (
    <>
      <PageHeader title="Suppliers" subtitle="Vendors you buy stock from" actions={<Button onClick={() => setEditing('new')}><Plus className="size-4" aria-hidden /> Add supplier</Button>} />
      {notice && <div className="mb-4"><Alert type="success" onClose={() => setNotice('')}>{notice}</Alert></div>}
      <Card>
        <div className="mb-4"><SearchBox value={lp.get('q')} onChange={(q) => lp.set({ q })} placeholder="Name, phone or GSTIN" label="Search suppliers" /></div>
        {error ? <Alert>{error}</Alert> : loading ? <TableSkeleton head={SUPPLIER_HEAD} /> : (
          <>
            <Table head={SUPPLIER_HEAD} empty={data.items.length === 0 && <EmptyState>No suppliers yet.</EmptyState>}>
              {data.items.map((s) => (
                <tr key={s.id}>
                  <Td className="font-medium">
                    {s.name}
                    <span className="block text-xs font-normal text-slate-500 sm:hidden">
                      {s.phone || 'no phone'} · lead time {s.lead_time_days ?? 'unknown'}{s.lead_time_days !== null && s.lead_time_days !== undefined ? ' days' : ''} · order charge {s.order_charge === null || s.order_charge === undefined ? 'unknown' : formatINR(s.order_charge)}
                    </span>
                  </Td>
                  <Td className="hidden sm:table-cell">{s.phone || '—'}</Td>
                  <Td className="hidden md:table-cell">{s.email || '—'}</Td>
                  <Td className="hidden font-mono text-xs lg:table-cell">{s.gstin || '—'}</Td>
                  <Td right className="hidden sm:table-cell">{s.lead_time_days === null || s.lead_time_days === undefined ? <span className="text-xs text-amber-700">unknown</span> : `${s.lead_time_days} days`}</Td>
                  <Td right className="hidden sm:table-cell">{s.order_charge === null || s.order_charge === undefined ? <span className="text-xs text-amber-700">unknown</span> : formatINR(s.order_charge)}</Td>
                  <Td>{s.is_active ? <Badge color="green">Active</Badge> : <Badge color="red">Inactive</Badge>}</Td>
                  <Td right className="whitespace-nowrap">
                    <Button variant="ghost" className="px-2" aria-label={`Prices from ${s.name}`} onClick={() => setPricing(s)}><Tag className="size-4" aria-hidden /></Button>
                    <Button variant="ghost" className="px-2" aria-label={`Edit ${s.name}`} onClick={() => setEditing(s)}><Pencil className="size-4" aria-hidden /></Button>
                  </Td>
                </tr>
              ))}
            </Table>
            <Pagination page={data.page} pageSize={data.page_size} total={data.total} onPage={(page) => lp.set({ page, q: lp.get('q') })} />
          </>
        )}
      </Card>
      <Modal open={!!editing} title={editing === 'new' ? 'Add supplier' : 'Edit supplier'} onClose={() => setEditing(null)}>
        {editing && <SupplierForm supplier={editing === 'new' ? null : editing} onDone={(m) => { setEditing(null); setNotice(m); reload() }} />}
      </Modal>
      <Modal open={!!pricing} title={`Price list — ${pricing?.name ?? ''}`} onClose={() => setPricing(null)}>
        {pricing && <PriceList supplier={pricing} />}
      </Modal>
    </>
  )
}

const day = (iso) => (iso ? formatDate(iso, { dateStyle: 'medium' }) : '—')
const EMPTY_PRICE = { target: null, unit_price: '', min_order_qty: '1', pack_size: '1', valid_from: new Date().toLocaleDateString('en-CA', { timeZone: 'Asia/Kolkata' }), valid_until: '', note: '', is_active: true }

/** Supplier price list: versioned entries (an edit saves a new version), per variant or for a whole product. */
function PriceList({ supplier }) {
  const { data, error, loading, reload } = useApi(`/suppliers/${supplier.id}/prices?page_size=200`)
  const [form, setForm] = useState(null)
  const [history, setHistory] = useState(null)
  if (form) return <PriceForm supplier={supplier} initial={form} onCancel={() => setForm(null)} onSaved={() => { setForm(null); reload() }} />
  if (history) {
    return (
      <div className="space-y-3">
        <p className="text-sm font-medium">{history.label}</p>
        <ul className="space-y-2 text-sm">
          {history.rows.map((v) => (
            <li key={v.id} className="rounded-lg bg-slate-50 p-2">
              <div className="font-medium">{formatINR(v.unit_price)} · min {Number(v.min_order_qty)} · pack {Number(v.pack_size)} · {v.is_active ? 'active' : 'inactive'}</div>
              <div className="text-xs text-slate-600">Valid {day(v.valid_from)} – {v.valid_until ? day(v.valid_until) : 'open'} · recorded {formatDateTime(v.recorded_at)}{v.superseded_at ? ` · replaced ${formatDateTime(v.superseded_at)}` : ' · current'}</div>
            </li>
          ))}
        </ul>
        <Button variant="secondary" onClick={() => setHistory(null)}>Back</Button>
      </div>
    )
  }
  return (
    <div className="space-y-3">
      <p className="text-sm text-slate-500">Prices this supplier has quoted (excluding GST). Replenishment compares the lowest valid price; when there is none, the last price paid in the past 180 days is used and labelled as purchase history.</p>
      {error && <Alert>{error}</Alert>}
      {loading ? <ListSkeleton items={3} label="Loading prices…" /> : data?.items.length === 0 ? <EmptyState>No prices recorded.</EmptyState> : (
        <ul className="divide-y divide-slate-100 text-sm" aria-label="Supplier prices">
          {data?.items.map((p) => (
            <li key={p.id} className="flex flex-wrap items-start justify-between gap-2 py-2">
              <div>
                <div className="font-medium">{p.target_label || (p.variant_id ? `Variant #${p.variant_id}` : `Product #${p.product_id}`)}</div>
                <div className="text-xs text-slate-600">
                  {formatINR(p.unit_price)} · min order {Number(p.min_order_qty)} · pack {Number(p.pack_size)} · valid {day(p.valid_from)} – {p.valid_until ? day(p.valid_until) : 'open'}
                </div>
                {!p.is_active && <Badge color="slate">Inactive</Badge>}
              </div>
              <div className="flex gap-1">
                <Button variant="ghost" className="px-2 py-1" onClick={() => setForm(p)}>Edit</Button>
                <Button variant="ghost" className="px-2 py-1" aria-label={`History ${p.target_label}`} onClick={async () => setHistory({ label: p.target_label, rows: await api(`/supplier-prices/${p.lineage_id}/history`) })}><History className="size-4" aria-hidden /></Button>
              </div>
            </li>
          ))}
        </ul>
      )}
      <Button onClick={() => setForm(EMPTY_PRICE)}><Plus className="size-4" aria-hidden /> Add price</Button>
    </div>
  )
}

function PriceForm({ supplier, initial, onCancel, onSaved }) {
  const editing = !!initial.id
  const [f, setF] = useState({
    ...EMPTY_PRICE,
    ...initial,
    target: editing ? { label: initial.target_label, variant_id: initial.variant_id, product_id: initial.product_id } : null,
    unit_price: initial.unit_price === '' ? '' : String(Number(initial.unit_price)),
    min_order_qty: String(Number(initial.min_order_qty)),
    pack_size: String(Number(initial.pack_size)),
    valid_until: initial.valid_until ?? '',
  })
  const [picked, setPicked] = useState(null)
  const [scope, setScope] = useState('variant')
  const [errors, setErrors] = useState({})
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  const set = (k) => (e) => setF({ ...f, [k]: e.target.type === 'checkbox' ? e.target.checked : e.target.value })
  const pick = (v, sc = scope) => {
    if (!v) return
    setPicked(v)
    setF((x) => ({ ...x, target: sc === 'product' ? { label: `${v.product_name} (whole product)`, product_id: v.product_id, variant_id: null } : { label: `${v.product_name} ${variantLabel(v)} (${v.sku})`, variant_id: v.id, product_id: null } }))
  }
  const save = async (e) => {
    e.preventDefault()
    const v = validatePrice(f)
    setErrors(v)
    if (Object.keys(v).length) return
    setBusy(true)
    setErr('')
    const body = {
      product_id: f.target?.product_id ?? null, variant_id: f.target?.variant_id ?? null,
      unit_price: String(f.unit_price), min_order_qty: String(f.min_order_qty), pack_size: String(f.pack_size),
      valid_from: f.valid_from, valid_until: f.valid_until || null, note: f.note, is_active: f.is_active,
    }
    try {
      await api(editing ? `/supplier-prices/${initial.id}` : `/suppliers/${supplier.id}/prices`, { method: editing ? 'PUT' : 'POST', body })
      onSaved()
    } catch (x) {
      setErr(x.message)
      setBusy(false)
    }
  }
  return (
    <form className="space-y-4" onSubmit={save} noValidate>
      {editing ? (
        <p className="text-sm"><span className="text-slate-500">Item:</span> <span className="font-medium">{f.target?.label ?? '—'}</span><span className="block text-xs text-slate-500">Saving creates a new version; the old one stays in the history.</span></p>
      ) : (
        <>
          <Select label="Price applies to" value={scope} onChange={(e) => { setScope(e.target.value); if (picked) pick(picked, e.target.value) }} options={[{ value: 'variant', label: 'This size and colour (variant)' }, { value: 'product', label: 'Whole product (all variants without their own price)' }]} />
          <VariantPicker onPick={(v) => pick(v)} placeholder="Search product / SKU" />
          <p className="text-sm" data-testid="price-target">{f.target ? <span className="font-medium">{f.target.label}</span> : <span className={errors.target ? 'text-red-600' : 'text-slate-500'}>{errors.target ?? 'No item chosen.'}</span>}</p>
        </>
      )}
      <div className="grid grid-cols-3 gap-3">
        <Input label="Unit price (₹, excl. GST)" type="number" min="0" step="0.01" value={f.unit_price} onChange={set('unit_price')} error={errors.unit_price} />
        <Input label="Minimum order qty" type="number" min="0" value={f.min_order_qty} onChange={set('min_order_qty')} error={errors.min_order_qty} />
        <Input label="Pack size" type="number" min="0" value={f.pack_size} onChange={set('pack_size')} error={errors.pack_size} />
      </div>
      <div className="grid grid-cols-2 gap-3">
        <Input label="Valid from" type="date" value={f.valid_from} onChange={set('valid_from')} error={errors.valid_from} />
        <Input label="Valid until" type="date" value={f.valid_until} onChange={set('valid_until')} error={errors.valid_until} hint="Blank = no end date" />
      </div>
      <Input label="Note" value={f.note} onChange={set('note')} maxLength={200} />
      <label className="flex items-center gap-2 text-sm"><input type="checkbox" className="size-4 accent-brand-600" checked={f.is_active} onChange={set('is_active')} /> Active</label>
      {err && <Alert>{err}</Alert>}
      <div className="flex justify-end gap-2">
        <Button type="button" variant="secondary" onClick={onCancel}>Back</Button>
        <Button type="submit" loading={busy}>Save price</Button>
      </div>
    </form>
  )
}
