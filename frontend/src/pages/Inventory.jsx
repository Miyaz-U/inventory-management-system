import { ArrowDownToLine, ArrowUpFromLine, SlidersHorizontal } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Pagination, SearchBox, Table, Td } from '../components/widgets.jsx'
import { Alert, Badge, Button, Card, EmptyState, Input, Modal, PageHeader, Select } from '../components/ui.jsx'
import { TableSkeleton } from '../components/Skeleton.jsx'
import { api } from '../lib/api.js'
import { formatINR, formatNumber, toNumber } from '../lib/format.js'
import { qs, useListParams } from '../lib/hooks.js'
import { useApi } from '../lib/useApi.js'

const OUT_REASONS = [
  { value: 'damaged', label: 'Damaged' },
  { value: 'lost', label: 'Lost / missing' },
  { value: 'returned_to_supplier', label: 'Returned to supplier' },
  { value: 'internal_use', label: 'Internal use / display' },
  { value: 'other', label: 'Other' },
]
const TITLES = { in: 'Stock in', out: 'Stock out', adjust: 'Adjust to physical count' }

export function validateStock(kind, f, unit) {
  const n = Number(kind === 'adjust' ? f.counted_qty : f.quantity)
  const raw = kind === 'adjust' ? f.counted_qty : f.quantity
  if (raw === '' || Number.isNaN(n)) return 'Enter a quantity.'
  if (kind === 'adjust' ? n < 0 : n <= 0) return kind === 'adjust' ? 'Counted quantity cannot be negative.' : 'Quantity must be more than zero.'
  if (unit !== 'm' && !Number.isInteger(n)) return 'Whole numbers only for this unit.'
  if (kind === 'in' && f.unit_cost !== '' && (Number.isNaN(Number(f.unit_cost)) || Number(f.unit_cost) < 0)) return 'Cost must be zero or more.'
  return ''
}

export function StockDialog({ kind, variant, onDone }) {
  const [f, setF] = useState({ quantity: '', unit_cost: '', reason: kind === 'out' ? 'damaged' : '', note: '', counted_qty: toNumber(variant.stock_qty) })
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value })

  async function submit(e) {
    e.preventDefault()
    const v = validateStock(kind, f, variant.unit)
    if (v) return setError(v)
    if (kind === 'out' && Number(f.quantity) > toNumber(variant.stock_qty)) return setError(`Only ${formatNumber(variant.stock_qty)} in stock.`)
    setBusy(true)
    const [path, body] = {
      in: ['/inventory/stock-in', { variant_id: variant.id, quantity: String(f.quantity), unit_cost: f.unit_cost === '' ? null : String(f.unit_cost), reason: f.reason }],
      out: ['/inventory/stock-out', { variant_id: variant.id, quantity: String(f.quantity), reason: f.reason, note: f.note }],
      adjust: ['/inventory/adjust', { variant_id: variant.id, counted_qty: String(f.counted_qty), reason: f.reason || 'Physical count' }],
    }[kind]
    try {
      const updated = await api(path, { method: 'POST', body })
      onDone(`${variant.sku}: stock is now ${formatNumber(updated.stock_qty)}.`)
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


const STOCK_HEAD = ['Product', 'Variant', { label: 'SKU', className: 'hidden md:table-cell' }, { label: 'Avg cost', right: true, className: 'hidden sm:table-cell' }, { label: 'Stock', right: true }, { label: 'Reorder at', right: true, className: 'hidden sm:table-cell' }, '', { label: 'Actions', right: true }]

export default function Inventory() {
  const lp = useListParams()
  const low = lp.get('low') === '1'
  const { data, error, loading, reload } = useApi(`/inventory${qs({ q: lp.get('q'), low_only: low, page: lp.page, page_size: 25 })}`)
  const [dialog, setDialog] = useState(null)
  const [notice, setNotice] = useState('')

  return (
    <>
      <PageHeader title="Stock" subtitle="Current stock for every size and colour" />
      {notice && <div className="mb-4"><Alert type="success" onClose={() => setNotice('')}>{notice}</Alert></div>}
      <Card>
        <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <SearchBox value={lp.get('q')} onChange={(q) => lp.set({ q, low: low ? 1 : '' })} placeholder="Product, SKU or barcode" label="Search stock" />
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" className="size-4 accent-brand-600" checked={low} onChange={(e) => lp.set({ low: e.target.checked ? 1 : '' })} />
            Low stock only
          </label>
        </div>
        {error ? <Alert>{error}</Alert> : loading ? <TableSkeleton head={STOCK_HEAD} /> : (
          <>
            <Table
              head={STOCK_HEAD}
              empty={data.items.length === 0 && <EmptyState>{low ? 'No low-stock items.' : 'No stock items found.'}</EmptyState>}
            >
              {data.items.map((v) => {
                const isLow = toNumber(v.stock_qty) <= toNumber(v.reorder_level)
                return (
                  <tr key={v.id}>
                    <Td><Link to={`/products/${v.product_id}`} className="font-medium hover:text-brand-600">{v.product_name}</Link></Td>
                    <Td>{v.size} · {v.color}</Td>
                    <Td className="hidden font-mono text-xs md:table-cell">{v.sku}</Td>
                    <Td right className="hidden sm:table-cell">{formatINR(v.avg_cost)}</Td>
                    <Td right className={`font-semibold ${isLow ? 'text-amber-700' : ''}`}>{formatNumber(v.stock_qty)}</Td>
                    <Td right className="hidden sm:table-cell">{formatNumber(v.reorder_level)}</Td>
                    <Td>{toNumber(v.stock_qty) === 0 ? <Badge color="red">Out</Badge> : isLow && <Badge color="amber">Low</Badge>}</Td>
                    <Td right className="whitespace-nowrap">
                      <button className="rounded p-1.5 text-emerald-700 hover:bg-emerald-50" aria-label={`Stock in ${v.sku}`} title="Stock in" onClick={() => setDialog({ kind: 'in', v })}><ArrowDownToLine className="size-4" /></button>
                      <button className="rounded p-1.5 text-red-700 hover:bg-red-50" aria-label={`Stock out ${v.sku}`} title="Stock out" onClick={() => setDialog({ kind: 'out', v })}><ArrowUpFromLine className="size-4" /></button>
                      <button className="rounded p-1.5 text-slate-700 hover:bg-slate-100" aria-label={`Adjust ${v.sku}`} title="Adjust" onClick={() => setDialog({ kind: 'adjust', v })}><SlidersHorizontal className="size-4" /></button>
                    </Td>
                  </tr>
                )
              })}
            </Table>
            <Pagination page={data.page} pageSize={data.page_size} total={data.total} onPage={(page) => lp.set({ page, low: low ? 1 : '', q: lp.get('q') })} />
          </>
        )}
      </Card>
      <Modal open={!!dialog} title={dialog ? TITLES[dialog.kind] : ''} onClose={() => setDialog(null)}>
        {dialog && <StockDialog kind={dialog.kind} variant={dialog.v} onDone={(msg) => { setDialog(null); setNotice(msg); reload() }} />}
      </Modal>
    </>
  )
}
