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

async function scan(page, code) {
  const box = page.getByLabel('Find product variant').first()
  await box.fill(code)
  await box.press('Enter')
  await expect(box).toHaveValue('') // picked; ready for the next scan
}

test('POS sale with split payment → idempotent retry → invoice → return → exchange → reports', async ({ page }) => {
  test.setTimeout(90_000)
  await login(page, 'cashier')
  await expect(page.getByRole('heading', { name: 'POS billing' })).toBeVisible()

  // cart: scan by SKU twice (merges), attach a customer
  await scan(page, 'TSH100-BLA-M')
  await expect(page.getByTestId('cart-line')).toHaveCount(1)
  await scan(page, 'TSH100-BLA-M')
  await scan(page, 'JNS100-IND-32')
  await expect(page.getByTestId('cart-line')).toHaveCount(2)
  await expect(page.getByLabel('Quantity TSH100-BLA-M')).toHaveValue('2')
  await page.getByLabel('Customer phone').fill('9876500001')
  await page.getByRole('button', { name: 'Find' }).click()
  await expect(page.getByText('Ananya Iyer')).toBeVisible()

  // cashier discount over the limit is refused by the server
  await page.getByLabel('Bill discount').fill('15')
  await expect(page.getByText(/exceeds the cashier limit/)).toBeVisible()
  await expect(page.getByRole('button', { name: /^Pay/ })).toBeDisabled()
  await page.getByLabel('Bill discount').fill('5')
  // 2 × 699 + 2199 = 3597; 5% off = 3417.15 → ₹3,417
  await expect(page.getByTestId('total-Total')).toHaveText('₹3,417')

  // payment: cash 1000 + UPI rest, UPI must be confirmed
  await page.getByRole('button', { name: /^Pay/ }).click()
  const dialog = page.getByRole('dialog', { name: 'Payment' })
  await dialog.getByLabel('Amount').fill('1000')
  await dialog.getByRole('button', { name: /split payment/i }).click()
  await expect(dialog.getByRole('img', { name: /UPI QR/ })).toBeVisible()
  await expect(dialog.getByText('Showing this QR is not payment.')).toBeVisible()
  await expect(dialog.getByRole('button', { name: 'Complete sale' })).toBeDisabled()
  await dialog.getByLabel('UPI reference / UTR (optional)').fill('UTR555')
  await dialog.getByLabel(/Payment received/).check()

  // the server saves the bill but the response is lost; the retry must return the same bill
  let first = null
  await page.route('**/api/v1/pos/checkout', async (route) => {
    if (!first) {
      first = await (await route.fetch()).json()
      return route.fulfill({ status: 503, contentType: 'application/json', body: JSON.stringify({ detail: 'Network glitch' }) })
    }
    return route.continue()
  })
  await dialog.getByRole('button', { name: 'Complete sale' }).click()
  await expect(dialog.getByText('Network glitch')).toBeVisible()
  await dialog.getByRole('button', { name: 'Complete sale' }).click()
  const invoiceNo = first.invoice_no
  await expect(page.getByTestId('last-invoice')).toHaveText(invoiceNo)
  await page.unroute('**/api/v1/pos/checkout')

  // invoice
  await page.getByRole('link', { name: /print invoice/i }).click()
  const inv = page.getByRole('article', { name: 'Tax invoice' })
  await expect(inv.getByText(invoiceNo)).toBeVisible()
  await expect(inv.getByText(/Paid by UPI \(UTR555\)/)).toBeVisible()
  await expect(inv.getByText('Ananya Iyer', { exact: false })).toBeVisible()

  // only one bill with this number exists
  await page.goto(`/sales?q=${encodeURIComponent(invoiceNo)}`)
  await expect(page.getByRole('link', { name: invoiceNo })).toHaveCount(1)
  await expect(page.getByRole('button', { name: 'Return' })).toHaveCount(0)

  // manager: return one tee for a refund, then exchange the jeans for another size
  await login(page, 'manager')
  await page.goto(`/sales?q=${encodeURIComponent(invoiceNo)}`)
  await page.getByRole('link', { name: invoiceNo }).click()
  await page.getByRole('button', { name: 'Return' }).click()
  let dlg = page.getByRole('dialog')
  await dlg.getByLabel('Return quantity TSH100-BLA-M').fill('1')
  await dlg.getByLabel('Reason').fill('Size too small')
  await dlg.getByRole('button', { name: /confirm return/i }).click()
  await expect(page.getByText('Return recorded and stock restored.')).toBeVisible()
  await expect(page.getByText('Part returned')).toBeVisible()
  await expect(page.getByText(/^RET\//)).toBeVisible()

  await page.getByRole('button', { name: 'Exchange' }).click()
  dlg = page.getByRole('dialog')
  await dlg.getByLabel('Return quantity JNS100-IND-32').fill('1')
  await dlg.getByLabel('Reason').fill('Size swap')
  await scan(dlg, 'JNS100-IND-34')
  await expect(dlg.getByText('Slim Fit Jeans')).toHaveCount(2)
  await dlg.getByRole('button', { name: 'Complete exchange' }).click()
  await expect(page.getByText('Exchange credit')).toBeVisible()
  await expect(page.getByText('34 · Indigo')).toBeVisible()

  // reports reflect the sale and the refund
  await page.getByRole('link', { name: 'Reports' }).click()
  await expect(page.getByTestId('stat-Refunds')).not.toHaveText('₹0')
  const csv = page.waitForEvent('download')
  await page.getByRole('button', { name: /csv/i }).click()
  expect((await csv).suggestedFilename()).toMatch(/^daily-sales-.*\.csv$/)
  await page.getByRole('tab', { name: 'Low stock' }).click()
  await expect(page.getByText('Variants at or below reorder level')).toBeVisible()
})

test('customers page lists seeded customers with purchase history', async ({ page }) => {
  await login(page, 'cashier')
  await page.getByRole('link', { name: 'Customers' }).click()
  await page.getByLabel('Search customers').fill('Priya')
  await page.getByRole('button', { name: 'Priya Nair', exact: true }).click()
  await expect(page.getByRole('dialog', { name: /Priya Nair — purchases/ }).getByRole('link').first()).toBeVisible()
})
