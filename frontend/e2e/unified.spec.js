import { expect, test } from '@playwright/test'

// Runs only against a backend started with AI_ENGINE=unified (e.g. `set AI_ENGINE=unified` then
// `npx playwright test e2e/unified.spec.js`). With the default engine (legacy) these tests are not applicable;
// the four-agent display is covered by phase4.spec.js.
test.skip(process.env.AI_ENGINE !== 'unified', 'needs a backend started with AI_ENGINE=unified')

async function login(page, username) {
  await page.goto('/login')
  await page.evaluate(() => sessionStorage.clear())
  await page.goto('/login')
  await page.getByLabel('Username').fill(username)
  await page.getByLabel('Password', { exact: true }).fill('password123')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('navigation', { name: 'Main' })).toBeVisible()
}

test('unified assistant answers from live data as one Trendz AI Assistant', async ({ page, request }) => {
  await login(page, 'manager')
  await page.getByRole('link', { name: 'AI assistant' }).click()
  await expect(page.getByText('One assistant')).toBeVisible()

  await page.getByRole('button', { name: 'Which items are low on stock?' }).click()
  await expect(page.getByTestId('ai-answer').first()).toContainText('are below their reorder level')
  const handled = page.getByTestId('ai-handled-by').first()
  await expect(handled).toContainText('Trendz AI Assistant')
  await expect(handled).not.toContainText('Retail Supervisor Agent')
  const r = await request.post('/api/v1/auth/login', { data: { username: 'manager', password: 'password123' } })
  const h = { Authorization: `Bearer ${(await r.json()).access_token}` }
  const low = await (await request.get('/api/v1/reports/low-stock', { headers: h })).json()
  await expect(page.getByTestId('ai-figure-Low-stock variants').first()).toHaveText(String(low.totals.variants))

  await page.getByLabel('Your question').fill('Generate a replenishment plan')
  await page.getByRole('button', { name: 'Ask' }).click()
  await expect(page.getByTestId('ai-question').first()).toContainText('Generate a replenishment plan')
  await page.getByRole('button', { name: /how this answer was produced/i }).first().click()
  await expect(page.getByText('Plan:').first()).toBeVisible()
  await expect(page.getByText('Stock replenishment data').first()).toBeVisible()
  const status = await (await request.get('/api/v1/ai/status', { headers: h })).json()
  expect(status.engine).toBe('unified')
})
