import { useState } from 'react'
import { Alert, Button, Card, Input, PageHeader, PasswordInput } from '../components/ui.jsx'
import { api } from '../lib/api.js'
import { useAuth } from '../lib/auth.jsx'

/** Same rules as the backend (ProfileUpdate): 3–50 letters, digits, dot, dash or underscore; a full name. */
export function validateProfile(f) {
  const e = {}
  if (!/^[A-Za-z0-9_.-]{3,50}$/.test(f.username.trim())) e.username = '3–50 letters, digits, dot, dash or underscore.'
  if (!f.full_name.trim()) e.full_name = 'Full name is required.'
  else if (f.full_name.trim().length > 120) e.full_name = 'At most 120 characters.'
  return e
}

function ProfileDetails() {
  const { user, setUser } = useAuth()
  const [f, setF] = useState({ username: user.username, full_name: user.full_name })
  const [errors, setErrors] = useState({})
  const [msg, setMsg] = useState(null)
  const [busy, setBusy] = useState(false)

  async function submit(e) {
    e.preventDefault()
    setMsg(null)
    const v = validateProfile(f)
    setErrors(v)
    if (Object.keys(v).length) return
    const body = { username: f.username.trim(), full_name: f.full_name.trim() }
    if (body.username === user.username && body.full_name === user.full_name) {
      return setMsg({ type: 'success', text: 'No changes to save.' })
    }
    setBusy(true)
    try {
      const updated = await api('/auth/me', { method: 'PATCH', body })
      setUser(updated) // header, sidebar, POS and this page show the new names at once
      setF({ username: updated.username, full_name: updated.full_name })
      setMsg({
        type: 'success',
        text: body.username !== user.username ? `Profile saved. Sign in with “${updated.username}” from now on.` : 'Profile saved.',
      })
    } catch (err) {
      if (err.status === 409) setErrors({ username: 'This username is already taken.' })
      setMsg({ type: 'error', text: err.message })
    } finally {
      setBusy(false)
    }
  }

  return (
    <Card title="Profile details" className="max-w-lg">
      <form onSubmit={submit} className="space-y-4" noValidate>
        {msg && <Alert type={msg.type}>{msg.text}</Alert>}
        <Input
          label="Username"
          autoComplete="username"
          autoCapitalize="none"
          spellCheck={false}
          value={f.username}
          error={errors.username}
          hint="Used to sign in. Letters, digits, dot, dash or underscore."
          maxLength={50}
          onChange={(e) => setF({ ...f, username: e.target.value })}
        />
        <Input
          label="Full name"
          autoComplete="name"
          value={f.full_name}
          error={errors.full_name}
          hint="Shown in the app and on bills."
          maxLength={120}
          onChange={(e) => setF({ ...f, full_name: e.target.value })}
        />
        <Button type="submit" loading={busy}>Save profile</Button>
      </form>
    </Card>
  )
}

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
      <div className="space-y-6">
        <ProfileDetails />
        <Card title="Change password" className="max-w-lg">
          <form onSubmit={submit} className="space-y-4" noValidate>
            {msg && <Alert type={msg.type}>{msg.text}</Alert>}
            <PasswordInput label="Current password" autoComplete="current-password" value={f.current_password} onChange={(e) => setF({ ...f, current_password: e.target.value })} />
            <PasswordInput label="New password" autoComplete="new-password" value={f.new_password} onChange={(e) => setF({ ...f, new_password: e.target.value })} />
            <PasswordInput label="Confirm new password" autoComplete="new-password" value={f.confirm} onChange={(e) => setF({ ...f, confirm: e.target.value })} />
            <Button type="submit" loading={busy}>Update password</Button>
          </form>
        </Card>
      </div>
    </>
  )
}
