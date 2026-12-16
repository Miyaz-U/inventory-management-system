import { useEffect, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { Alert, Button, Card, Input, PageHeader, Select } from '../components/ui.jsx'
import { FormSkeleton } from '../components/Skeleton.jsx'
import { api } from '../lib/api.js'
import { useApi } from '../lib/useApi.js'

const GENDERS = ['men', 'women', 'unisex', 'boys', 'girls'].map((g) => ({ value: g, label: g[0].toUpperCase() + g.slice(1) }))
const UNITS = [{ value: 'pcs', label: 'Pieces' }, { value: 'pair', label: 'Pair' }, { value: 'set', label: 'Set' }, { value: 'm', label: 'Metre (decimals allowed)' }]
const EMPTY = { style_code: '', name: '', brand_id: '', category_id: '', gender: 'unisex', unit: 'pcs', description: '', mrp: '', selling_price: '', cost_price: '0', gst_rate: '', is_active: true }

export function validateProduct(f, isNew) {
  const e = {}
  if (isNew && !/^[A-Za-z0-9-]{2,40}$/.test(f.style_code)) e.style_code = '2–40 letters, digits or dashes.'
  if (!f.name.trim()) e.name = 'Name is required.'
  const num = (k, max = 1e7) => f[k] !== '' && !Number.isNaN(Number(f[k])) && Number(f[k]) >= 0 && Number(f[k]) <= max
  if (!num('mrp')) e.mrp = 'Enter a valid MRP.'
  if (!num('selling_price')) e.selling_price = 'Enter a valid price.'
  else if (num('mrp') && Number(f.selling_price) > Number(f.mrp)) e.selling_price = 'Cannot be more than MRP.'
  if (!num('cost_price')) e.cost_price = 'Enter a valid cost.'
  if (f.gst_rate !== '' && !num('gst_rate', 28)) e.gst_rate = 'Between 0 and 28, or leave empty.'
  return e
}

export default function ProductForm() {
  const { id } = useParams()
  const isNew = !id
  const navigate = useNavigate()
  const brands = useApi('/brands?active_only=true')
  const cats = useApi('/categories?active_only=true')
  const [f, setF] = useState(isNew ? EMPTY : null)
  const [errors, setErrors] = useState({})
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    if (isNew) return
    api(`/products/${id}`)
      .then((p) => setF(Object.fromEntries(Object.keys(EMPTY).map((k) => [k, p[k] ?? '']))))
      .catch((e) => setError(e.message))
  }, [id, isNew])

  if (!f) return <><PageHeader title="Edit product" />{error ? <Alert>{error}</Alert> : <FormSkeleton title="Product details" label="Loading product…" />}</>
  const set = (k) => (e) => setF({ ...f, [k]: e.target.type === 'checkbox' ? e.target.checked : e.target.value })

  async function submit(e) {
    e.preventDefault()
    const v = validateProduct(f, isNew)
    setErrors(v)
    if (Object.keys(v).length) return
    setBusy(true)
    setError('')
    const body = { ...f, brand_id: f.brand_id ? Number(f.brand_id) : null, category_id: f.category_id ? Number(f.category_id) : null, gst_rate: f.gst_rate === '' ? null : String(f.gst_rate) }
    for (const k of ['mrp', 'selling_price', 'cost_price']) body[k] = String(body[k])
    if (!isNew) delete body.style_code
    try {
      const p = await api(isNew ? '/products' : `/products/${id}`, { method: isNew ? 'POST' : 'PATCH', body })
      navigate(`/products/${p.id}`, { state: { notice: isNew ? 'Product created. Now add its sizes and colours.' : 'Product saved.' } })
    } catch (err) {
      setError(err.message)
      setBusy(false)
    }
  }

  const opts = (r, label) => [{ value: '', label }, ...(r.data ?? []).map((x) => ({ value: x.id, label: x.name }))]
  return (
    <form onSubmit={submit} noValidate>
      <PageHeader
        title={isNew ? 'New product' : 'Edit product'}
        actions={<><Button type="button" variant="secondary" onClick={() => navigate(-1)}>Cancel</Button><Button type="submit" loading={busy}>{isNew ? 'Create product' : 'Save'}</Button></>}
      />
      {error && <div className="mb-4"><Alert>{error}</Alert></div>}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        <Card title="Details" className="lg:col-span-2">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Input label="Style code" value={f.style_code} disabled={!isNew} error={errors.style_code} onChange={set('style_code')} hint="Used to build SKUs, e.g. TSH100" />
            <Input label="Product name" value={f.name} error={errors.name} onChange={set('name')} />
            <Select label="Brand" value={f.brand_id} options={opts(brands, 'No brand')} onChange={set('brand_id')} />
            <Select label="Category" value={f.category_id} options={opts(cats, 'No category')} onChange={set('category_id')} />
            <Select label="Gender" value={f.gender} options={GENDERS} onChange={set('gender')} />
            <Select label="Unit" value={f.unit} options={UNITS} onChange={set('unit')} />
            <div className="sm:col-span-2">
              <label htmlFor="desc" className="block text-sm font-medium text-slate-700">Description</label>
              <textarea id="desc" rows={3} value={f.description} onChange={set('description')} className="mt-1 block w-full rounded-lg border-0 px-3 py-2 text-sm ring-1 ring-field placeholder:text-slate-500 focus:ring-2 focus:ring-brand-500 focus:outline-none" />
            </div>
          </div>
        </Card>
        <Card title="Pricing">
          <div className="space-y-4">
            <Input label="MRP (₹)" type="number" min="0" step="0.01" value={f.mrp} error={errors.mrp} onChange={set('mrp')} />
            <Input label="Selling price (₹)" type="number" min="0" step="0.01" value={f.selling_price} error={errors.selling_price} onChange={set('selling_price')} hint="GST inclusive; cannot exceed MRP" />
            <Input label="Purchase cost (₹)" type="number" min="0" step="0.01" value={f.cost_price} error={errors.cost_price} onChange={set('cost_price')} hint="Starting cost for new variants" />
            <Input label="GST rate (%)" type="number" min="0" max="28" value={f.gst_rate} error={errors.gst_rate} onChange={set('gst_rate')} hint="Leave empty to use the store's slab rule" />
            <label className="flex items-center gap-2 text-sm"><input type="checkbox" className="size-4 accent-brand-600" checked={f.is_active} onChange={set('is_active')} /> Active</label>
          </div>
        </Card>
      </div>
    </form>
  )
}
