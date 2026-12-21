import { ArrowDownToLine, ArrowLeftRight, ArrowUpFromLine, SlidersHorizontal } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Pagination, SearchBox, Table, Td } from '../components/widgets.jsx'
import { Alert, Badge, Button, Card, EmptyState, Input, Modal, PageHeader, Select } from '../components/ui.jsx'
import { TableSkeleton } from '../components/Skeleton.jsx'
import { api } from '../lib/api.js'
import { formatINR, formatNumber, toNumber } from '../lib/format.js'
import { qs, useListParams } from '../lib/hooks.js'
import { useApi } from '../lib/useApi.js'
import { activeLocations, useStore } from '../lib/store.jsx'

const OUT_REASONS = [
  { value: 'damaged', label: 'Damaged' },
  { value: 'lost', label: 'Lost / missing' },
  { value: 'returned_to_supplier', label: 'Returned to supplier' },
  { value: 'internal_use', label: 'Internal use / display' },
  { value: 'other', label: 'Other' },
]
const TITLES = { in: 'Stock in', out: 'Stock out', adjust: 'Adjust to physical count', move: 'Move between locations' }

export function validateStock(kind, f, unit) {
  const n = Number(kind === 'adjust' ? f.counted_qty : f.quantity)
  const raw = kind === 'adjust' ? f.counted_qty : f.quantity
  if (raw === '' || Number.isNaN(n)) return 'Enter a quantity.'
  if (kind === 'adjust' ? n < 0 : n <= 0) return kind === 'adjust' ? 'Counted quantity cannot be negative.' : 'Quantity must be more than zero.'
  if (unit !== 'm' && !Number.isInteger(n)) return 'Whole numbers only for this unit.'
  if (kind === 'in' && f.unit_cost !== '' && (Number.isNaN(Number(f.unit_cost)) || Number(f.unit_cost) < 0)) return 'Cost must be zero or more.'
  return ''
}

/** A move inside one store: two different locations and no more than the source location holds. */
export function validateMove(f, unit, available) {
  if (!f.from || !f.to) return 'Choose both locations.'
  if (f.from === f.to) return 'Choose two different locations.'
  const n = Number(f.quantity)
  if (f.quantity === '' || Number.isNaN(n)) return 'Enter a quantity.'
  if (n <= 0) return 'Quantity must be more than zero.'
  if (unit !== 'm' && !Number.isInteger(n)) return 'Whole numbers only for this unit.'
  if (available !== null && available !== undefined && n > available) return `Only ${formatNumber(available)} at the source location.`
  return ''
}

/** Quantities of one variant at each location of the active store (only fetched when the store has several). */
function useLocationStock(variant, multi) {
  const { data } = useApi(multi ? `/inventory/balances${qs({ q: variant.sku, include_zero: true, page_size: 100 })}` : null)
  if (!multi || !data) return null
  return Object.fromEntries(data.items.filter((b) => b.variant_id === variant.id).map((b) => [b.location_id, toNumber(b.quantity)]))
}

