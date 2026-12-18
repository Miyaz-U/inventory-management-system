import { Shirt } from 'lucide-react'
import { useState } from 'react'
import { Navigate, useLocation, useNavigate } from 'react-router-dom'
import { Alert, Button, Input, PasswordInput } from '../components/ui.jsx'
import { useAuth } from '../lib/auth.jsx'
import { canAccess, homeFor } from '../lib/nav.js'
import { ThemeToggle } from '../lib/theme.jsx'

export default function Login() {
  const { user, login } = useAuth()
  const navigate = useNavigate()
  const location = useLocation()
  const [form, setForm] = useState({ username: '', password: '' })
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  if (user) return <Navigate to={homeFor(user.role)} replace />

  async function submit(e) {
    e.preventDefault()
    if (!form.username.trim() || !form.password) {
      setError('Enter your username and password.')
      return
    }
    setBusy(true)
    setError('')
    try {
      const u = await login(form.username.trim(), form.password)
      const from = location.state?.from
      navigate(from && canAccess(u.role, from) ? from : homeFor(u.role), { replace: true })
    } catch (err) {
      setError(err.message)
      setBusy(false)
    }
  }

  return (
    <div className="grid min-h-screen lg:grid-cols-2">
      <div className="relative hidden overflow-hidden bg-ink-900 lg:block">
        <div className="absolute inset-0 bg-gradient-to-br from-brand-solid/40 via-ink-900 to-ink-900" />
        <div className="relative flex h-full flex-col justify-between p-12 text-chalk">
          <div className="flex items-center gap-2">
            <span className="rounded-lg bg-brand-solid p-2 text-on-brand">
              <Shirt className="size-6" aria-hidden />
            </span>
            <span className="text-lg font-semibold">Trendz Retail</span>
          </div>
          <div>
            <h2 className="text-4xl font-semibold leading-tight">
              Run your fashion store
              <br />
              with clarity.
            </h2>
            <p className="mt-4 max-w-md text-ink-300">
              Sizes, colours, stock, billing and AI insights — all in one place.
            </p>
          </div>
          <p className="text-sm text-ink-400">Inventory · POS · Analytics</p>
        </div>
      </div>
      <div className="relative flex items-center justify-center p-6 pt-16 lg:pt-6">
        <ThemeToggle className="absolute right-4 top-4" />
        <form onSubmit={submit} className="w-full max-w-sm space-y-5" noValidate>
          <div>
            <h1 className="text-2xl font-semibold text-slate-900">Sign in</h1>
            <p className="mt-1 text-sm text-slate-500">Use the account given by your store administrator.</p>
          </div>
          {error && <Alert>{error}</Alert>}
          <Input
            label="Username"
            autoComplete="username"
            autoFocus
            value={form.username}
            onChange={(e) => setForm({ ...form, username: e.target.value })}
          />
          <PasswordInput
            label="Password"
            autoComplete="current-password"
            value={form.password}
            onChange={(e) => setForm({ ...form, password: e.target.value })}
          />
          <Button type="submit" loading={busy} className="w-full">
            Sign in
          </Button>
        </form>
      </div>
    </div>
  )
}
