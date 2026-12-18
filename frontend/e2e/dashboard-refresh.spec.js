import { randomUUID } from 'node:crypto'
import { expect, test } from '@playwright/test'

// Dashboard Refresh against the real backend: records are added, changed and removed through the existing
// API (the app has no hard deletes: removal = deactivation), then one Refresh must show exactly the new
// database state. Every change made here is undone at the end so later specs see the seeded data.

const inr = (v) => `₹${Number(v).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`

async function apiAs(request, username, password) {
  const r = await request.post('/api/v1/auth/login', { data: { username, password } })
  const headers = { Authorization: `Bearer ${(await r.json()).access_token}` }
  const call = async (method, url, data) => {
    const res = await request.fetch(`/api/v1${url}`, { method, headers, data })
    expect(res.ok(), `${method} ${url}: ${res.status()} ${await res.text()}`).toBeTruthy()
    return res.json()
  }
  return { get: (u) => call('GET', u), post: (u, d) => call('POST', u, d), patch: (u, d) => call('PATCH', u, d) }
}

const productBody = (p, changes) => ({
  name: p.name, brand_id: p.brand_id, category_id: p.category_id, gender: p.gender, unit: p.unit,
  description: p.description, mrp: p.mrp, selling_price: p.selling_price, cost_price: p.cost_price,
  gst_rate: p.gst_rate, is_active: p.is_active, ...changes,
})

test('Refresh reloads added, changed and removed records from the database', async ({ page, request }) => {
  const admin = await apiAs(request, 'admin', 'admin12345')
  const before = await admin.get('/dashboard')
  const top = before.top_products[0]
  const topProduct = await admin.get(`/products/${top.product_id}`)
  const other = (await admin.get('/products?page_size=50')).items.find((p) => p.is_active && p.id !== top.product_id)
  const otherProduct = await admin.get(`/products/${other.id}`)
  const renamed = `${top.name} (renamed)`

  // count /dashboard requests made by the page
  let dashboardRequests = 0
  page.on('request', (r) => { if (new URL(r.url()).pathname === '/api/v1/dashboard') dashboardRequests += 1 })

  await page.goto('/login')
  await page.getByLabel('Username').fill('admin')
  await page.getByLabel('Password', { exact: true }).fill('admin12345')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByTestId("stat-Today's sales")).toHaveText(inr(before.today.sales))
  await expect(page.getByText(`${before.active_products} active products`, { exact: false })).toBeVisible()
  const topTable = page.getByRole('table')
  await expect(topTable.getByText(top.name, { exact: true })).toBeVisible()
  const initialRequests = dashboardRequests

  try {
    // --- change the database through the existing API ---
    // added: a new POS bill today
    const variant = (await admin.get('/variants/search?q=TSH100'))[0]
    const lines = [{ variant_id: variant.id, quantity: '1' }]
    const quote = await admin.post('/pos/quote', { lines })
    await admin.post('/pos/checkout', { lines, payments: [{ method: 'cash', amount: quote.total }], idempotency_key: randomUUID() })
    // modified: the best seller is renamed
    await admin.patch(`/products/${top.product_id}`, productBody(topProduct, { name: renamed }))
    // removed: another product is deactivated
    await admin.patch(`/products/${other.id}`, productBody(otherProduct, { is_active: false }))
    const after = await admin.get('/dashboard')
    expect(after.today.bills).toBe(before.today.bills + 1)
    expect(Number(after.today.sales)).toBeCloseTo(Number(before.today.sales) + Number(quote.total), 2)
    expect(after.active_products).toBe(before.active_products - 1)
    expect(after.top_products.map((p) => p.name)).toContain(renamed)
    expect(after.top_products.map((p) => p.name)).not.toContain(top.name)

    // the page still shows the old state until Refresh is clicked
    await expect(page.getByTestId("stat-Today's sales")).toHaveText(inr(before.today.sales))
    await expect(topTable.getByText(top.name, { exact: true })).toBeVisible()

    // --- Refresh: slow the real response down a little so the loading state can be observed ---
    await page.route('**/api/v1/dashboard', async (route) => {
      await new Promise((r) => setTimeout(r, 600))
      await route.continue()
    })
    const refresh = page.getByRole('button', { name: 'Refresh dashboard' })
    await refresh.click()
    await refresh.click({ force: true }) // a second, rapid click while loading must not start another request
    await expect(refresh).toBeDisabled()
    await expect(refresh).toHaveText(/Refreshing…/)
    await expect(page.getByRole('status').filter({ hasText: 'Loading the latest figures…' })).toBeVisible()
    await expect(page.getByTestId('dashboard-skeleton')).toBeVisible() // skeleton replaces the content
    await expect(page.getByTestId("stat-Today's sales")).toHaveCount(0) // old figures cleared
    await expect(page.getByRole('table')).toHaveCount(0)

    await expect(page.getByTestId("stat-Today's sales")).toHaveText(inr(after.today.sales))
    await expect(page.getByTestId('dashboard-skeleton')).toHaveCount(0)
    expect(dashboardRequests - initialRequests).toBe(1)
    await expect(page.getByText(`Net of refunds · ${after.today.bills} bills issued`, { exact: true })).toBeVisible()
    await expect(page.getByText(`${after.active_products} active products`, { exact: false })).toBeVisible()
    await expect(page.getByTestId('stat-Low-stock variants')).toHaveText(String(after.low_stock_count))
    await expect(topTable.getByText(renamed, { exact: true })).toHaveCount(1) // changed, not duplicated
    await expect(topTable.getByText(top.name, { exact: true })).toHaveCount(0) // old record gone
    await expect(topTable.getByRole('row')).toHaveCount(after.top_products.length + 1)
    await expect(refresh).toBeEnabled()
    await expect(refresh).toHaveText(/^\s*Refresh$/)

    // --- a failed refresh: error, no stale figures, Try again recovers ---
    await page.unroute('**/api/v1/dashboard')
    await page.route('**/api/v1/dashboard', (route) => route.fulfill({ status: 503, contentType: 'application/json', body: '{"detail":"Service unavailable"}' }))
    await refresh.click()
    await expect(page.getByRole('alert')).toHaveText('Service unavailable')
    await expect(page.getByTestId("stat-Today's sales")).toHaveCount(0)
    await expect(refresh).toBeEnabled()
    await page.unroute('**/api/v1/dashboard')
    await page.getByRole('button', { name: 'Try again' }).click()
    await expect(page.getByTestId("stat-Today's sales")).toHaveText(inr(after.today.sales))
    await expect(page.getByRole('alert')).toHaveCount(0)
  } finally {
    // undo the catalogue changes (the extra sale stays: sales are never deleted)
    await admin.patch(`/products/${top.product_id}`, productBody(topProduct, {}))
    await admin.patch(`/products/${other.id}`, productBody(otherProduct, {}))
  }
})

