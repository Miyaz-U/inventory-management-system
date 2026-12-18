import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeAll, describe, expect, it } from 'vitest'
import { mockApi, renderApp, USERS } from '../test/utils.jsx'
import { validateSettings } from './Settings.jsx'
import { validateUser } from './Users.jsx'

const DASH = {
  today: { sales: '28485.00', bills: 8, items_sold: '15.000' },
  stock_value: '476380.00',
  low_stock_count: 22,
  active_products: 8,
  last_30_days: { net_sales: '859054.00', bills: 232 },
  sales_trend: [
    { date: '2026-12-13', net_sales: '30000.00', bills: 9 },
    { date: '2026-12-14', net_sales: '28485.00', bills: 8 },
  ],
  top_products: [{ product_id: 1, name: 'Classic Crew T-Shirt', quantity: '40.000', revenue: '27960.00' }],
  payment_mix: [
    { method: 'cash', amount: '300000.00' },
    { method: 'upi', amount: '459054.00' },
    { method: 'card', amount: '100000.00' },
  ],
}
const SETTINGS = {
  store_name: 'Trendz', address: '', phone: '', gstin: '', invoice_prefix: 'INV', gst_slab_threshold: '2500.00',
  gst_rate_low: '5.00', gst_rate_high: '18.00', cashier_max_discount_pct: '10.00', return_window_days: 30,
  default_reorder_level: 5,
}

// Dashboard is lazy-loaded. Loading its code on first use can take over a second on a slower machine
// (e.g. Windows with antivirus scanning), longer than findBy's default wait, so load it up front.
beforeAll(() => import('./Dashboard.jsx'), 30_000)

describe('authentication and routing', () => {
  it('redirects anonymous users to login', async () => {
    mockApi({})
    renderApp('/dashboard')
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
  })

  it('logs in and lands on the role home page', async () => {
    const calls = mockApi({ 'POST /auth/login': [200, { access_token: 't1', user: USERS.manager }], 'GET /dashboard': [200, DASH] })
    renderApp('/login')
    await userEvent.type(screen.getByLabelText('Username'), 'manager')
    await userEvent.type(screen.getByLabelText('Password'), 'password123')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByRole('heading', { name: 'Dashboard' })).toBeInTheDocument()
    expect(calls[0].body).toEqual({ username: 'manager', password: 'password123' })
    expect(sessionStorage.getItem('retail.token')).toBe('t1')
  })

  it('shows login errors and validates empty fields', async () => {
    mockApi({ 'POST /auth/login': [401, { detail: 'Invalid username or password' }] })
    renderApp('/login')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(screen.getByRole('alert')).toHaveTextContent('Enter your username and password.')
    await userEvent.type(screen.getByLabelText('Username'), 'x')
    await userEvent.type(screen.getByLabelText('Password'), 'y')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByText('Invalid username or password')).toBeInTheDocument()
  })

  it('shows and hides the password without changing it', async () => {
    const calls = mockApi({ 'POST /auth/login': [200, { access_token: 't1', user: USERS.manager }], 'GET /dashboard': [200, DASH] })
    renderApp('/login')
    const password = screen.getByLabelText('Password')
    expect(password).toHaveAttribute('type', 'password')
    await userEvent.type(screen.getByLabelText('Username'), 'manager')
    await userEvent.type(password, 'secret123')
    await userEvent.click(screen.getByRole('button', { name: 'Show password' }))
    expect(password).toHaveAttribute('type', 'text')
    expect(password).toHaveValue('secret123')
    const hide = screen.getByRole('button', { name: 'Hide password' })
    expect(hide).toHaveAttribute('aria-pressed', 'true')
    await userEvent.click(hide)
    expect(password).toHaveAttribute('type', 'password')
    expect(password).toHaveValue('secret123')
    expect(screen.getByRole('button', { name: 'Show password' })).toHaveAttribute('aria-pressed', 'false')
    // toggling is not a submit; signing in still sends the unchanged password
    expect(calls).toHaveLength(0)
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByRole('heading', { name: 'Dashboard' })).toBeInTheDocument()
    expect(calls[0].body).toEqual({ username: 'manager', password: 'secret123' })
  })

  it('restores the session from a stored token and signs out', async () => {
    mockApi({ 'GET /auth/me': [200, USERS.admin], 'GET /dashboard': [200, DASH] })
    renderApp('/', { as: 'admin' })
    expect(await screen.findByRole('heading', { name: 'Dashboard' })).toBeInTheDocument()
    await userEvent.click(screen.getAllByRole('button', { name: /sign out/i })[0])
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
    expect(sessionStorage.getItem('retail.token')).toBeNull()
  })

  it('drops an invalid stored token', async () => {
    mockApi({ 'GET /auth/me': [401, { detail: 'Not authenticated' }] })
    renderApp('/dashboard', { as: 'admin' })
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
  })

  it('shows role-based navigation and blocks restricted routes', async () => {
    mockApi({ 'GET /auth/me': [200, USERS.cashier], 'GET /pos/store': [200, { store_name: 'S', upi_id: '', cashier_max_discount_pct: '10.00' }] })
    renderApp('/users', { as: 'cashier' })
    expect(await screen.findByRole('heading', { name: 'POS billing' })).toBeInTheDocument()
    const nav = screen.getByRole('navigation', { name: 'Main' })
    expect(within(nav).getAllByRole('link').map((a) => a.textContent)).toEqual(['POS billing', 'Sales history', 'Customers', 'Products', 'My profile'])
    expect(screen.queryByRole('button', { name: /new product/i })).not.toBeInTheDocument()
  })

  it('shows 404 for unknown pages', async () => {
    mockApi({ 'GET /auth/me': [200, USERS.admin] })
    renderApp('/nowhere', { as: 'admin' })
    expect(await screen.findByText('Page not found')).toBeInTheDocument()
  })
})

