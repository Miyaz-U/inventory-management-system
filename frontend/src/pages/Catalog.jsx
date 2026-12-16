import { Check, Pencil, Plus, X } from 'lucide-react'
import { useState } from 'react'
import { Alert, Badge, Button, Card, EmptyState, PageHeader } from '../components/ui.jsx'
import { ListSkeleton } from '../components/Skeleton.jsx'
import { api } from '../lib/api.js'
import { useApi } from '../lib/useApi.js'

function NamedList({ path, title }) {
  const { data, error, loading, reload } = useApi(path)
  const [name, setName] = useState('')
  const [edit, setEdit] = useState(null)
  const [msg, setMsg] = useState('')
  const run = async (fn) => {
    setMsg('')
    try {
      await fn()
      reload()
    } catch (e) {
      setMsg(e.message)
    }
  }
  const add = (e) => {
    e.preventDefault()
    if (!name.trim()) return
    run(async () => {
      await api(path, { method: 'POST', body: { name: name.trim() } })
      setName('')
    })
  }
  const save = (item, changes) => run(async () => {
    await api(`${path}/${item.id}`, { method: 'PATCH', body: { name: item.name, is_active: item.is_active, ...changes } })
    setEdit(null)
  })
  return (
    <Card title={title}>
      <form onSubmit={add} className="mb-4 flex gap-2">
        <input aria-label={`New ${title.toLowerCase()} name`} value={name} onChange={(e) => setName(e.target.value)} placeholder="Add new…" className="block w-full rounded-lg border-0 px-3 py-2 text-sm ring-1 ring-field focus:ring-2 focus:ring-brand-500 focus:outline-none" />
        <Button type="submit" aria-label={`Add ${title}`}><Plus className="size-4" aria-hidden /></Button>
      </form>
      {msg && <div className="mb-3"><Alert onClose={() => setMsg('')}>{msg}</Alert></div>}
      {loading && !data ? <ListSkeleton items={5} /> : error ? <Alert>{error}</Alert> : data.length === 0 ? <EmptyState>None yet.</EmptyState> : (
        <ul className="divide-y divide-slate-100">
          {data.map((item) => (
            <li key={item.id} className="flex items-center gap-2 py-2">
              {edit?.id === item.id ? (
                <>
                  <input aria-label="Rename" autoFocus value={edit.name} onChange={(e) => setEdit({ ...edit, name: e.target.value })} className="flex-1 rounded-lg border-0 px-2 py-1 text-sm ring-1 ring-field" />
                  <button aria-label="Save name" onClick={() => save(item, { name: edit.name.trim() })} className="p-1 text-emerald-600"><Check className="size-4" /></button>
                  <button aria-label="Cancel rename" onClick={() => setEdit(null)} className="p-1 text-slate-500"><X className="size-4" /></button>
                </>
              ) : (
                <>
                  <span className={`flex-1 text-sm ${item.is_active ? '' : 'text-slate-500'}`}>{item.name}</span>
                  {!item.is_active && <Badge color="red">Inactive</Badge>}
                  <button aria-label={`Rename ${item.name}`} onClick={() => setEdit(item)} className="p-1 text-slate-500 hover:text-slate-800"><Pencil className="size-4" /></button>
                  <button onClick={() => save(item, { is_active: !item.is_active })} className="text-xs font-medium text-brand-600 hover:underline">{item.is_active ? 'Deactivate' : 'Activate'}</button>
                </>
              )}
            </li>
          ))}
        </ul>
      )}
    </Card>
  )
}

export default function Catalog() {
  return (
    <>
      <PageHeader title="Brands & categories" subtitle="Used to organise products and reports" />
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <NamedList path="/brands" title="Brands" />
        <NamedList path="/categories" title="Categories" />
      </div>
    </>
  )
}
