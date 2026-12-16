import { Pencil, Plus } from 'lucide-react'
import { useState } from 'react'
import { Alert, Badge, Button, Card, Input, Modal, PageHeader, Select } from '../components/ui.jsx'
import { TableSkeleton } from '../components/Skeleton.jsx'
import { api } from '../lib/api.js'
import { useAuth } from '../lib/auth.jsx'
import { formatDate } from '../lib/format.js'
import { useApi } from '../lib/useApi.js'

const ROLES = [
  { value: 'cashier', label: 'Cashier' },
  { value: 'manager', label: 'Manager' },
  { value: 'admin', label: 'Administrator' },
]
const ROLE_COLOR = { admin: 'brand', manager: 'blue', cashier: 'slate' }

export function validateUser(f, isNew) {
  const e = {}
  if (isNew) {
    if (!/^[A-Za-z0-9_.-]{3,50}$/.test(f.username)) e.username = '3–50 letters, digits, dot, dash or underscore.'
  }
  if (!f.full_name.trim()) e.full_name = 'Full name is required.'
  if ((isNew || f.password) && f.password.length < 8) e.password = 'At least 8 characters.'
  return e
}

function UserForm({ user, onDone, onCancel }) {
  const isNew = !user
  const { user: me } = useAuth()
  const [f, setF] = useState({
    username: user?.username ?? '',
    full_name: user?.full_name ?? '',
    role: user?.role ?? 'cashier',
    is_active: user?.is_active ?? true,
    password: '',
  })
  const [errors, setErrors] = useState({})
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const self = user && user.id === me.id

  async function submit(e) {
    e.preventDefault()
    const v = validateUser(f, isNew)
    setErrors(v)
    if (Object.keys(v).length) return
    setBusy(true)
    setError('')
    try {
      if (isNew) {
        await api('/users', { method: 'POST', body: { username: f.username, full_name: f.full_name, role: f.role, password: f.password } })
      } else {
        const body = { full_name: f.full_name, role: f.role, is_active: f.is_active }
        if (f.password) body.password = f.password
        await api(`/users/${user.id}`, { method: 'PATCH', body })
      }
      onDone(isNew ? 'User created.' : 'User updated.')
    } catch (err) {
      setError(err.message)
      setBusy(false)
    }
  }

  return (
    <form onSubmit={submit} className="space-y-4" noValidate>
      {error && <Alert>{error}</Alert>}
      <Input label="Username" value={f.username} disabled={!isNew} error={errors.username} onChange={(e) => setF({ ...f, username: e.target.value })} />
      <Input label="Full name" value={f.full_name} error={errors.full_name} onChange={(e) => setF({ ...f, full_name: e.target.value })} />
      <Select label="Role" value={f.role} options={ROLES} disabled={self} onChange={(e) => setF({ ...f, role: e.target.value })} />
      <Input
        label={isNew ? 'Password' : 'New password (optional)'}
        type="password"
        autoComplete="new-password"
        value={f.password}
        error={errors.password}
        hint="Minimum 8 characters."
        onChange={(e) => setF({ ...f, password: e.target.value })}
      />
      {!isNew && (
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={f.is_active} disabled={self} onChange={(e) => setF({ ...f, is_active: e.target.checked })} className="size-4 accent-brand-600" />
          Active (can sign in)
        </label>
      )}
      <div className="flex justify-end gap-2 pt-2">
        <Button type="button" variant="secondary" onClick={onCancel}>Cancel</Button>
        <Button type="submit" loading={busy}>{isNew ? 'Create user' : 'Save changes'}</Button>
      </div>
    </form>
  )
}

// Same columns as the users table below, for its loading skeleton.
const USER_HEAD = ['Name', 'Username', 'Role', 'Status', { label: 'Created', className: 'hidden sm:table-cell' }, '']

export default function Users() {
  const { data, error, loading, reload } = useApi('/users')
  const [editing, setEditing] = useState(null) // null | 'new' | user
  const [notice, setNotice] = useState('')

  const done = (msg) => {
    setEditing(null)
    setNotice(msg)
    reload()
  }

  return (
    <>
      <PageHeader
        title="Users"
        subtitle="Staff accounts and their roles"
        actions={<Button onClick={() => setEditing('new')}><Plus className="size-4" aria-hidden /> Add user</Button>}
      />
      {notice && <div className="mb-4"><Alert type="success" onClose={() => setNotice('')}>{notice}</Alert></div>}
      <Card>
        {loading && !data ? <TableSkeleton head={USER_HEAD} label="Loading users…" /> : error ? <Alert>{error}</Alert> : (
          <div className="overflow-x-auto">
            <table className="min-w-full text-sm">
              <thead>
                <tr className="text-left text-xs uppercase tracking-wide text-slate-500">
                  <th className="pb-2 font-medium">Name</th>
                  <th className="pb-2 font-medium">Username</th>
                  <th className="pb-2 font-medium">Role</th>
                  <th className="pb-2 font-medium">Status</th>
                  <th className="hidden pb-2 font-medium sm:table-cell">Created</th>
                  <th className="pb-2" />
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {data.map((u) => (
                  <tr key={u.id}>
                    <td className="py-3 font-medium text-slate-900">{u.full_name}</td>
                    <td className="py-3 text-slate-600">{u.username}</td>
                    <td className="py-3"><Badge color={ROLE_COLOR[u.role]}>{ROLES.find((r) => r.value === u.role)?.label}</Badge></td>
                    <td className="py-3">{u.is_active ? <Badge color="green">Active</Badge> : <Badge color="red">Inactive</Badge>}</td>
                    <td className="hidden py-3 text-slate-500 sm:table-cell">{formatDate(u.created_at, { dateStyle: 'medium' })}</td>
                    <td className="py-3 text-right">
                      <Button variant="ghost" className="px-2" onClick={() => setEditing(u)} aria-label={`Edit ${u.username}`}>
                        <Pencil className="size-4" aria-hidden />
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      <Modal open={editing !== null} title={editing === 'new' ? 'Add user' : 'Edit user'} onClose={() => setEditing(null)}>
        {editing !== null && <UserForm user={editing === 'new' ? null : editing} onDone={done} onCancel={() => setEditing(null)} />}
      </Modal>
    </>
  )
}