describe('dashboard', () => {
  it('renders statistics from the API', async () => {
    mockApi({ 'GET /auth/me': [200, USERS.manager], 'GET /dashboard': [200, DASH] })
    renderApp('/dashboard', { as: 'manager' })
    expect(await screen.findByTestId("stat-Today's sales")).toHaveTextContent('₹28,485.00')
    expect(screen.getByTestId('stat-Items sold today')).toHaveTextContent('15')
    expect(screen.getByTestId('stat-Stock value')).toHaveTextContent('₹4.76 L')
    expect(screen.getByTestId('stat-Low-stock variants')).toHaveTextContent('22')
    expect(screen.getByText('Classic Crew T-Shirt')).toBeInTheDocument()
    expect(screen.getByText(/8,59,054 · 232 bills/)).toBeInTheDocument()
    expect(screen.getByText('UPI')).toBeInTheDocument()
  })

  it('labels top products as net figures and bills/items as counts before returns', async () => {
    mockApi({ 'GET /auth/me': [200, USERS.manager], 'GET /dashboard': [200, DASH] })
    renderApp('/dashboard', { as: 'manager' })
    const table = (await screen.findByText('Classic Crew T-Shirt')).closest('table')
    expect(within(table).getAllByRole('columnheader').map((h) => h.textContent)).toEqual(['#', 'Product', 'Net units', 'Net revenue'])
    expect(screen.getByText(/Net of returns and refunds processed in the last 30 days/)).toBeInTheDocument()
    expect(screen.getByTestId("stat-Today's sales").parentElement).toHaveTextContent(/Net of refunds · \d+ bills issued/)
    expect(screen.getByTestId('stat-Items sold today').parentElement).toHaveTextContent(/Before returns/)
  })

  it('shows an error when the API fails', async () => {
    mockApi({ 'GET /auth/me': [200, USERS.admin], 'GET /dashboard': [500, null] })
    renderApp('/dashboard', { as: 'admin' })
    expect(await screen.findByText('Server error. Please try again.')).toBeInTheDocument()
  })

  it('shows empty states with no sales', async () => {
    const empty = { ...DASH, top_products: [], payment_mix: DASH.payment_mix.map((m) => ({ ...m, amount: '0.00' })) }
    mockApi({ 'GET /auth/me': [200, USERS.admin], 'GET /dashboard': [200, empty] })
    renderApp('/dashboard', { as: 'admin' })
    expect(await screen.findByText('No payments yet.')).toBeInTheDocument()
    expect(screen.getByText('No sales in the last 30 days.')).toBeInTheDocument()
  })
})

