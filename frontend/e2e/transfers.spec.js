import { expect, test } from '@playwright/test'

// Multi-store Phase 2 against the real backend: a transfer between two stores, end to end through the UI.
// The test leaves the database as it found it: the extra store ends empty and deactivated, and MAIN gets back the
// units it sent (stock-in without a cost, so the average cost is unchanged).

async function login(page, username, password = 'password123') {
  await page.goto('/login')
  await page.getByLabel('Username').fill(username)
  await page.getByLabel('Password', { exact: true }).fill(password)
  await page.getByRole('button', { name: 'Sign in' }).click()
}

async function adminApi(request) {
  const r = await request.post('/api/v1/auth/login', { data: { username: 'admin', password: 'admin12345' } })
  expect(r.ok()).toBeTruthy()
  const token = (await r.json()).access_token
  return async (method, path, storeId, data) => {
    const headers = { Authorization: `Bearer ${token}`, ...(storeId ? { 'X-Store-Id': String(storeId) } : {}) }
    const res = await request.fetch(`/api/v1${path}`, { method, headers, data })
    return { status: res.status(), body: await res.json().catch(() => null) }
  }
}

const row = async (api, storeId, sku) => (await api('GET', `/inventory?q=${sku}`, storeId)).body.items.find((v) => v.sku === sku)

test('a transfer is approved and dispatched by the sending store, then received by the other store', async ({ page, request }) => {
  const api = await adminApi(request)
  const main = (await api('GET', '/stores')).body.find((s) => s.code === 'MAIN')
  const stock = (await api('GET', '/inventory?page_size=50', main.id)).body.items.find((v) => Number(v.stock_qty) >= 2)
  const sku = stock.sku
  const before = Number(stock.stock_qty)
  const code = `T${Date.now() % 1000000}`
  const other = (await api('POST', '/stores', null, { code, name: `E2E Transfer ${code}`, invoice_prefix: 'ETR' })).body
  let transferId = null
  try {
    await login(page, 'admin', 'admin12345')
    await expect(page.getByRole('heading', { name: 'Dashboard' })).toBeVisible()
    await page.getByRole('combobox', { name: 'Active store' }).first().selectOption(String(main.id))

    // 1. Draft: MAIN's only location is preselected; the other store has one location, so it is chosen too.
    await page.goto('/transfers/new')
    await expect(page.getByLabel('From location')).not.toHaveValue('')
    await page.getByLabel('To store').selectOption(String(other.id))
    await expect(page.getByLabel('To location')).not.toHaveValue('')
    await page.getByPlaceholder(/Scan barcode/).fill(sku)
    await page.getByPlaceholder(/Scan barcode/).press('Enter')
    const q = page.getByRole('spinbutton', { name: `Quantity ${sku}` })
    await q.fill('2')
    await page.getByRole('button', { name: 'Save draft' }).click()
    await expect(page.getByText(/saved as a draft/)).toBeVisible()
    transferId = Number(page.url().split('/').pop())

    // 2. Submit, approve (self-approval is allowed and recorded) and dispatch.
    await page.getByRole('button', { name: 'Submit for approval' }).click()
    await expect(page.getByText(/the sending store can now approve it/)).toBeVisible()
    await page.getByRole('button', { name: 'Approve' }).click()
    await expect(page.getByText(/the sending store can dispatch it/)).toBeVisible()
    await page.getByRole('button', { name: 'Dispatch…' }).click()
    await page.getByRole('dialog').getByRole('button', { name: 'Dispatch now' }).click()
    await expect(page.getByText(/now in transit to the receiving store/)).toBeVisible()
    await expect(page.getByTestId('transfer-in-transit')).toHaveText('2')
    expect(Number((await row(api, main.id, sku)).stock_qty)).toBe(before - 2)
    const moving = await row(api, other.id, sku)
    expect([Number(moving.stock_qty), Number(moving.in_transit)]).toEqual([0, 2]) // not on hand until received

    // 3. Switch to the other store and receive the delivery.
    await page.getByRole('combobox', { name: 'Active store' }).first().selectOption(String(other.id))
    await page.goto(`/transfers/${transferId}`)
    await page.getByRole('button', { name: 'Receive goods…' }).click()
    const d = page.getByRole('dialog')
    await d.getByLabel('Delivery reference').fill(`E2E-${code}`)
    await d.getByRole('button', { name: 'Record delivery' }).click()
    await expect(page.getByText(`Delivery E2E-${code.toUpperCase()} received`, { exact: false })).toBeVisible()
    await expect(page.getByText('Received', { exact: true }).first()).toBeVisible()
    const arrived = await row(api, other.id, sku)
    expect([Number(arrived.stock_qty), Number(arrived.in_transit)]).toEqual([2, 0])
  } finally {
    if (transferId) {
      const t = (await api('GET', `/transfers/${transferId}`, main.id)).body
      if (['draft', 'submitted', 'approved'].includes(t.status)) await api('POST', `/transfers/${transferId}/cancel`, main.id, { reason: 'e2e cleanup' })
      if (['dispatched', 'partially_received'].includes(t.status)) await api('POST', `/transfers/${transferId}/close-short`, other.id, { reason: 'e2e cleanup' })
    }
    const left = await row(api, other.id, sku)
    if (Number(left.stock_qty) > 0) await api('POST', '/inventory/stock-out', other.id, { variant_id: stock.id, quantity: String(Number(left.stock_qty)), reason: 'other' })
    const now = Number((await row(api, main.id, sku)).stock_qty)
    if (now < before) await api('POST', '/inventory/stock-in', main.id, { variant_id: stock.id, quantity: String(before - now), reason: 'e2e restore' })
    expect((await api('PATCH', `/stores/${other.id}`, null, { is_active: false })).status).toBe(200)
  }
})
