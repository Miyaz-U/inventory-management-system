import { Pencil, Plus } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Alert, Badge, Button, Card, EmptyState, Input, Modal, PageHeader } from '../components/ui.jsx'
import { ListSkeleton, TableSkeleton } from '../components/Skeleton.jsx'
import { Pagination, SearchBox, Table, Td } from '../components/widgets.jsx'
import { api } from '../lib/api.js'
import { formatDate, formatDateTime, formatINR } from '../lib/format.js'
import { qs, useListParams } from '../lib/hooks.js'
import { useApi } from '../lib/useApi.js'
import { SALE_STATUS } from './Sales.jsx'

export function validateCustomer(f) {
  const e = {}
  if (!/^[6-9]\d{9}$/.test(f.phone)) e.phone = '10-digit Indian mobile number.'
  if (!f.name.trim()) e.name = 'Name is required.'
  if (f.email && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(f.email)) e.email = 'Enter a valid email.'
  return e
}

function CustomerForm({ initial, onSaved, onClose }) {
  const [f, setF] = useState({ phone: initial?.phone ?? '', name: initial?.name ?? '', email: initial?.email ?? '' })
  const [errors, setErrors] = useState({})
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  async function submit(e) {
    e.preventDefault()
    const v = validateCustomer(f)
    setErrors(v)
    if (Object.keys(v).length) return
    setBusy(true)
    try {
      const saved = await api(initial ? `/customers/${initial.id}` : '/customers', { method: initial ? 'PUT' : 'POST', body: f })
      onSaved(saved)
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <Modal open title={initial ? 'Edit customer' : 'New customer'} onClose={onClose}>
      <form onSubmit={submit} className="space-y-4" noValidate>
        {error && <Alert>{error}</Alert>}
        <Input label="Mobile number" inputMode="numeric" value={f.phone} error={errors.phone} onChange={(e) => setF({ ...f, phone: e.target.value.replace(/\D/g, '').slice(0, 10) })} />
        <Input label="Name" value={f.name} error={errors.name} onChange={(e) => setF({ ...f, name: e.target.value })} maxLength={120} />
        <Input label="Email (optional)" type="email" value={f.email} error={errors.email} onChange={(e) => setF({ ...f, email: e.target.value })} maxLength={120} />
        <div className="flex justify-end gap-2">
          <Button type="button" variant="secondary" onClick={onClose}>Cancel</Button>
          <Button type="submit" loading={busy}>Save</Button>
        </div>
      </form>
    </Modal>
  )
}

function History({ customer, onClose }) {
  const { data, error } = useApi(`/customers/${customer.id}/sales`)
  return (
    <Modal open title={`${customer.name} — purchases`} onClose={onClose}>
      {error ? <Alert>{error}</Alert> : !data ? <ListSkeleton items={4} label="Loading purchases…" /> : data.length === 0 ? <EmptyState>No purchases yet.</EmptyState> : (
        <ul className="divide-y divide-slate-100 text-sm">
          {data.map((s) => {
            const [label, color] = SALE_STATUS[s.status] ?? [s.status, 'slate']
            return (
              <li key={s.id} className="flex items-center justify-between py-2">
                <span>
                  <Link to={`/sales/${s.id}`} className="font-medium text-brand-700 hover:underline">{s.invoice_no}</Link>
                  <span className="block text-xs text-slate-500">{formatDateTime(s.created_at)}</span>
                </span>
                <span className="text-right">{formatINR(s.total)} <span className="block"><Badge color={color}>{label}</Badge></span></span>
              </li>
            )
          })}
        </ul>
      )}
    </Modal>
  )
}


const CUSTOMER_HEAD = ['Name', 'Mobile', { label: 'Email', className: 'hidden lg:table-cell' }, { label: 'Visits', right: true }, { label: 'Total spent', right: true }, { label: 'Last visit', className: 'hidden md:table-cell' }, '']

export default function Customers() {
  const lp = useListParams()
  const { data, error, loading, reload } = useApi(`/customers${qs({ q: lp.get('q'), page: lp.page, page_size: 25 })}`)
  const [editing, setEditing] = useState(null) // null | 'new' | customer
  const [viewing, setViewing] = useState(null)
  return (
    <>
      <PageHeader title="Customers" subtitle="Customer profiles and purchase history" actions={<Button onClick={() => setEditing('new')}><Plus className="size-4" aria-hidden /> New customer</Button>} />
      <Card>
        <div className="mb-4"><SearchBox value={lp.get('q')} onChange={(q) => lp.set({ q })} placeholder="Name, phone or email" label="Search customers" /></div>
        {error ? <Alert>{error}</Alert> : loading ? <TableSkeleton head={CUSTOMER_HEAD} /> : (
          <>
            <Table
              head={CUSTOMER_HEAD}
              empty={data.items.length === 0 && <EmptyState>No customers found.</EmptyState>}
            >
              {data.items.map((c) => (
                <tr key={c.id}>
                  <Td><button className="font-medium text-brand-700 hover:underline" onClick={() => setViewing(c)}>{c.name}</button></Td>
                  <Td>{c.phone}</Td>
                  <Td className="hidden lg:table-cell text-slate-500">{c.email || '—'}</Td>
                  <Td right>{c.visits}</Td>
                  <Td right>{formatINR(c.total_spent)}</Td>
                  <Td className="hidden md:table-cell text-slate-500">{c.last_visit ? formatDate(c.last_visit, { day: '2-digit', month: 'short', year: 'numeric' }) : '—'}</Td>
                  <Td right><button aria-label={`Edit ${c.name}`} onClick={() => setEditing(c)} className="rounded p-1 text-slate-500 hover:bg-slate-100"><Pencil className="size-4" /></button></Td>
                </tr>
              ))}
            </Table>
            <Pagination page={data.page} pageSize={data.page_size} total={data.total} onPage={(page) => lp.set({ q: lp.get('q'), page })} />
          </>
        )}
      </Card>
      {editing && <CustomerForm initial={editing === 'new' ? null : editing} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); reload() }} />}
      {viewing && <History customer={viewing} onClose={() => setViewing(null)} />}
    </>
  )
}
