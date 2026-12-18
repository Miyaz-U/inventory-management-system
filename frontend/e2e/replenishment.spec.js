import { expect, test } from '@playwright/test'

// R4: replenishment screens against the real backend with the seeded 30-day demo data.

async function login(page, username, password = 'password123') {
  await page.goto('/login')
  await page.evaluate(() => sessionStorage.clear())
  await page.goto('/login')
  await page.getByLabel('Username').fill(username)
  await page.getByLabel('Password', { exact: true }).fill(password)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('navigation', { name: 'Main' })).toBeVisible()
}

async function token(request, username, password = username === 'admin' ? 'admin12345' : 'password123') {
  const r = await request.post('/api/v1/auth/login', { data: { username, password } })
  return { Authorization: `Bearer ${(await r.json()).access_token}` }
}

async function firstVariant(request, headers) {
  const products = await (await request.get('/api/v1/products?page_size=1', { headers })).json()
  const p = await (await request.get(`/api/v1/products/${products.items[0].id}`, { headers })).json()
  return { product: p, variant: p.variants[0] }
}

test('generate a plan, read the evidence, approve and create a draft purchase order', async ({ page, request }) => {
  await login(page, 'manager')
  await page.getByRole('link', { name: 'Replenishment' }).click()
  await page.getByRole('button', { name: 'Generate plan' }).click()
  await expect(page.getByText(/New plan generated|showing the existing plan/)).toBeVisible()
  await expect(page.getByTestId('stat-Variants analysed')).not.toHaveText('0')

  // the latest plan from the API is what the page shows, including its data label
  const h = await token(request, 'manager')
  const list = await (await request.get('/api/v1/replenishment/plans?page_size=1', { headers: h })).json()
  const plan = await (await request.get(`/api/v1/replenishment/plans/${list.items[0].id}`, { headers: h })).json()
  const DATA = { actual: 'Actual data', simulated: 'Simulated demo data', mixed: 'Mixed demo + real data' }
  await expect(page.getByTestId('data-label')).toContainText(DATA[plan.summary.data])
  await expect(page.getByTestId('stat-To reorder')).toHaveText(String(plan.summary.recommendations))
  const rec = plan.recommendations.find((r) => r.status === 'open' && r.data.suppliers.suppliers.some((s) => s.eligible && !s.moq))
  expect(rec).toBeTruthy()

  await page.getByRole('button', { name: `Show details for ${rec.data.sku}` }).click()
  const ev = page.getByTestId('evidence')
  await expect(ev.getByText('Why this quantity')).toBeVisible()
  await expect(ev.getByText('− Incoming (approved purchase orders only)')).toBeVisible()
  await expect(ev.getByTestId('supplier-comparison').getByText('Sunrise Garments Pvt Ltd').first()).toBeVisible()
  await expect(ev.getByTestId('supplier-comparison').getByText('Assumed default').first()).toBeVisible() // demo supplier has no lead time

  // demo data has no price lists: historical prices are reference only, so the manager chooses
  // a supplier and confirms the unit price before anything can be ordered
  const sup = rec.data.suppliers.suppliers.find((s) => s.eligible && !s.moq)
  await page.getByRole('button', { name: 'Approve…' }).click()
  const dialog = page.getByRole('dialog')
  if (rec.supplier_id == null) await expect(dialog.getByRole('note')).toContainText('Price confirmation required')
  await dialog.getByLabel('Supplier').selectOption(String(sup.supplier_id))
  const price = dialog.getByLabel(/Confirmed unit price/)
  if (!sup.used.source.startsWith('price_list')) {
    await expect(price).toHaveValue('')
    await dialog.getByRole('button', { name: /^Approve .* units$/ }).click()
    await expect(dialog.getByText('Enter the confirmed unit price.')).toBeVisible()
  }
  await price.fill('287.25')
  await dialog.getByRole('button', { name: /^Approve .* units$/ }).click()
  await expect(page.getByRole('dialog')).toBeHidden()
  await expect(page.getByText(/1 approved/)).toBeVisible()

  await page.getByRole('button', { name: 'Create draft purchase orders' }).click()
  const link = page.getByRole('link', { name: /^PO #\d+$/ })
  await expect(link).toBeVisible()
  await link.click()
  await expect(page.getByRole('heading', { name: /Purchase order PO\// })).toBeVisible()
  await expect(page.getByText('Draft', { exact: true })).toBeVisible()
  await expect(page.getByText(rec.data.sku)).toBeVisible()
  await expect(page.getByText('₹287.25', { exact: true }).first()).toBeVisible() // the confirmed price, not the historical one
  // a draft is not incoming stock, and nothing was received
  await expect(page.getByText('Nothing received yet.')).toBeVisible()
})

test('purchase order lifecycle: submit, approve, receive part, close short', async ({ page, request }) => {
  const h = await token(request, 'manager')
  const { variant } = await firstVariant(request, h)
  const suppliers = await (await request.get('/api/v1/suppliers?page_size=5', { headers: h })).json()
  const po = await (await request.post('/api/v1/purchase-orders', { headers: h, data: { supplier_id: suppliers.items[0].id, items: [{ variant_id: variant.id, quantity: '5', unit_cost: '300' }] } })).json()
  const stockBefore = Number(variant.stock_qty)

  await login(page, 'manager')
  await page.goto('/purchases?tab=orders')
  await page.getByRole('link', { name: po.number }).click()
  await page.getByRole('button', { name: 'Submit for approval' }).click()
  await expect(page.getByText('Pending approval')).toBeVisible()
  await page.getByRole('button', { name: 'Approve', exact: true }).click()
  await expect(page.getByText(/now count as incoming stock/)).toBeVisible()

  await page.getByRole('button', { name: 'Receive goods…' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('Delivery reference').fill('E2E-DN-1')
  await dialog.getByLabel(`Received ${variant.sku}`).fill('2')
  await dialog.getByRole('button', { name: 'Record delivery' }).click()
  await expect(page.getByText(/Delivery E2E-DN-1 received: stock updated/)).toBeVisible()
  await expect(page.getByText('Partially received')).toBeVisible()

  // the same delivery sent again is recognised and adds nothing
  const again = await request.post(`/api/v1/purchase-orders/${po.id}/receive`, { headers: h, data: { delivery_reference: 'E2E-DN-1', received_date: (await (await request.get(`/api/v1/purchase-orders/${po.id}`, { headers: h })).json()).receipts[0].received_date, lines: [{ variant_id: variant.id, quantity: '2' }] } })
  expect(again.status()).toBe(200)
  expect((await again.json()).replayed).toBe(true)

  await page.getByRole('button', { name: 'Close short…' }).click()
  await expect(page.getByRole('dialog').getByText(/remainder \(3 units\)/)).toBeVisible()
  await page.getByRole('dialog').getByLabel('Reason').fill('Supplier cannot supply the rest')
  await page.getByRole('dialog').getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('Reason: Supplier cannot supply the rest')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Receive goods…' })).toHaveCount(0)

  const after = await (await request.get(`/api/v1/purchase-orders/${po.id}`, { headers: h })).json()
  expect(after.status).toBe('closed_short')
  expect([after.items[0].received_qty, after.items[0].short_closed_qty, after.items[0].remaining_qty].map(Number)).toEqual([2, 3, 0])
  const { variant: v2 } = await firstVariant(request, h)
  expect(Number(v2.stock_qty)).toBe(stockBefore + 2)
})

test('festival calendar entry and planning settings', async ({ page, request }) => {
  await login(page, 'manager')
  await page.goto('/replenishment?tab=calendar')
  await page.getByRole('button', { name: 'Add entry' }).click()
  const d = page.getByRole('dialog')
  await d.getByLabel('Name').fill('E2E Store anniversary')
  await d.getByLabel('Start date').fill('2027-03-10')
  await d.getByLabel('End date').fill('2027-03-12')
  await d.getByLabel('Expected demand change (%)').fill('25')
  await d.getByLabel('Karnataka').check()
  await d.getByRole('button', { name: 'Save' }).click()
  const row = page.getByRole('row', { name: /E2E Store anniversary/ })
  await expect(row).toContainText('Karnataka')
  await expect(row).toContainText('+25%')

  await page.getByRole('tab', { name: 'Planning settings' }).click()
  const safety = page.getByLabel(/^Safety stock \(days of demand\)/)
  await expect(safety).toHaveValue('7')
  await expect(page.getByLabel('Demand review period (days)')).toHaveValue('14')
  await expect(page.getByLabel('Look-ahead period (days)')).toHaveValue('60')
  await safety.fill('9')
  await page.getByRole('button', { name: 'Save settings' }).click()
  await expect(page.getByText(/apply to the next plan/)).toBeVisible()
  const h = await token(request, 'manager')
  expect((await (await request.get('/api/v1/replenishment/settings', { headers: h })).json()).config.safety_days).toBe(9)
  await page.getByRole('button', { name: 'Reset to defaults' }).click()
  await expect(page.getByLabel(/^Safety stock \(days of demand\)/)).toHaveValue('7')

  await page.getByRole('tab', { name: 'Forecast check' }).click()
  await page.getByRole('button', { name: 'Run forecast check' }).click()
  await expect(page.getByTestId('backtest')).toContainText('Status:')
  await expect(page.getByText(/not proof of future accuracy/)).toBeVisible()
})

test('supplier lead time and price; store state is admin-only; cashiers are kept out', async ({ page, browser, request }) => {
  const h = await token(request, 'manager')
  const { variant } = await firstVariant(request, h)

  await login(page, 'manager')
  await page.getByRole('link', { name: 'Suppliers' }).click()
  await page.getByRole('button', { name: 'Edit Sunrise Garments Pvt Ltd' }).click()
  await page.getByRole('dialog').getByLabel('Lead time (days)').fill('10')
  await page.getByRole('dialog').getByRole('button', { name: 'Save' }).click()
  await expect(page.getByRole('row', { name: /Sunrise Garments/ })).toContainText('10 days')

  await page.getByRole('button', { name: 'Prices from Sunrise Garments Pvt Ltd' }).click()
  const d = page.getByRole('dialog')
  await d.getByRole('button', { name: 'Add price' }).click()
  await d.getByLabel('Find product variant').fill(variant.barcode)
  await d.getByLabel('Find product variant').press('Enter')
  await expect(d.getByTestId('price-target')).toContainText(variant.sku)
  await d.getByLabel('Unit price (₹, excl. GST)').fill('199')
  await d.getByRole('button', { name: 'Save price' }).click()
  await expect(d.getByRole('list', { name: 'Supplier prices' })).toContainText(variant.sku)
  await expect(d.getByRole('list', { name: 'Supplier prices' })).toContainText('₹199.00')

  // managers cannot open store settings
  await page.goto('/settings')
  await expect(page.getByLabel('Store state')).toHaveCount(0)

  // admin sets the store state
  await login(page, 'admin', 'admin12345')
  await page.getByRole('link', { name: 'Store settings' }).click()
  await page.getByLabel('Store state').selectOption('KA')
  await page.getByRole('button', { name: 'Save settings' }).click()
  await expect(page.getByText('Settings saved.')).toBeVisible()
  const ah = await token(request, 'admin')
  expect((await (await request.get('/api/v1/settings', { headers: ah })).json()).state_code).toBe('KA')

  // cashier: no menu entry, pages redirect, API refuses
  const ctx = await browser.newContext()
  const cp = await ctx.newPage()
  await login(cp, 'cashier')
  await expect(cp.getByRole('link', { name: 'Replenishment' })).toHaveCount(0)
  await cp.goto('/replenishment')
  await expect(cp).not.toHaveURL(/replenishment/)
  await cp.goto('/purchases?tab=orders')
  await expect(cp).not.toHaveURL(/purchases/)
  const ch = await token(request, 'cashier')
  expect((await request.post('/api/v1/replenishment/plans', { headers: ch })).status()).toBe(403)
  await ctx.close()
})

// R5: phone-size usability of the replenishment, purchase-order and supplier screens,
// and the simulated-data banner over the seeded demo store.
test('replenishment, purchase orders and suppliers are usable on a phone @mobile', async ({ page, request }) => {
  const inView = async (loc) => {
    await expect(loc).toBeVisible()
    const box = await loc.boundingBox()
    const vw = page.viewportSize().width
    expect(box.x).toBeGreaterThanOrEqual(0)
    expect(box.x + box.width).toBeLessThanOrEqual(vw + 1)
  }
  await page.goto('/login')
  await page.getByLabel('Username').fill('manager')
  await page.getByLabel('Password', { exact: true }).fill('password123')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('button', { name: 'Open menu' })).toBeVisible()
  await expect(page.getByTestId('demo-banner')).toContainText(/Simulated demo data|Mixed data/)

  await page.goto('/replenishment')
  await page.getByRole('button', { name: 'Generate plan' }).click()
  await expect(page.getByText(/New plan generated|showing the existing plan/)).toBeVisible()
  const cards = page.getByRole('list', { name: 'Recommendations' })
  await expect(cards).toBeVisible()
  await cards.getByRole('button', { name: /^Show details for/ }).first().click()
  const ev = page.getByTestId('evidence').first()
  await inView(ev.getByText('Why this quantity'))
  await inView(ev)

  const r = await request.post('/api/v1/auth/login', { data: { username: 'manager', password: 'password123' } })
  const h = { Authorization: `Bearer ${(await r.json()).access_token}` }
  const prods = await (await request.get('/api/v1/products?page_size=1', { headers: h })).json()
  const p = await (await request.get(`/api/v1/products/${prods.items[0].id}`, { headers: h })).json()
  const po = await (await request.post('/api/v1/purchase-orders', { headers: h, data: { supplier_id: 1, items: [{ variant_id: p.variants[0].id, quantity: '5', unit_cost: '300' }] } })).json()
  for (const a of ['submit', 'approve']) expect((await request.post(`/api/v1/purchase-orders/${po.id}/${a}`, { headers: h, data: {} })).ok()).toBe(true)
  await page.goto(`/purchases/orders/${po.id}`)
  await inView(page.getByRole('columnheader', { name: 'Still due' }))
  await inView(page.getByRole('button', { name: 'Receive goods…' }))

  await page.goto('/suppliers')
  const row = page.getByRole('row').nth(1)
  await inView(row.getByRole('button', { name: /prices/i }))
  await inView(row.getByRole('button', { name: /edit/i }))
})
