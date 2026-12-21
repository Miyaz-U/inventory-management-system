import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { Alert, Button, Card, Input, PageHeader, Select } from '../components/ui.jsx'
import { useStore } from '../lib/store.jsx'
import { FormSkeleton } from '../components/Skeleton.jsx'
import { api } from '../lib/api.js'
import { useApi } from '../lib/useApi.js'

const NUMERIC = ['gst_slab_threshold', 'gst_rate_low', 'gst_rate_high', 'cashier_max_discount_pct', 'return_window_days', 'default_reorder_level']

export function validateSettings(f) {
  const e = {}
  if (!f.store_name.trim()) e.store_name = 'Store name is required.'
  if (f.gstin && !/^[0-9]{2}[A-Z0-9]{13}$/.test(f.gstin)) e.gstin = '15 characters, starting with the 2-digit state code.'
  if (!/^[A-Z0-9]{1,6}$/.test(f.invoice_prefix)) e.invoice_prefix = '1–6 capital letters or digits.'
  for (const k of ['gst_rate_low', 'gst_rate_high']) {
    const n = Number(f[k])
    if (f[k] === '' || Number.isNaN(n) || n < 0 || n > 28) e[k] = 'Between 0 and 28.'
  }
  const pct = Number(f.cashier_max_discount_pct)
  if (f.cashier_max_discount_pct === '' || Number.isNaN(pct) || pct < 0 || pct > 100) e.cashier_max_discount_pct = 'Between 0 and 100.'
  if (f.gst_slab_threshold === '' || Number(f.gst_slab_threshold) < 0) e.gst_slab_threshold = 'Zero or more.'
  for (const k of ['return_window_days', 'default_reorder_level']) {
    if (!/^\d+$/.test(String(f[k]))) e[k] = 'Whole number.'
  }
  if (f.upi_id && !/^[A-Za-z0-9._-]{2,}@[A-Za-z0-9]{2,}$/.test(f.upi_id)) e.upi_id = 'UPI ID like storename@okbank.'
  return e
}

export default function Settings() {
  const { data, error, loading } = useApi('/settings')
  const { stores } = useStore()
  const first = stores.find((s) => s.code === 'MAIN') ?? stores[0]
  const states = useApi('/replenishment/states')
  const [f, setF] = useState(null)
  const [errors, setErrors] = useState({})
  const [msg, setMsg] = useState(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    if (data) setF(Object.fromEntries(Object.entries(data).map(([k, v]) => [k, v ?? ''])))
  }, [data])

  if (loading || (!f && !error)) return <><PageHeader title="Store settings" /><FormSkeleton title="Store details" fields={8} label="Loading settings…" /></>
  if (error) return <><PageHeader title="Store settings" /><Alert>{error}</Alert></>

  const set = (k) => (e) => setF({ ...f, [k]: k === 'gstin' || k === 'invoice_prefix' ? e.target.value.toUpperCase() : e.target.value })

  async function submit(e) {
    e.preventDefault()
    const v = validateSettings(f)
    setErrors(v)
    setMsg(null)
    if (Object.keys(v).length) return
    setBusy(true)
    try {
      const body = { ...f }
      for (const k of ['return_window_days', 'default_reorder_level']) body[k] = Number(body[k])
      for (const k of NUMERIC.slice(0, 4)) body[k] = String(body[k])
      const saved = await api('/settings', { method: 'PUT', body })
      setF(Object.fromEntries(Object.entries(saved).map(([k, v]) => [k, v ?? ''])))
      setMsg({ type: 'success', text: 'Settings saved.' })
    } catch (err) {
      setMsg({ type: 'error', text: err.message })
    } finally {
      setBusy(false)
    }
  }

  return (
    <form onSubmit={submit} noValidate>
      <PageHeader title="Store settings" subtitle="Store details, GST and billing rules" actions={<Button type="submit" loading={busy}>Save settings</Button>} />
      {msg && <div className="mb-4"><Alert type={msg.type} onClose={() => setMsg(null)}>{msg.text}</Alert></div>}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <Card title="Store details">
          <div className="space-y-4">
            {stores.length > 1 && (
              <p className="text-sm text-slate-600" data-testid="settings-store-note">
                These details belong to the main store ({first.name}, {first.code}). Edit other stores on{' '}
                <Link to="/stores" className="font-medium text-brand-700 underline">Stores &amp; locations</Link>.
              </p>
            )}
            <Input label="Store name" value={f.store_name} error={errors.store_name} onChange={set('store_name')} />
            <Input label="Address" value={f.address} onChange={set('address')} />
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <Input label="Phone" value={f.phone} onChange={set('phone')} />
              <Input label="GSTIN" value={f.gstin} error={errors.gstin} onChange={set('gstin')} hint="Printed on invoices" />
            </div>
            <Input label="Invoice prefix" value={f.invoice_prefix} error={errors.invoice_prefix} onChange={set('invoice_prefix')} hint="Invoices are numbered PREFIX/FY/000001" />
            <Select
              label="Store state"
              value={f.state_code ?? ''}
              onChange={set('state_code')}
              options={[{ value: '', label: states.loading ? 'Loading…' : 'Not set' }, ...(states.data ?? []).map((s) => ({ value: s.code, label: s.name }))]}
            />
            <p className="-mt-3 text-xs text-slate-500">Used by replenishment to apply only festivals relevant to this state. Not set: only all-India entries apply.</p>
            <Input label="UPI ID (for payment QR)" value={f.upi_id ?? ''} error={errors.upi_id} onChange={set('upi_id')} hint="Shown as a QR at checkout. The cashier still confirms each payment in the UPI app." />
          </div>
        </Card>
        <Card title="GST (prices include tax)">
          <div className="space-y-4">
            <Input label="Slab threshold per unit (₹)" type="number" min="0" value={f.gst_slab_threshold} error={errors.gst_slab_threshold} onChange={set('gst_slab_threshold')} hint="Used when a product has no own GST rate." />
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <Input label="Rate up to threshold (%)" type="number" value={f.gst_rate_low} error={errors.gst_rate_low} onChange={set('gst_rate_low')} />
              <Input label="Rate above threshold (%)" type="number" value={f.gst_rate_high} error={errors.gst_rate_high} onChange={set('gst_rate_high')} />
            </div>
            <p className="text-xs text-amber-700">Please confirm GST rates with your tax advisor.</p>
          </div>
        </Card>
        <Card title="Billing and stock rules" className="lg:col-span-2">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
            <Input label="Cashier max discount (%)" type="number" value={f.cashier_max_discount_pct} error={errors.cashier_max_discount_pct} onChange={set('cashier_max_discount_pct')} />
            <Input label="Return window (days)" type="number" value={f.return_window_days} error={errors.return_window_days} onChange={set('return_window_days')} />
            <Input label="Default reorder level" type="number" value={f.default_reorder_level} error={errors.default_reorder_level} onChange={set('default_reorder_level')} />
          </div>
        </Card>
      </div>
    </form>
  )
}