// ---------------------------------------------------------------- skeleton: themes, motion, layout

/** Sign in with a theme preference and open the Dashboard with its /dashboard request held back. */
async function openHeld(page, preference) {
  let release
  const held = new Promise((r) => { release = r })
  await page.route('**/api/v1/dashboard', async (route) => { await held; await route.continue() })
  await page.goto('/login')
  await page.evaluate((t) => { localStorage.setItem('trendz.theme', t); sessionStorage.clear() }, preference)
  await page.goto('/login')
  await page.getByLabel('Username').fill('admin')
  await page.getByLabel('Password', { exact: true }).fill('admin12345')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByTestId('dashboard-skeleton')).toBeVisible()
  return release
}

const skeletonLook = (page) => page.evaluate(() => {
  const bone = document.querySelector('[data-testid="skeleton-stat"] span[aria-hidden]')
  const card = document.querySelector('[data-testid="skeleton-stat"]')
  return {
    theme: document.documentElement.dataset.theme,
    bone: getComputedStyle(bone).backgroundColor,
    card: getComputedStyle(card).backgroundColor,
    animation: getComputedStyle(bone).animationName,
    overflow: document.documentElement.scrollWidth > innerWidth + 1,
  }
})

test('the skeleton follows Light, Dark and System themes and respects reduced motion', async ({ page }) => {
  const looks = {}
  for (const [preference, scheme] of [['light', 'light'], ['dark', 'light'], ['system', 'dark'], ['system', 'light']]) {
    await page.emulateMedia({ colorScheme: scheme, reducedMotion: 'no-preference' })
    const release = await openHeld(page, preference)
    const look = await skeletonLook(page)
    looks[`${preference}/${scheme}`] = look
    expect(look.bone, `${preference}: placeholders stand out from the card`).not.toBe(look.card)
    expect(look.animation).toBe('pulse')
    expect(look.overflow).toBe(false)
    release()
    await expect(page.getByTestId('dashboard-skeleton')).toHaveCount(0)
    await expect(page.getByTestId("stat-Today's sales")).toBeVisible()
    await page.unrouteAll({ behavior: 'ignoreErrors' })
  }
  expect(looks['light/light'].theme).toBe('light')
  expect(looks['dark/light'].theme).toBe('dark')
  expect(looks['dark/light'].bone).not.toBe(looks['light/light'].bone)
  expect(looks['system/dark']).toMatchObject({ theme: 'dark', bone: looks['dark/light'].bone })
  expect(looks['system/light']).toMatchObject({ theme: 'light', bone: looks['light/light'].bone })

  await page.emulateMedia({ colorScheme: 'light', reducedMotion: 'reduce' })
  const release = await openHeld(page, 'light')
  expect((await skeletonLook(page)).animation).toBe('none')
  release()
})

test('the skeleton keeps the phone layout @mobile', async ({ page }) => {
  for (const preference of ['light', 'dark']) {
    const release = await openHeld(page, preference)
    const boxes = await page.getByTestId('skeleton-stat').evaluateAll((els) => els.map((e) => e.getBoundingClientRect().toJSON()))
    expect(boxes).toHaveLength(4)
    expect(new Set(boxes.map((b) => Math.round(b.x))).size).toBe(1) // one column, as the real cards
    expect((await skeletonLook(page)).overflow).toBe(false)
    await expect(page.getByTestId('skeleton-row')).toHaveCount(5)
    release()
    await expect(page.getByTestId("stat-Today's sales")).toBeVisible()
    await expect(page.getByTestId('dashboard-skeleton')).toHaveCount(0)
    await page.unrouteAll({ behavior: 'ignoreErrors' })
  }
})
