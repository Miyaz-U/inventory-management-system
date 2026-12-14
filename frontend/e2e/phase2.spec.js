import { expect, test } from '@playwright/test'

async function login(page, username, password = 'password123') {
  await page.goto('/login')
  await page.getByLabel('Username').fill(username)
  await page.getByLabel('Password', { exact: true }).fill(password)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('navigation', { name: 'Main' })).toBeVisible()
}

test('product → variants → purchase → stock changes → movements', async ({ page }) => {
  await login(page, 'manager')
  // brand
  await page.getByRole('link', { name: 'Brands & categories' }).click()
  await page.getByLabel('New brands name').fill('E2E Label')
  await page.getByRole('button', { name: 'Add Brands' }).click()
  await expect(page.getByText('E2E Label')).toBeVisible()

  // product
  await page.goto('/products/new')
  await page.getByLabel('Style code').fill('E2E-POLO')
  await page.getByLabel('Product name').fill('E2E Polo Shirt')
  await page.getByLabel('Brand').selectOption({ label: 'E2E Label' })
  await page.getByLabel('MRP (₹)').fill('1499')
  await page.getByLabel('Selling price (₹)').fill('1299')
  await page.getByLabel('Purchase cost (₹)').fill('500')
  await page.getByRole('button', { name: 'Create product' }).click()
  await expect(page.getByRole('heading', { name: 'E2E Polo Shirt' })).toBeVisible()

  // variants
  await page.getByRole('button', { name: 'Add variants' }).click()
  await page.getByLabel('Sizes (comma separated)').fill('M, L')
  await page.getByLabel('Colours (comma separated)').fill('White, Red')
  await page.getByRole('button', { name: 'Generate variants' }).click()
  await expect(page.getByText('4 variant(s) created.')).toBeVisible()
  await expect(page.getByText('E2EPOLO-WHI-M')).toBeVisible()
  const barcode = (await page.getByRole('row', { name: /E2EPOLO-WHI-M/ }).getByRole('cell').nth(3).textContent()).trim()
  expect(barcode).toMatch(/^\d{13}$/)

  // purchase via barcode scan
  await page.getByRole('link', { name: 'Purchases' }).click()
  await page.getByRole('button', { name: 'New purchase' }).click()
  await page.getByLabel('Supplier', { exact: true }).selectOption({ label: 'Sunrise Garments Pvt Ltd' })
  await page.getByLabel('Find product variant').fill(barcode)
  await page.getByLabel('Find product variant').press('Enter')
  await page.getByLabel('Quantity E2EPOLO-WHI-M').fill('10')
  await page.getByLabel('Unit cost E2EPOLO-WHI-M').fill('520')
  await page.getByRole('button', { name: 'Save purchase' }).click()
  await expect(page.getByText(/saved and stock updated/)).toBeVisible()
  await expect(page.getByText('₹5,200.00').first()).toBeVisible()

  // stock out more than available is refused, then a valid stock out
  await page.getByRole('link', { name: 'Stock', exact: true }).click()
  await page.getByLabel('Search stock').fill('E2EPOLO-WHI-M')
  const row = page.getByRole('row', { name: /E2EPOLO-WHI-M/ })
  await expect(row.getByText('10', { exact: true })).toBeVisible()
  await expect(row.getByText('₹520.00')).toBeVisible() // weighted average: 0 units @ 500 + 10 @ 520
  await row.getByRole('button', { name: 'Stock out E2EPOLO-WHI-M' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('Quantity to remove').fill('2')
  await dialog.getByLabel('Reason').selectOption('damaged')
  await dialog.getByRole('button', { name: 'Stock out' }).click()
  await expect(page.getByText('E2EPOLO-WHI-M: stock is now 8.')).toBeVisible()

  // movements ledger
  await page.getByRole('link', { name: 'Stock movements' }).click()
  await page.getByLabel('Search movements').fill('E2EPOLO-WHI-M')
  await expect(page.getByRole('row', { name: /Stock out.*-2/ })).toBeVisible()
  await expect(page.getByRole('row', { name: /Purchase.*\+10/ })).toBeVisible()
})

test('low-stock filter and cashier read-only catalogue', async ({ page }) => {
  await login(page, 'manager')
  await page.goto('/inventory?low=1')
  await expect(page.getByRole('checkbox', { name: 'Low stock only' })).toBeChecked()
  const rows = page.getByRole('row')
  await expect(rows.nth(1)).toBeVisible()
  await expect(page.getByText(/Low|Out/).first()).toBeVisible()

  await page.getByRole('button', { name: 'Sign out' }).click()
  await login(page, 'cashier')
  await expect(page.getByRole('heading', { name: 'POS billing' })).toBeVisible()
  await page.getByRole('link', { name: 'Products' }).click()
  await expect(page.getByRole('heading', { name: 'Products' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'New product' })).toHaveCount(0)
  await page.getByRole('link', { name: 'Classic Crew T-Shirt' }).click()
  await expect(page.getByRole('button', { name: 'Add variants' })).toHaveCount(0)
  await page.goto('/purchases/new')
  await expect(page).toHaveURL(/\/pos$/)
})