export function StockDialog({ kind, variant, onDone, defaultLocation = null }) {
  const { store } = useStore()
  const locations = activeLocations(store)
  const multi = locations.length > 1
  const perLocation = useLocationStock(variant, multi)
  const [locationId, setLocationId] = useState(defaultLocation ? String(defaultLocation) : '')
  const here = multi ? (locationId && perLocation ? perLocation[Number(locationId)] ?? 0 : null) : toNumber(variant.stock_qty)
  const [f, setF] = useState({ quantity: '', unit_cost: '', reason: kind === 'out' ? 'damaged' : '', note: '', counted_qty: multi ? '' : toNumber(variant.stock_qty) })
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value })
  const locName = locations.find((l) => String(l.id) === locationId)?.name

  async function submit(e) {
    e.preventDefault()
    if (multi && !locationId) return setError('Choose the stock location.')
    const v = validateStock(kind, f, variant.unit)
    if (v) return setError(v)
    if (kind === 'out' && here !== null && Number(f.quantity) > here) return setError(`Only ${formatNumber(here)} in stock${multi ? ` at ${locName}` : ''}.`)
    setBusy(true)
    const at = multi ? { location_id: Number(locationId) } : {}
    const [path, body] = {
      in: ['/inventory/stock-in', { variant_id: variant.id, quantity: String(f.quantity), unit_cost: f.unit_cost === '' ? null : String(f.unit_cost), reason: f.reason, ...at }],
      out: ['/inventory/stock-out', { variant_id: variant.id, quantity: String(f.quantity), reason: f.reason, note: f.note, ...at }],
      adjust: ['/inventory/adjust', { variant_id: variant.id, counted_qty: String(f.counted_qty), reason: f.reason || 'Physical count', ...at }],
    }[kind]
    try {
      const updated = await api(path, { method: 'POST', body })
      onDone(`${variant.sku}: stock${multi ? ` at ${locName}` : ''} is now ${formatNumber(updated.stock_qty)}.`)
    } catch (err) {
      setError(err.message)
      setBusy(false)
    }
  }

  return (
    <form onSubmit={submit} className="space-y-4" noValidate>
      <div className="rounded-lg bg-slate-50 p-3 text-sm">
        <p className="font-medium">{variant.product_name} — {variant.size} · {variant.color}</p>
        <p className="text-slate-500">{variant.sku} · In stock: <strong>{formatNumber(variant.stock_qty)}</strong> · Avg cost {formatINR(variant.avg_cost)}</p>
      </div>
      {multi && (
        <Select
          label="Stock location"
          value={locationId}
          onChange={(e) => {
            setLocationId(e.target.value)
            if (kind === 'adjust' && perLocation) setF({ ...f, counted_qty: perLocation[Number(e.target.value)] ?? 0 })
          }}
          options={[
            { value: '', label: 'Choose a location…' },
            ...locations.map((l) => ({ value: String(l.id), label: `${l.name} (${l.code})${perLocation ? ` — ${formatNumber(perLocation[l.id] ?? 0)} in stock` : ''}` })),
          ]}
        />
      )}
      {error && <Alert>{error}</Alert>}
      {kind === 'in' && (
        <>
          <Input label="Quantity received" type="number" min="0" value={f.quantity} onChange={set('quantity')} autoFocus />
          <Input label="Unit cost (₹, optional)" type="number" min="0" step="0.01" value={f.unit_cost} onChange={set('unit_cost')} hint="If given, the weighted-average cost is updated." />
          <Input label="Reason" value={f.reason} onChange={set('reason')} placeholder="e.g. Found in back store" />
        </>
      )}
      {kind === 'out' && (
        <>
          <Input label="Quantity to remove" type="number" min="0" value={f.quantity} onChange={set('quantity')} autoFocus />
          <Select label="Reason" value={f.reason} options={OUT_REASONS} onChange={set('reason')} />
          <Input label="Note (optional)" value={f.note} onChange={set('note')} />
        </>
      )}
      {kind === 'adjust' && (
        <>
          <Input label="Counted quantity" type="number" min="0" value={f.counted_qty} onChange={set('counted_qty')} autoFocus hint="Stock will be set to this number; the difference is recorded." />
          <Input label="Reason" value={f.reason} onChange={set('reason')} placeholder="Physical count" />
        </>
      )}
      <div className="flex justify-end"><Button type="submit" loading={busy}>{TITLES[kind]}</Button></div>
    </form>
  )
}

