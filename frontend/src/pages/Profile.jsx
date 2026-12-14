import { useState } from 'react'
import { Alert, Button, Card, Input, PageHeader } from '../components/ui.jsx'
import { api } from '../lib/api.js'
import { useAuth } from '../lib/auth.jsx'

export default function Profile() {
  const { user } = useAuth()
  const [f, setF] = useState({ current_password: '', new_password: '', confirm: '' })
  const [msg, setMsg] = useState(null)
  const [busy, setBusy] = useState(false)

  async function submit(e) {
    e.preventDefault()
    if (f.new_password.length < 8) return setMsg({ type: 'error', text: 'New password must be at least 8 characters.' })
    if (f.new_password !== f.confirm) return setMsg({ type: 'error', text: 'New passwords do not match.' })
    setBusy(true)
    try {
      await api('/auth/change-password', { method: 'POST', body: { current_password: f.current_password, new_password: f.new_password } })
      setF({ current_password: '', new_password: '', confirm: '' })
      setMsg({ type: 'success', text: 'Password changed.' })
    } catch (err) {
      setMsg({ type: 'error', text: err.message })
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <PageHeader title="My profile" subtitle={`${user.full_name} · ${user.username} · ${user.role}`} />
      <Card title="Change password" className="max-w-lg">
        <form onSubmit={submit} className="space-y-4" noValidate>
          {msg && <Alert type={msg.type}>{msg.text}</Alert>}
          <Input label="Current password" type="password" autoComplete="current-password" value={f.current_password} onChange={(e) => setF({ ...f, current_password: e.target.value })} />
          <Input label="New password" type="password" autoComplete="new-password" value={f.new_password} onChange={(e) => setF({ ...f, new_password: e.target.value })} />
          <Input label="Confirm new password" type="password" autoComplete="new-password" value={f.confirm} onChange={(e) => setF({ ...f, confirm: e.target.value })} />
          <Button type="submit" loading={busy}>Update password</Button>
        </form>
      </Card>
    </>
  )
}
