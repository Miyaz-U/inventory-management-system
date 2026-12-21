import { Pencil, Plus } from 'lucide-react'
import { useState } from 'react'
import { Alert, Badge, Button, Card, Input, Modal, PageHeader, Select } from '../components/ui.jsx'
import { ListSkeleton } from '../components/Skeleton.jsx'
import { api } from '../lib/api.js'
import { useAuth } from '../lib/auth.jsx'
import { useStore } from '../lib/store.jsx'

export const LOCATION_TYPES = [
  { value: 'retail_floor', label: 'Retail floor' },
  { value: 'backroom', label: 'Backroom' },
  { value: 'warehouse', label: 'Warehouse' },
  { value: 'other', label: 'Other' },
]
const typeLabel = (t) => (t === 'transit' ? 'In transit (system)' : (LOCATION_TYPES.find((x) => x.value === t)?.label ?? t))
const isSystem = (l) => l.is_system || l.type === 'transit'
const CODE_RE = /^[A-Za-z0-9][A-Za-z0-9_-]*$/
const STORE_FIELDS = ['name', 'address', 'phone', 'gstin', 'upi_id', 'state_code', 'invoice_prefix']

export function validateStore(f, isNew) {
  const e = {}
  if (isNew && (!CODE_RE.test(f.code) || f.code.length < 2 || f.code.length > 12)) e.code = '2–12 letters, digits, dash or underscore.'
  if (!f.name.trim()) e.name = 'Store name is required.'
  if (f.gstin && !/^[0-9]{2}[A-Z0-9]{13}$/.test(f.gstin)) e.gstin = '15 characters: 2 digits then 13 letters or digits.'
  if (f.upi_id && !/^[A-Za-z0-9._-]{2,}@[A-Za-z0-9]{2,}$/.test(f.upi_id)) e.upi_id = 'Looks like name@bank.'
  if (!/^[A-Z0-9]{1,6}$/.test(f.invoice_prefix)) e.invoice_prefix = '1–6 capital letters or digits.'
  return e
}

function StoreForm({ store, onDone, onCancel }) {
  const isNew = !store
  const [f, setF] = useState(() => ({
    code: '',
    location_name: 'Main stock',
    is_active: store?.is_active ?? true,
    ...Object.fromEntries(STORE_FIELDS.map((k) => [k, store?.[k] ?? (k === 'invoice_prefix' ? 'INV' : '')])),
  }))
  const [errors, setErrors] = useState({})
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value })

  async function submit(e) {
    e.preventDefault()
    const v = validateStore(f, isNew)
    setErrors(v)
    if (Object.keys(v).length) return
    setBusy(true)
    setError('')
    const body = Object.fromEntries(STORE_FIELDS.map((k) => [k, f[k]]))
    try {
      if (isNew) await api('/stores', { method: 'POST', body: { ...body, code: f.code, location_name: f.location_name } })
      else await api(`/stores/${store.id}`, { method: 'PATCH', body: { ...body, is_active: f.is_active } })
      onDone(isNew ? 'Store created with its first stock location.' : 'Store updated.')
    } catch (err) {
      setError(err.message)
      setBusy(false)
    }
  }

  return (
    <form onSubmit={submit} className="space-y-4" noValidate>
      {error && <Alert>{error}</Alert>}
      <div className="grid gap-4 sm:grid-cols-2">
        <Input label="Store code" value={isNew ? f.code : store.code} disabled={!isNew} error={errors.code} hint={isNew ? 'Cannot be changed later.' : undefined} onChange={(e) => setF({ ...f, code: e.target.value.toUpperCase() })} />
        <Input label="Store name" value={f.name} error={errors.name} onChange={set('name')} />
        <Input label="Address" value={f.address} onChange={set('address')} />
        <Input label="Phone" value={f.phone} onChange={set('phone')} />
        <Input label="GSTIN" value={f.gstin} error={errors.gstin} onChange={(e) => setF({ ...f, gstin: e.target.value.toUpperCase() })} />
        <Input label="UPI ID" value={f.upi_id} error={errors.upi_id} onChange={set('upi_id')} />
        <Input label="State code" value={f.state_code} hint="Two letters, e.g. KA. Used for regional festivals." onChange={(e) => setF({ ...f, state_code: e.target.value.toUpperCase() })} />
        <Input label="Invoice prefix" value={f.invoice_prefix} error={errors.invoice_prefix} onChange={(e) => setF({ ...f, invoice_prefix: e.target.value.toUpperCase() })} />
        {isNew && <Input label="First stock location" value={f.location_name} hint="Used for sales and receiving until you add more." onChange={set('location_name')} />}
      </div>
      {!isNew && (
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={f.is_active} onChange={(e) => setF({ ...f, is_active: e.target.checked })} className="size-4 accent-brand-600" />
          Active (open for sales and stock work)
        </label>
      )}
      <div className="flex justify-end gap-2 pt-2">
        <Button type="button" variant="secondary" onClick={onCancel}>Cancel</Button>
        <Button type="submit" loading={busy}>{isNew ? 'Create store' : 'Save changes'}</Button>
      </div>
    </form>
  )
}

