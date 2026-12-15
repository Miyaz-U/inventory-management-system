import { expect, test } from '@playwright/test'

async function login(page, username, password = 'password123') {
  await page.goto('/login')
  await page.evaluate(() => sessionStorage.clear())
  await page.goto('/login')
  await page.getByLabel('Username').fill(username)
  await page.getByLabel('Password', { exact: true }).fill(password)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('navigation', { name: 'Main' })).toBeVisible()
}

async function token(request, username) {
  const r = await request.post('/api/v1/auth/login', { data: { username, password: 'password123' } })
  return { Authorization: `Bearer ${(await r.json()).access_token}` }
}

test('AI assistant answers from live data with no LLM configured', async ({ page, request }) => {
  await login(page, 'manager')
  await page.getByRole('link', { name: 'AI assistant' }).click()
  await expect(page.getByText('Built-in analysis (no AI model)')).toBeVisible()

  // inventory question → supervisor + inventory agent; figure matches the real API
  await page.getByRole('button', { name: 'Which items are low on stock?' }).click()
  const card = page.getByTestId('ai-answer').first()
  await expect(card).toContainText('at or below their reorder level')
  const handled = page.getByTestId('ai-handled-by').first()
  await expect(handled).toContainText('Retail Supervisor Agent')
  await expect(handled).toContainText('Inventory Intelligence Agent')
  await expect(handled).not.toContainText('Sales Intelligence Agent')
  const h = await token(request, 'manager')
  const low = await (await request.get('/api/v1/reports/low-stock', { headers: h })).json()
  await expect(page.getByTestId('ai-figure-Low-stock variants').first()).toHaveText(String(low.totals.variants))

  // general question → both specialists; trace and supporting data are shown
  await page.getByLabel('Your question').fill('How is the store doing this month?')
  await page.getByRole('button', { name: 'Ask' }).click()
  await expect(page.getByTestId('ai-handled-by').first()).toContainText('Sales Intelligence Agent')
  await expect(page.getByTestId('ai-handled-by').first()).toContainText('Inventory Intelligence Agent')
  await page.getByRole('button', { name: /how this answer was produced/i }).first().click()
  await expect(page.getByRole('list', { name: 'Execution trace' }).first()).toContainText('sales_summary')
  await expect(page.getByText('Supporting data (read-only queries)').first()).toBeVisible()
  await expect(page.getByTestId('ai-usage')).toContainText('Questions today: 2')
  await expect(page.getByText('How is the store doing this month?').last()).toBeVisible() // history

  // runs are recorded with zero tokens (no paid API)
  const runs = await (await request.get('/api/v1/ai/runs', { headers: h })).json()
  expect(runs.length).toBe(2)
  expect(runs.every((r) => r.mode === 'deterministic' && r.input_tokens === 0 && r.output_tokens === 0)).toBe(true)
})

test('cashiers cannot use the assistant', async ({ page, request }) => {
  const h = await token(request, 'cashier')
  expect((await request.post('/api/v1/ai/ask', { headers: h, data: { question: 'low stock?' } })).status()).toBe(403)
  await login(page, 'cashier')
  await expect(page.getByRole('link', { name: 'AI assistant' })).toHaveCount(0)
  await page.goto('/assistant')
  await expect(page).toHaveURL(/\/pos$/)
})

test('Stock Replenishment Agent answers from the deterministic calculation and saves nothing (R3)', async ({ page, request }) => {
  const h = await token(request, 'manager')
  const plansBefore = (await (await request.get('/api/v1/replenishment/plans', { headers: h })).json()).total
  await login(page, 'manager')
  await page.getByRole('link', { name: 'AI assistant' }).click()
  await page.getByLabel('Your question').fill('What should I restock for the next two weeks?')
  await page.getByRole('button', { name: 'Ask' }).click()
  const handled = page.getByTestId('ai-handled-by').first()
  await expect(handled).toContainText('Stock Replenishment Agent')
  await expect(handled).toContainText('Inventory Intelligence Agent')
  await expect(handled).toContainText('Sales Intelligence Agent')
  await expect(page.getByTestId('ai-answer').first()).toContainText('need ordering')
  await expect(page.getByTestId('ai-figure-Items to order').first()).toHaveText(/^\d+$/)
  const plansAfter = (await (await request.get('/api/v1/replenishment/plans', { headers: h })).json()).total
  expect(plansAfter).toBe(plansBefore) // read-only: no plan was generated
})