describe('users', () => {
  it('validates the user form', () => {
    expect(validateUser({ username: 'ab', full_name: '', password: 'x' }, true)).toHaveProperty('username')
    expect(validateUser({ username: 'riya', full_name: 'Riya', password: 'secret123' }, true)).toEqual({})
    expect(validateUser({ username: 'riya', full_name: 'Riya', password: '' }, false)).toEqual({})
  })

  it('lists and creates users', async () => {
    let list = [USERS.admin, USERS.cashier]
    const calls = mockApi({
      'GET /auth/me': [200, USERS.admin],
      'GET /users': () => [200, list],
      'POST /users': (b) => {
        const u = { ...b, id: 9, is_active: true, created_at: '2026-12-14T00:00:00Z' }
        delete u.password
        list = [...list, u]
        return [201, u]
      },
    })
    renderApp('/users', { as: 'admin' })
    expect(await screen.findByText('Kavya Cashier')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /add user/i }))
    const dialog = screen.getByRole('dialog', { name: 'Add user' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Create user' }))
    expect(within(dialog).getByText('Full name is required.')).toBeInTheDocument()
    await userEvent.type(within(dialog).getByLabelText('Username'), 'riya')
    await userEvent.type(within(dialog).getByLabelText('Full name'), 'Riya Sharma')
    await userEvent.selectOptions(within(dialog).getByLabelText('Role'), 'manager')
    await userEvent.type(within(dialog).getByLabelText('Password'), 'secret123')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Create user' }))
    expect(await screen.findByText('User created.')).toBeInTheDocument()
    expect(screen.getByText('Riya Sharma')).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'POST' && c.path === '/users').body).toEqual({
      username: 'riya', full_name: 'Riya Sharma', role: 'manager', password: 'secret123',
    })
  })

  it('edits a user and shows server errors', async () => {
    mockApi({
      'GET /auth/me': [200, USERS.admin],
      'GET /users': [200, [USERS.admin, USERS.cashier]],
      'PATCH /users/3': [400, { detail: 'Something went wrong' }],
    })
    renderApp('/users', { as: 'admin' })
    await userEvent.click(await screen.findByRole('button', { name: 'Edit cashier' }))
    const dialog = screen.getByRole('dialog', { name: 'Edit user' })
    expect(within(dialog).getByLabelText('Username')).toBeDisabled()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save changes' }))
    expect(await within(dialog).findByText('Something went wrong')).toBeInTheDocument()
  })

  it('prevents changing own role or status in the form', async () => {
    mockApi({ 'GET /auth/me': [200, USERS.admin], 'GET /users': [200, [USERS.admin]] })
    renderApp('/users', { as: 'admin' })
    await userEvent.click(await screen.findByRole('button', { name: 'Edit admin' }))
    const dialog = screen.getByRole('dialog', { name: 'Edit user' })
    expect(within(dialog).getByLabelText('Role')).toBeDisabled()
    expect(within(dialog).getByRole('checkbox')).toBeDisabled()
  })
})

describe('settings', () => {
  it('validates settings', () => {
    const e = validateSettings({ ...SETTINGS, store_name: ' ', gstin: 'BAD', gst_rate_high: '40', invoice_prefix: 'inv/', return_window_days: '1.5' })
    expect(Object.keys(e).sort()).toEqual(['gst_rate_high', 'gstin', 'invoice_prefix', 'return_window_days', 'store_name'])
    expect(validateSettings(SETTINGS)).toEqual({})
  })

  it('loads and saves settings', async () => {
    const calls = mockApi({
      'GET /auth/me': [200, USERS.admin],
      'GET /settings': [200, SETTINGS],
      'PUT /settings': (b) => [200, { ...b, gst_rate_high: '12.00' }],
    })
    renderApp('/settings', { as: 'admin' })
    const name = await screen.findByLabelText('Store name')
    expect(name).toHaveValue('Trendz')
    await userEvent.clear(name)
    await userEvent.type(name, 'Trendz Indiranagar')
    await userEvent.type(screen.getByLabelText('GSTIN'), '29abcde1234f1z5')
    await userEvent.clear(screen.getByLabelText('Rate above threshold (%)'))
    await userEvent.type(screen.getByLabelText('Rate above threshold (%)'), '12')
    await userEvent.click(screen.getByRole('button', { name: 'Save settings' }))
    await waitFor(() => expect(screen.getByText('Settings saved.')).toBeInTheDocument())
    const put = calls.find((c) => c.method === 'PUT').body
    expect(put).toMatchObject({ store_name: 'Trendz Indiranagar', gstin: '29ABCDE1234F1Z5', gst_rate_high: '12', return_window_days: 30 })
  })

  it('blocks saving invalid settings', async () => {
    const calls = mockApi({ 'GET /auth/me': [200, USERS.admin], 'GET /settings': [200, SETTINGS] })
    renderApp('/settings', { as: 'admin' })
    await userEvent.type(await screen.findByLabelText('GSTIN'), 'XYZ')
    await userEvent.click(screen.getByRole('button', { name: 'Save settings' }))
    expect(screen.getByText(/15 characters/)).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'PUT')).toBe(false)
  })
})

describe('profile', () => {
  it('changes password with confirmation check', async () => {
    const calls = mockApi({ 'GET /auth/me': [200, USERS.cashier], 'POST /auth/change-password': [204] })
    renderApp('/profile', { as: 'cashier' })
    await userEvent.type(await screen.findByLabelText('Current password'), 'password123')
    await userEvent.type(screen.getByLabelText('New password'), 'newpass123')
    await userEvent.type(screen.getByLabelText('Confirm new password'), 'different1')
    await userEvent.click(screen.getByRole('button', { name: 'Update password' }))
    expect(screen.getByText('New passwords do not match.')).toBeInTheDocument()
    await userEvent.clear(screen.getByLabelText('Confirm new password'))
    await userEvent.type(screen.getByLabelText('Confirm new password'), 'newpass123')
    await userEvent.click(screen.getByRole('button', { name: 'Update password' }))
    expect(await screen.findByText('Password changed.')).toBeInTheDocument()
    expect(calls.at(-1).body).toEqual({ current_password: 'password123', new_password: 'newpass123' })
  })
})
