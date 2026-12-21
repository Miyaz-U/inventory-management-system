import { expect, test } from '@playwright/test'

// Multi-store Phase 1 against the real backend. The test leaves the database as it found it for later specs:
// one active store with one active location (the extra store and location end empty and deactivated).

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
  const call = async (method, path, storeId, data) => {
    const headers = { Authorization: `Bearer ${token}`, ...(storeId ? { 'X-Store-Id': String(storeId) } : {}) }
    const res = await request.fetch(`/api/v1${path}`, { method, headers, data })
    return { status: res.status(), body: await res.json().catch(() => null) }
  }
  return call
}

const qtyAt = async (api, storeId, sku, locationId) => {
  const q = locationId ? `&location_id=${locationId}` : ''
  const { body } = await api('GET', `/inventory?q=${sku}${q}`, storeId)
  return Number(body.items.find((v) => v.sku === sku).stock_qty)
}

test('stores and locations keep separate stock, and the switcher changes the store', async ({ page, request }) => {
  const api = await adminApi(request)
  const main = (await api('GET', '/stores')).body.find((s) => s.code === 'MAIN')
  const { body: stock } = await api('GET', '/inventory?page_size=1', main.id)
  const sku = stock.items[0].sku
  const mainTotal = await qtyAt(api, main.id, sku)
  let second = null
  let back = null
  try {
    // 1. Admin creates a second store on the Stores page.
    await login(page, 'admin', 'admin12345')
    await expect(page.getByRole('heading', { name: 'Dashboard' })).toBeVisible() // signed in before navigating
    await page.goto('/stores')
    await page.getByRole('button', { name: 'Add store' }).click()
    const dialog = page.getByRole('dialog')
    await dialog.getByLabel('Store code').fill('E2E2')
    await dialog.getByLabel('Store name').fill('E2E Second Store')
    await dialog.getByRole('button', { name: 'Create store' }).click()
    await expect(page.getByText('Store created with its first stock location.')).toBeVisible()
    second = (await api('GET', '/stores')).body.find((s) => s.code === 'E2E2')

    // 2. The switcher appears; stock in the second store starts empty and changes independently.
    const switcher = page.getByRole('combobox', { name: 'Active store' }).first()
    await switcher.selectOption(String(second.id))
    await page.goto('/inventory')
    await page.getByLabel('Search stock').fill(sku)
    await page.getByRole('button', { name: `Stock in ${sku}` }).click()
    await page.getByRole('dialog').getByLabel('Quantity received').fill('3')
    await page.getByRole('dialog').getByRole('button', { name: 'Stock in' }).click()
    await expect(page.getByText(`${sku}: stock is now 3.`)).toBeVisible()
    expect(await qtyAt(api, second.id, sku)).toBe(3)
    expect(await qtyAt(api, main.id, sku)).toBe(mainTotal) // the other store is untouched

    // 3. Back in MAIN, add a backroom location: stock dialogs now ask which location.
    await page.getByRole('combobox', { name: 'Active store' }).first().selectOption(String(main.id))
    const created = await api('POST', `/stores/${main.id}/locations`, null, { code: 'E2E-BACK', name: 'E2E backroom', type: 'backroom' })
    expect(created.status).toBe(201)
    back = created.body
    await page.reload()
    await page.getByLabel('Search stock').fill(sku)
    await page.getByRole('button', { name: `Stock in ${sku}` }).click()
    const d = page.getByRole('dialog')
    await d.getByLabel('Quantity received').fill('2')
    await d.getByRole('button', { name: 'Stock in' }).click()
    await expect(d.getByText('Choose the stock location.')).toBeVisible()
    await d.getByLabel('Stock location').selectOption(String(back.id))
    await d.getByRole('button', { name: 'Stock in' }).click()
    await expect(page.getByText(`${sku}: stock at E2E backroom is now 2.`)).toBeVisible()
    expect(await qtyAt(api, main.id, sku, back.id)).toBe(2)
    expect(await qtyAt(api, main.id, sku)).toBe(mainTotal + 2) // the store total covers both locations

    await page.getByRole('combobox', { name: 'Stock location' }).selectOption(String(back.id))
    await expect(page.getByText('stock at E2E backroom', { exact: false }).first()).toBeVisible()
  } finally {
    // Empty and deactivate what the test created, so later specs see one store with one location again.
    if (back) {
      const q = await qtyAt(api, main.id, sku, back.id)
      if (q > 0) await api('POST', '/inventory/stock-out', main.id, { variant_id: stock.items[0].id, quantity: String(q), reason: 'other', location_id: back.id })
      expect((await api('PATCH', `/locations/${back.id}`, null, { is_active: false })).status).toBe(200)
    }
    if (second) {
      const q = await qtyAt(api, second.id, sku)
      if (q > 0) await api('POST', '/inventory/stock-out', second.id, { variant_id: stock.items[0].id, quantity: String(q), reason: 'other' })
      expect((await api('PATCH', `/stores/${second.id}`, null, { is_active: false })).status).toBe(200)
    }
  }
})