/** Move stock between two locations of the active store at once (no approval; the store total does not change). */
export function MoveDialog({ variant, onDone, defaultLocation = null }) {
  const { store } = useStore()
  const locations = activeLocations(store)
  const perLocation = useLocationStock(variant, true)
  const [f, setF] = useState({ from: defaultLocation ? String(defaultLocation) : '', to: '', quantity: '', reason: '' })
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value })
  const name = (id) => locations.find((l) => String(l.id) === id)?.name
  const available = f.from && perLocation ? (perLocation[Number(f.from)] ?? 0) : null
  const opts = (placeholder) => [
    { value: '', label: placeholder },
    ...locations.map((l) => ({ value: String(l.id), label: `${l.name} (${l.code})${perLocation ? ` — ${formatNumber(perLocation[l.id] ?? 0)} in stock` : ''}` })),
  ]

  async function submit(e) {
    e.preventDefault()
    const v = validateMove(f, variant.unit, available)
    if (v) return setError(v)
    setBusy(true)
    setError('')
    try {
      const r = await api('/inventory/move', { method: 'POST', body: { variant_id: variant.id, from_location_id: Number(f.from), to_location_id: Number(f.to), quantity: String(f.quantity), reason: f.reason } })
      onDone(`${variant.sku}: moved ${formatNumber(f.quantity)} from ${name(f.from)} to ${name(f.to)} (now ${formatNumber(r.from_qty)} and ${formatNumber(r.to_qty)}).`)
    } catch (err) {
      setError(err.message)
      setBusy(false)
    }
  }

  return (
    <form onSubmit={submit} className="space-y-4" noValidate>
      <div className="rounded-lg bg-slate-50 p-3 text-sm">
        <p className="font-medium">{variant.product_name} — {variant.size} · {variant.color}</p>
        <p className="text-slate-500">{variant.sku} · Moves inside {store?.name ?? 'this store'} happen at once; to send stock to another store, create a stock transfer.</p>
      </div>
      <Select label="From location" value={f.from} onChange={set('from')} options={opts('Choose a location…')} />
      <Select label="To location" value={f.to} onChange={set('to')} options={opts('Choose a location…')} />
      <Input label="Quantity to move" type="number" min="0" value={f.quantity} onChange={set('quantity')} />
      <Input label="Reason (optional)" value={f.reason} onChange={set('reason')} maxLength={200} placeholder="e.g. Refill the shop floor" />
      {error && <Alert>{error}</Alert>}
      <div className="flex justify-end"><Button type="submit" loading={busy}>Move stock</Button></div>
    </form>
  )
}

const STOCK_HEAD = ['Product', 'Variant', { label: 'SKU', className: 'hidden md:table-cell' }, { label: 'Avg cost', right: true, className: 'hidden sm:table-cell' }, { label: 'Stock', right: true }, { label: 'Reorder at', right: true, className: 'hidden sm:table-cell' }, '', { label: 'Actions', right: true }]