function LocationForm({ store, location, onDone, onCancel }) {
  const isNew = !location
  const [f, setF] = useState({
    code: '',
    name: location?.name ?? '',
    type: location?.type ?? 'retail_floor',
    is_active: location?.is_active ?? true,
    is_sales_location: location?.is_sales_location ?? false,
    is_receiving_location: location?.is_receiving_location ?? false,
  })
  const [errors, setErrors] = useState({})
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const flag = (k) => (e) => setF({ ...f, [k]: e.target.checked })

  async function submit(e) {
    e.preventDefault()
    const v = {}
    if (isNew && (!CODE_RE.test(f.code) || f.code.length < 2 || f.code.length > 20)) v.code = '2–20 letters, digits, dash or underscore.'
    if (!f.name.trim()) v.name = 'Location name is required.'
    setErrors(v)
    if (Object.keys(v).length) return
    setBusy(true)
    setError('')
    const body = { name: f.name, type: f.type, is_sales_location: f.is_sales_location, is_receiving_location: f.is_receiving_location }
    try {
      if (isNew) await api(`/stores/${store.id}/locations`, { method: 'POST', body: { ...body, code: f.code } })
      else await api(`/locations/${location.id}`, { method: 'PATCH', body: { ...body, is_active: f.is_active } })
      onDone(isNew ? 'Stock location added.' : 'Stock location updated.')
    } catch (err) {
      setError(err.message)
      setBusy(false)
    }
  }

  // The store must always keep one sales and one receiving location: move the flag by ticking it on another location.
  const lockSales = !isNew && location.is_sales_location
  const lockReceiving = !isNew && location.is_receiving_location
  return (
    <form onSubmit={submit} className="space-y-4" noValidate>
      {error && <Alert>{error}</Alert>}
      <p className="text-sm text-slate-600">Store: <strong>{store.name}</strong> ({store.code})</p>
      <div className="grid gap-4 sm:grid-cols-2">
        <Input label="Location code" value={isNew ? f.code : location.code} disabled={!isNew} error={errors.code} onChange={(e) => setF({ ...f, code: e.target.value.toUpperCase() })} />
        <Input label="Location name" value={f.name} error={errors.name} onChange={(e) => setF({ ...f, name: e.target.value })} />
        <Select label="Type" value={f.type} options={LOCATION_TYPES} onChange={(e) => setF({ ...f, type: e.target.value })} />
      </div>
      <div className="space-y-2 text-sm">
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={f.is_sales_location} disabled={lockSales} onChange={flag('is_sales_location')} className="size-4 accent-brand-600" />
          POS sells from this location
        </label>
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={f.is_receiving_location} disabled={lockReceiving} onChange={flag('is_receiving_location')} className="size-4 accent-brand-600" />
          Purchases are received here by default
        </label>
        {!isNew && (
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={f.is_active} onChange={flag('is_active')} className="size-4 accent-brand-600" />
            Active
          </label>
        )}
        {(lockSales || lockReceiving) && (
          <p className="text-xs text-slate-500">Each store keeps one sales and one receiving location. To move a role, tick it on another location.</p>
        )}
      </div>
      <div className="flex justify-end gap-2 pt-2">
        <Button type="button" variant="secondary" onClick={onCancel}>Cancel</Button>
        <Button type="submit" loading={busy}>{isNew ? 'Add location' : 'Save changes'}</Button>
      </div>
    </form>
  )
}

