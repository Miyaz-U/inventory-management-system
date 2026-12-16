import { Pencil, Plus, Printer } from 'lucide-react'
import { useState } from 'react'
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom'
import { Table, Td } from '../components/widgets.jsx'
import { Alert, Badge, Button, Card, EmptyState, Input, Modal, PageHeader } from '../components/ui.jsx'
import { DetailSkeleton } from '../components/Skeleton.jsx'
import { api } from '../lib/api.js'
import { useAuth } from '../lib/auth.jsx'
import { formatINR, formatNumber, toNumber } from '../lib/format.js'
import { useApi } from '../lib/useApi.js'

export const SIZE_PRESETS = {
  'Apparel (XS–XXL)': ['XS', 'S', 'M', 'L', 'XL', 'XXL'],
  'Waist (28–40)': ['28', '30', '32', '34', '36', '38', '40'],
  'Footwear UK (6–11)': ['6', '7', '8', '9', '10', '11'],
  'Free size': ['Free'],
}
export const splitList = (s) => s.split(',').map((x) => x.trim()).filter(Boolean)

function GenerateVariants({ product, onDone }) {
  const [sizes, setSizes] = useState('')
  const [colors, setColors] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const s = splitList(sizes)
  const c = splitList(colors)

  async function submit(e) {
    e.preventDefault()
    if (!s.length || !c.length) return setError('Enter at least one size and one colour.')
    setBusy(true)
    try {
      const created = await api(`/products/${product.id}/variants`, { method: 'POST', body: { sizes: s, colors: c } })
      onDone(created.length ? `${created.length} variant(s) created.` : 'All these combinations already exist.')
    } catch (err) {
      setError(err.message)
      setBusy(false)
    }
  }
  return (
    <form onSubmit={submit} className="space-y-4" noValidate>
      {error && <Alert>{error}</Alert>}
      <div>
        <Input label="Sizes (comma separated)" value={sizes} onChange={(e) => setSizes(e.target.value)} placeholder="S, M, L, XL" />
        <div className="mt-2 flex flex-wrap gap-1.5">
          {Object.entries(SIZE_PRESETS).map(([name, list]) => (
            <button key={name} type="button" onClick={() => setSizes(list.join(', '))} className="rounded-full bg-slate-100 px-2.5 py-1 text-xs text-slate-700 hover:bg-slate-200">{name}</button>
          ))}
        </div>
      </div>
      <Input label="Colours (comma separated)" value={colors} onChange={(e) => setColors(e.target.value)} placeholder="Black, White, Navy" />
      {s.length > 0 && c.length > 0 && (
        <p className="rounded-lg bg-slate-50 p-3 text-sm text-slate-600">
          Creates up to <strong>{s.length * c.length}</strong> variants ({s.length} sizes × {c.length} colours), each with its own SKU and barcode. Existing combinations are skipped.
        </p>
      )}
      <div className="flex justify-end"><Button type="submit" loading={busy}>Generate variants</Button></div>
    </form>
  )
}

function EditVariant({ variant, mrp, onDone }) {
  const [f, setF] = useState({ barcode: variant.barcode, price_override: variant.price_override ?? '', reorder_level: toNumber(variant.reorder_level), is_active: variant.is_active })
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  async function submit(e) {
    e.preventDefault()
    if (f.price_override !== '' && Number(f.price_override) > toNumber(mrp)) return setError('Price cannot be more than MRP.')
    if (!/^\d{8,14}$/.test(f.barcode)) return setError('Barcode must be 8–14 digits.')
    setBusy(true)
    try {
      await api(`/variants/${variant.id}`, { method: 'PATCH', body: { barcode: f.barcode, price_override: f.price_override === '' ? null : String(f.price_override), reorder_level: String(f.reorder_level), is_active: f.is_active } })
      onDone('Variant updated.')
    } catch (err) {
      setError(err.message)
      setBusy(false)
    }
  }
  return (
    <form onSubmit={submit} className="space-y-4" noValidate>
      {error && <Alert>{error}</Alert>}
      <Input label="Barcode" value={f.barcode} onChange={(e) => setF({ ...f, barcode: e.target.value.trim() })} hint="Use the supplier's EAN if the item has one" />
      <Input label="Price override (₹)" type="number" min="0" value={f.price_override} onChange={(e) => setF({ ...f, price_override: e.target.value })} hint="Empty = product selling price" />
      <Input label="Reorder level" type="number" min="0" value={f.reorder_level} onChange={(e) => setF({ ...f, reorder_level: e.target.value })} />
      <label className="flex items-center gap-2 text-sm"><input type="checkbox" className="size-4 accent-brand-600" checked={f.is_active} onChange={(e) => setF({ ...f, is_active: e.target.checked })} /> Active (sellable)</label>
      <div className="flex justify-end"><Button type="submit" loading={busy}>Save variant</Button></div>
    </form>
  )
}