export default function Inventory() {
  const lp = useListParams()
  const low = lp.get('low') === '1'
  const { store } = useStore()
  const locations = activeLocations(store)
  const loc = locations.some((l) => String(l.id) === lp.get('loc')) ? lp.get('loc') : ''
  const { data, error, loading, reload } = useApi(`/inventory${qs({ q: lp.get('q'), low_only: low, location_id: loc, page: lp.page, page_size: 25 })}`)
  const keep = { low: low ? 1 : '', loc }
  const [dialog, setDialog] = useState(null)
  const [notice, setNotice] = useState('')

  return (
    <>
      <PageHeader
        title="Stock"
        subtitle={
          store && locations.length > 1
            ? `${store.name}: ${loc ? `stock at ${locations.find((l) => String(l.id) === loc)?.name}` : 'store totals across its locations'}`
            : 'Current stock for every size and colour'
        }
      />
      {notice && <div className="mb-4"><Alert type="success" onClose={() => setNotice('')}>{notice}</Alert></div>}
      <Card>
        <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <SearchBox value={lp.get('q')} onChange={(q) => lp.set({ q, ...keep })} placeholder="Product, SKU or barcode" label="Search stock" />
          <div className="flex flex-wrap items-center gap-3">
            {locations.length > 1 && (
              <select
                aria-label="Stock location"
                value={loc}
                onChange={(e) => lp.set({ q: lp.get('q'), low: low ? 1 : '', loc: e.target.value })}
                className="rounded-lg bg-white px-3 py-2 text-sm text-slate-900 ring-1 ring-field"
              >
                <option value="">All locations (store total)</option>
                {locations.map((l) => (
                  <option key={l.id} value={l.id}>{l.name} ({l.code})</option>
                ))}
              </select>
            )}
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" className="size-4 accent-brand-600" checked={low} onChange={(e) => lp.set({ q: lp.get('q'), low: e.target.checked ? 1 : '', loc })} />
              Low stock only
            </label>
          </div>
        </div>
        {error ? <Alert>{error}</Alert> : loading ? <TableSkeleton head={STOCK_HEAD} /> : (
          <>
            <Table
              head={STOCK_HEAD}
              empty={data.items.length === 0 && <EmptyState>{low ? 'No low-stock items.' : 'No stock items found.'}</EmptyState>}
            >
              {data.items.map((v) => {
                // The reorder level applies to the store's total, so a single location's figure is never flagged low.
                const isLow = !loc && toNumber(v.stock_qty) < toNumber(v.reorder_level)
                return (
                  <tr key={v.id}>
                    <Td><Link to={`/products/${v.product_id}`} className="font-medium hover:text-brand-600">{v.product_name}</Link></Td>
                    <Td>{v.size} · {v.color}</Td>
                    <Td className="hidden font-mono text-xs md:table-cell">{v.sku}</Td>
                    <Td right className="hidden sm:table-cell">{formatINR(v.avg_cost)}</Td>
                    <Td right className={`font-semibold ${isLow ? 'text-amber-700' : ''}`}>
                      {formatNumber(v.stock_qty)}
                      {!loc && toNumber(v.in_transit) > 0 && (
                        <span className="block text-xs font-normal text-sky-700" data-testid={`in-transit-${v.sku}`}>+{formatNumber(v.in_transit)} in transit</span>
                      )}
                    </Td>
                    <Td right className="hidden sm:table-cell">{formatNumber(v.reorder_level)}</Td>
                    <Td>{toNumber(v.stock_qty) === 0 ? <Badge color="red">Out</Badge> : isLow && <Badge color="amber">Low</Badge>}</Td>
                    <Td right className="whitespace-nowrap">
                      <button className="rounded p-1.5 text-emerald-700 hover:bg-emerald-50" aria-label={`Stock in ${v.sku}`} title="Stock in" onClick={() => setDialog({ kind: 'in', v })}><ArrowDownToLine className="size-4" /></button>
                      <button className="rounded p-1.5 text-red-700 hover:bg-red-50" aria-label={`Stock out ${v.sku}`} title="Stock out" onClick={() => setDialog({ kind: 'out', v })}><ArrowUpFromLine className="size-4" /></button>
                      <button className="rounded p-1.5 text-slate-700 hover:bg-slate-100" aria-label={`Adjust ${v.sku}`} title="Adjust" onClick={() => setDialog({ kind: 'adjust', v })}><SlidersHorizontal className="size-4" /></button>
                      {locations.length > 1 && (
                        <button className="rounded p-1.5 text-sky-700 hover:bg-sky-50" aria-label={`Move ${v.sku}`} title="Move between locations" onClick={() => setDialog({ kind: 'move', v })}><ArrowLeftRight className="size-4" /></button>
                      )}
                    </Td>
                  </tr>
                )
              })}
            </Table>
            <Pagination page={data.page} pageSize={data.page_size} total={data.total} onPage={(page) => lp.set({ page, ...keep, q: lp.get('q') })} />
          </>
        )}
      </Card>
      <Modal open={!!dialog} title={dialog ? TITLES[dialog.kind] : ''} onClose={() => setDialog(null)}>
        {dialog?.kind === 'move' && <MoveDialog variant={dialog.v} defaultLocation={loc ? Number(loc) : null} onDone={(msg) => { setDialog(null); setNotice(msg); reload() }} />}
        {dialog && dialog.kind !== 'move' && <StockDialog kind={dialog.kind} variant={dialog.v} defaultLocation={loc ? Number(loc) : null} onDone={(msg) => { setDialog(null); setNotice(msg); reload() }} />}
      </Modal>
    </>
  )
}