function StoreCard({ store, isAdmin, onEditStore, onLocation }) {
  return (
    <Card
      title={
        <span className="flex flex-wrap items-center gap-2">
          {store.name} <span className="text-sm font-normal text-slate-500">({store.code})</span>
          {store.is_active ? <Badge color="green">Active</Badge> : <Badge color="red">Inactive</Badge>}
        </span>
      }
      action={
        <div className="flex gap-1">
          {isAdmin && (
            <Button variant="ghost" className="px-2" onClick={() => onEditStore(store)} aria-label={`Edit store ${store.code}`}>
              <Pencil className="size-4" aria-hidden />
            </Button>
          )}
          <Button variant="secondary" onClick={() => onLocation(store, null)}>
            <Plus className="size-4" aria-hidden /> Location
          </Button>
        </div>
      }
    >
      <p className="mb-3 text-sm text-slate-600">
        {[store.address, store.phone, store.gstin && `GSTIN ${store.gstin}`, store.state_code && `State ${store.state_code}`, `Invoices ${store.invoice_prefix}/…`]
          .filter(Boolean)
          .join(' · ')}
      </p>
      <div className="overflow-x-auto">
        <table className="min-w-full text-sm">
          <thead>
            <tr className="text-left text-xs uppercase tracking-wide text-slate-500">
              <th className="pb-2 font-medium">Location</th>
              <th className="pb-2 font-medium">Code</th>
              <th className="hidden pb-2 font-medium sm:table-cell">Type</th>
              <th className="pb-2 font-medium">Role</th>
              <th className="pb-2 font-medium">Status</th>
              <th className="pb-2" />
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {store.locations.map((l) => (
              <tr key={l.id}>
                <td className="py-2 font-medium text-slate-900">{l.name}</td>
                <td className="py-2 text-slate-600">{l.code}</td>
                <td className="hidden py-2 text-slate-600 sm:table-cell">{typeLabel(l.type)}</td>
                <td className="py-2">
                  <span className="flex flex-wrap gap-1">
                    {l.is_sales_location && <Badge color="brand">Sales</Badge>}
                    {l.is_receiving_location && <Badge color="blue">Receiving</Badge>}
                    {isSystem(l) && <Badge color="slate">System</Badge>}
                  </span>
                  {isSystem(l) && <span className="mt-1 block text-xs text-slate-500">Holds stock sent from other stores until it is received</span>}
                </td>
                <td className="py-2">{l.is_active ? <Badge color="green">Active</Badge> : <Badge color="red">Inactive</Badge>}</td>
                <td className="py-2 text-right">
                  {!isSystem(l) && (
                    <Button variant="ghost" className="px-2" onClick={() => onLocation(store, l)} aria-label={`Edit location ${l.code}`}>
                      <Pencil className="size-4" aria-hidden />
                    </Button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  )
}

export default function Stores() {
  const { user } = useAuth()
  const { stores, ready, reload } = useStore()
  const isAdmin = user.role === 'admin'
  const [editing, setEditing] = useState(null) // { kind: 'store', store } | { kind: 'location', store, location }
  const [notice, setNotice] = useState('')

  const done = async (msg) => {
    setEditing(null)
    setNotice(msg)
    await reload()
  }

  return (
    <>
      <PageHeader
        title="Stores & locations"
        subtitle={isAdmin ? 'Stores, their details and stock locations' : 'Stock locations in your stores'}
        actions={isAdmin && <Button onClick={() => setEditing({ kind: 'store', store: null })}><Plus className="size-4" aria-hidden /> Add store</Button>}
      />
      {notice && <div className="mb-4"><Alert type="success" onClose={() => setNotice('')}>{notice}</Alert></div>}
      {!ready ? (
        <Card><ListSkeleton label="Loading stores…" /></Card>
      ) : stores.length === 0 ? (
        <Alert>Stores could not be loaded.</Alert>
      ) : (
        <div className="space-y-6">
          {stores.map((s) => (
            <StoreCard
              key={s.id}
              store={s}
              isAdmin={isAdmin}
              onEditStore={(store) => setEditing({ kind: 'store', store })}
              onLocation={(store, location) => setEditing({ kind: 'location', store, location })}
            />
          ))}
        </div>
      )}
      <Modal
        open={editing !== null}
        title={editing?.kind === 'store' ? (editing.store ? 'Edit store' : 'Add store') : editing?.location ? 'Edit stock location' : 'Add stock location'}
        onClose={() => setEditing(null)}
      >
        {editing?.kind === 'store' && <StoreForm store={editing.store} onDone={done} onCancel={() => setEditing(null)} />}
        {editing?.kind === 'location' && <LocationForm store={editing.store} location={editing.location} onDone={done} onCancel={() => setEditing(null)} />}
      </Modal>
    </>
  )
}