export default function ProductDetail() {
  const { id } = useParams()
  const { user } = useAuth()
  const navigate = useNavigate()
  const location = useLocation()
  const { data: p, error, loading, reload } = useApi(`/products/${id}`)
  const [modal, setModal] = useState(null)
  const [notice, setNotice] = useState(location.state?.notice ?? '')
  const canEdit = user.role !== 'cashier'

  if (loading && !p) return <DetailSkeleton head={['SKU', 'Size', 'Colour', { label: 'Price', right: true }, { label: 'Stock', right: true }]} label="Loading product…" />
  if (error) return <Alert>{error}</Alert>
  const done = (msg) => {
    setModal(null)
    setNotice(msg)
    reload()
  }
  const totalStock = p.variants.reduce((s, v) => s + toNumber(v.stock_qty), 0)

  return (
    <>
      <PageHeader
        title={p.name}
        subtitle={`${p.style_code} · ${p.brand?.name ?? 'No brand'} · ${p.category?.name ?? 'No category'} · ${p.gender}`}
        actions={canEdit && (
          <>
            <Button variant="secondary" onClick={() => navigate(`/labels?product=${p.id}`)} disabled={!p.variants.length}><Printer className="size-4" aria-hidden /> Labels</Button>
            <Link to={`/products/${p.id}/edit`}><Button variant="secondary"><Pencil className="size-4" aria-hidden /> Edit</Button></Link>
            <Button onClick={() => setModal({ type: 'generate' })}><Plus className="size-4" aria-hidden /> Add variants</Button>
          </>
        )}
      />
      {notice && <div className="mb-4"><Alert type="success" onClose={() => setNotice('')}>{notice}</Alert></div>}
      <div className="mb-6 grid grid-cols-2 gap-4 lg:grid-cols-5">
        {[['MRP', formatINR(p.mrp)], ['Selling price', formatINR(p.selling_price)], ['GST', p.gst_rate ? `${toNumber(p.gst_rate)}%` : 'Slab rule'], ['Variants', p.variants.length], ['Total stock', formatNumber(totalStock)]].map(([k, v]) => (
          <div key={k} className="rounded-xl bg-white p-4 ring-1 ring-slate-200"><p className="text-xs text-slate-500">{k}</p><p className="mt-1 font-semibold">{v}</p></div>
        ))}
      </div>
      <Card title="Variants" action={!p.is_active && <Badge color="red">Product inactive</Badge>}>
        <Table
          head={['Size', 'Colour', 'SKU', 'Barcode', { label: 'Price', right: true }, { label: 'Avg cost', right: true }, { label: 'Stock', right: true }, { label: 'Reorder at', right: true }, '', '']}
          empty={!p.variants.length && <EmptyState>No variants yet. Use “Add variants” to create sizes and colours.</EmptyState>}
        >
          {p.variants.map((v) => {
            const low = toNumber(v.stock_qty) <= toNumber(v.reorder_level)
            return (
              <tr key={v.id}>
                <Td className="font-medium">{v.size}</Td>
                <Td>{v.color}</Td>
                <Td className="font-mono text-xs">{v.sku}</Td>
                <Td className="font-mono text-xs">{v.barcode}</Td>
                <Td right>{formatINR(v.price)}</Td>
                <Td right>{canEdit ? formatINR(v.avg_cost) : '—'}</Td>
                <Td right className={low ? 'font-semibold text-amber-700' : ''}>{formatNumber(v.stock_qty)}</Td>
                <Td right>{formatNumber(v.reorder_level)}</Td>
                <Td>{!v.is_active ? <Badge color="red">Inactive</Badge> : low ? <Badge color="amber">Low</Badge> : null}</Td>
                <Td>{canEdit && <Button variant="ghost" className="px-2" aria-label={`Edit ${v.sku}`} onClick={() => setModal({ type: 'edit', variant: v })}><Pencil className="size-4" aria-hidden /></Button>}</Td>
              </tr>
            )
          })}
        </Table>
      </Card>
      <Modal open={modal?.type === 'generate'} title="Add sizes and colours" onClose={() => setModal(null)}>
        <GenerateVariants product={p} onDone={done} />
      </Modal>
      <Modal open={modal?.type === 'edit'} title={`Edit ${modal?.variant?.sku ?? ''}`} onClose={() => setModal(null)}>
        {modal?.variant && <EditVariant variant={modal.variant} mrp={p.mrp} onDone={done} />}
      </Modal>
    </>
  )
}
