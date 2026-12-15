import { render } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { vi } from 'vitest'
import App from '../App.jsx'
import { AuthProvider } from '../lib/auth.jsx'
import { ThemeProvider } from '../lib/theme.jsx'

export const json = (status, body) =>
  Promise.resolve(new Response(body === undefined ? null : JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } }))

/** Mock fetch with a route table: { 'GET /auth/me': [200, {...}] | (req) => [status, body] }. Records calls. */
export function mockApi(routes) {
  const calls = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, init = {}) => {
    const method = init.method || 'GET'
    const path = url.replace('/api/v1', '').split('?')[0]
    const body = init.body ? JSON.parse(init.body) : undefined
    calls.push({ method, path, body, headers: init.headers })
    const handler = routes[`${method} ${path}`]
    if (!handler) return json(404, { detail: `No mock for ${method} ${path}` })
    const [status, res] = typeof handler === 'function' ? handler(body) : handler
    return json(status, res)
  })
  return calls
}

export const USERS = {
  admin: { id: 1, username: 'admin', full_name: 'Asha Admin', role: 'admin', is_active: true, created_at: '2026-12-01T10:00:00Z' },
  manager: { id: 2, username: 'manager', full_name: 'Manoj Manager', role: 'manager', is_active: true, created_at: '2026-12-01T10:00:00Z' },
  cashier: { id: 3, username: 'cashier', full_name: 'Kavya Cashier', role: 'cashier', is_active: true, created_at: '2026-12-01T10:00:00Z' },
}

export function renderApp(path = '/', { as } = {}) {
  if (as) sessionStorage.setItem('retail.token', 'test-token')
  return render(
    <ThemeProvider>
      <MemoryRouter initialEntries={[path]}>
        <AuthProvider>
          <App />
        </AuthProvider>
      </MemoryRouter>
    </ThemeProvider>,
  )
}
