import { Pencil, Plus } from 'lucide-react'
import { useState } from 'react'
import { Pagination, SearchBox, Table, Td } from '../components/widgets.jsx'
import { Alert, Badge, Button, Card, EmptyState, Input, Modal, PageHeader, Spinner } from '../components/ui.jsx'
import { api } from '../lib/api.js'
import { qs, useListParams } from '../lib/hooks.js'
import { useApi } from '../lib/useApi.js'

export function validateSupplier(f) {
  const e = {}
  if (!f.name.trim()) e.name = 'Name is required.'
  if (f.phone && !/^[0-9+ -]{6,20}$/.test(f.phone)) e.phone = 'Digits, spaces, + or - only.'
  if (f.email && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(f.email)) e.email = 'Enter a valid email.'
  if (f.gstin && !/^[0-9]{2}[A-Z0-9]{13}$/.test(f.gstin)) e.gstin = '15 characters, starting with the state code.'
  return e
}

function SupplierForm({ supplier, onDone }) {
  const [f, setF] = useState({ name: '', phone: '', email: '', gstin: '', address: '', is_active: true, ...supplier })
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
    const body = { name: f.name.trim(), phone: f.phone, email: f.email, gstin: f.gstin, address: f.address, is_active: f.is_active }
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
      {supplier && <label className="flex items-center gap-2 text-sm"><input type="checkbox" className="size-4 accent-brand-600" checked={f.is_active} onChange={set('is_active')} /> Active</label>}
      <div className="flex justify-end"><Button type="submit" loading={busy}>{supplier ? 'Save' : 'Add supplier'}</Button></div>
    </form>
  )
}

export default function Suppliers() {
  const lp = useListParams()
  const { data, error, loading, reload } = useApi(`/suppliers${qs({ q: lp.get('q'), page: lp.page, page_size: 25 })}`)
  const [editing, setEditing] = useState(null)
  const [notice, setNotice] = useState('')
  return (
    <>
      <PageHeader title="Suppliers" subtitle="Vendors you buy stock from" actions={<Button onClick={() => setEditing('new')}><Plus className="size-4" aria-hidden /> Add supplier</Button>} />
      {notice && <div className="mb-4"><Alert type="success" onClose={() => setNotice('')}>{notice}</Alert></div>}
      <Card>
        <div className="mb-4"><SearchBox value={lp.get('q')} onChange={(q) => lp.set({ q })} placeholder="Name, phone or GSTIN" label="Search suppliers" /></div>
        {error ? <Alert>{error}</Alert> : loading && !data ? <Spinner /> : (
          <>
            <Table head={['Name', 'Phone', { label: 'Email', className: 'hidden md:table-cell' }, { label: 'GSTIN', className: 'hidden lg:table-cell' }, 'Status', '']} empty={data.items.length === 0 && <EmptyState>No suppliers yet.</EmptyState>}>
              {data.items.map((s) => (
                <tr key={s.id}>
                  <Td className="font-medium">{s.name}</Td>
                  <Td>{s.phone || '—'}</Td>
                  <Td className="hidden md:table-cell">{s.email || '—'}</Td>
                  <Td className="hidden font-mono text-xs lg:table-cell">{s.gstin || '—'}</Td>
                  <Td>{s.is_active ? <Badge color="green">Active</Badge> : <Badge color="red">Inactive</Badge>}</Td>
                  <Td right><Button variant="ghost" className="px-2" aria-label={`Edit ${s.name}`} onClick={() => setEditing(s)}><Pencil className="size-4" aria-hidden /></Button></Td>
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
    </>
  )
}
