import { expect, test } from '@playwright/test'

const inr = (v) => new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' }).format(Number(v))

async function login(page, username, password = 'password123') {
  await page.goto('/login')
  await page.getByLabel('Username').fill(username)
  await page.getByLabel('Password', { exact: true }).fill(password)
  await page.getByRole('button', { name: 'Sign in' }).click()
}

async function apiToken(request, username, password) {
  const r = await request.post('/api/v1/auth/login', { data: { username, password } })
  expect(r.ok()).toBeTruthy()
  return (await r.json()).access_token
}

test('admin sees dashboard figures from the real API', async ({ page, request }) => {
  await login(page, 'admin', 'admin12345')
  await expect(page.getByRole('heading', { name: 'Dashboard' })).toBeVisible()
  const token = await apiToken(request, 'admin', 'admin12345')
  const dash = await (await request.get('/api/v1/dashboard', { headers: { Authorization: `Bearer ${token}` } })).json()
  await expect(page.getByTestId("stat-Today's sales")).toHaveText(inr(dash.today.sales))
  await expect(page.getByTestId('stat-Low-stock variants')).toHaveText(String(dash.low_stock_count))
  await expect(page.getByText(dash.top_products[0].name)).toBeVisible()
  await expect(page.getByLabel('Sales trend chart').locator('svg').first()).toBeVisible()
  const nav = page.getByRole('navigation', { name: 'Main' })
  await expect(nav.getByRole('link')).toHaveText(['Dashboard', 'POS billing', 'Sales history', 'Customers', 'Reports', 'AI assistant', 'Products', 'Brands & categories', 'Stock', 'Stock movements', 'Stock transfers', 'Replenishment', 'Purchases', 'Suppliers', 'Stores & locations', 'Users', 'Store settings', 'My profile'])
})

test('wrong password shows an error', async ({ page }) => {
  await login(page, 'admin', 'wrong-password')
  await expect(page.getByRole('alert')).toHaveText('Invalid username or password')
})

test('cashier only sees permitted pages', async ({ page }) => {
  await login(page, 'cashier')
  await expect(page.getByRole('heading', { name: 'POS billing' })).toBeVisible()
  await expect(page.getByRole('navigation', { name: 'Main' }).getByRole('link')).toHaveText(['POS billing', 'Sales history', 'Customers', 'Products', 'My profile'])
  await page.goto('/dashboard')
  await expect(page).toHaveURL(/\/pos$/)
  await page.goto('/inventory')
  await expect(page).toHaveURL(/\/pos$/)
})

test('manager sees dashboard but not admin pages', async ({ page }) => {
  await login(page, 'manager')
  await expect(page.getByRole('heading', { name: 'Dashboard' })).toBeVisible()
  await expect(page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Users' })).toHaveCount(0)
  await page.goto('/settings')
  await expect(page).toHaveURL(/\/dashboard$/)
  await expect(page.getByRole('link', { name: 'Users' })).toHaveCount(0)
})

test('admin creates a user who can then sign in', async ({ page }) => {
  await login(page, 'admin', 'admin12345')
  await page.getByRole('link', { name: 'Users' }).click()
  await page.getByRole('button', { name: 'Add user' }).click()
  const dialog = page.getByRole('dialog', { name: 'Add user' })
  await dialog.getByLabel('Username').fill('priya')
  await dialog.getByLabel('Full name').fill('Priya Nair')
  await dialog.getByLabel('Role').selectOption('manager')
  await dialog.getByLabel('Password', { exact: true }).fill('priyapass1')
  await dialog.getByRole('button', { name: 'Create user' }).click()
  await expect(page.getByText('User created.')).toBeVisible()
  await expect(page.getByRole('cell', { name: 'Priya Nair' })).toBeVisible()

  await page.getByRole('button', { name: 'Add user' }).click()
  await dialog.getByLabel('Username').fill('priya')
  await dialog.getByLabel('Full name').fill('Duplicate')
  await dialog.getByLabel('Password', { exact: true }).fill('priyapass1')
  await dialog.getByRole('button', { name: 'Create user' }).click()
  await expect(dialog.getByRole('alert')).toHaveText('Username already exists')
  await dialog.getByRole('button', { name: 'Cancel' }).click()

  await page.getByRole('button', { name: 'Sign out' }).click()
  await login(page, 'priya', 'priyapass1')
  await expect(page.getByRole('heading', { name: 'Dashboard' })).toBeVisible()
})

test('admin updates store settings and they persist', async ({ page }) => {
  await login(page, 'admin', 'admin12345')
  await page.getByRole('link', { name: 'Store settings' }).click()
  await page.getByLabel('Phone').fill('9876543210')
  await page.getByLabel('GSTIN').fill('29abcde1234f1z5')
  await page.getByRole('button', { name: 'Save settings' }).click()
  await expect(page.getByText('Settings saved.')).toBeVisible()
  await page.reload()
  await expect(page.getByLabel('GSTIN')).toHaveValue('29ABCDE1234F1Z5')
  await expect(page.getByLabel('Phone')).toHaveValue('9876543210')

  await page.getByLabel('GSTIN').fill('BAD')
  await page.getByRole('button', { name: 'Save settings' }).click()
  await expect(page.getByText(/15 characters/)).toBeVisible()
})

test('sign out protects pages again', async ({ page }) => {
  await login(page, 'admin', 'admin12345')
  await expect(page.getByRole('heading', { name: 'Dashboard' })).toBeVisible()
  await page.getByRole('button', { name: 'Sign out' }).click()
  await page.goto('/users')
  await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible()
})

test('mobile layout uses a menu drawer @mobile', async ({ page }) => {
  await login(page, 'admin', 'admin12345')
  await expect(page.getByRole('heading', { name: 'Dashboard' })).toBeVisible()
  await expect(page.getByRole('navigation', { name: 'Main' })).toBeHidden()
  await page.getByRole('button', { name: 'Open menu' }).click()
  await page.getByRole('link', { name: 'Users' }).click()
  await expect(page.getByRole('heading', { name: 'Users' })).toBeVisible()
  await expect(page.getByRole('navigation', { name: 'Main' })).toBeHidden()
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)
  expect(overflow).toBe(false)
})

test('number inputs hide the spinner but still accept typing and arrow-key steps', async ({ page }) => {
  await login(page, 'admin', 'admin12345')
  await page.getByRole('link', { name: 'Store settings' }).click()
  const num = page.getByLabel('Slab threshold per unit (₹)')
  await expect(num).toHaveAttribute('type', 'number')
  const spinner = await page.evaluate(() => {
    const rules = [...document.styleSheets].flatMap((s) => { try { return [...s.cssRules] } catch { return [] } })
    const flat = (list) => list.flatMap((r) => [r, ...(r.cssRules ? flat([...r.cssRules]) : [])])
    const spin = flat(rules).find((r) => /number.*::-webkit-inner-spin-button/.test(r.selectorText || ''))
    return spin?.style.appearance
  })
  expect(spinner).toBe('none')
  await expect(page.getByLabel('Store name')).toHaveCSS('appearance', 'auto')
  await expect(num).toHaveCSS('appearance', 'textfield')
  await num.fill('2500')
  await num.press('ArrowUp')
  await expect(num).toHaveValue('2501')
  await page.goto('/sales')
  await expect(page.getByLabel('From date')).toHaveCSS('appearance', 'auto')
})

test('text areas cannot be resized but still type, select and scroll', async ({ page }) => {
  await login(page, 'admin', 'admin12345')
  await expect(page.getByRole('navigation', { name: 'Main' })).toBeVisible()
  await page.goto('/products/new')
  const desc = page.getByLabel('Description')
  await expect(desc).toHaveCSS('resize', 'none')
  await expect(desc).toHaveCSS('overflow-y', 'auto')
  await expect(desc).toHaveAttribute('rows', '3')
  // compare size only: the demo banner and form data load asynchronously and can move the box down the page
  await expect(page.getByTestId('demo-banner')).toBeVisible()
  const size = async () => { const b = await desc.boundingBox(); return { width: b.width, height: b.height } }
  const before = await desc.boundingBox()
  // drag the bottom-right corner (where the resize handle would be): size must not change
  await page.mouse.move(before.x + before.width - 3, before.y + before.height - 3)
  await page.mouse.down()
  await page.mouse.move(before.x + before.width + 150, before.y + before.height + 150, { steps: 5 })
  await page.mouse.up()
  expect(await size()).toEqual({ width: before.width, height: before.height })
  // typing, selecting and internal scrolling still work
  const long = Array.from({ length: 30 }, (_, i) => `Line ${i + 1}`).join('\n')
  await desc.fill(long)
  await expect(desc).toHaveValue(long)
  expect(await size()).toEqual({ width: before.width, height: before.height })
  const scroll = await desc.evaluate((el) => { el.select(); el.scrollTop = 1e6; return { top: el.scrollTop, sel: el.selectionEnd - el.selectionStart } })
  expect(scroll.top).toBeGreaterThan(0)
  expect(scroll.sel).toBe(long.length)
  // the AI question box too, and any future textarea even if it asks to be resizable
  await page.goto('/assistant')
  await expect(page.getByLabel('Your question')).toHaveCSS('resize', 'none')
  const future = await page.evaluate(() => {
    const t = document.createElement('textarea')
    t.className = 'resize-y'
    t.style.resize = 'both'
    document.body.append(t)
    const r = getComputedStyle(t).resize
    t.remove()
    return r
  })
  expect(future).toBe('none')
})

test('a user edits their own username and full name, then signs in with the new username', async ({ page, request }) => {
  // a throwaway account, so the seeded users the other tests sign in with are never renamed
  const admin = { Authorization: `Bearer ${await apiToken(request, 'admin', 'admin12345')}` }
  const tag = Date.now().toString(36)
  const r = await request.post('/api/v1/users', { headers: admin, data: { username: `pf${tag}`, full_name: 'Profile Tester', password: 'password123', role: 'cashier' } })
  expect(r.ok()).toBeTruthy()
  const id = (await r.json()).id

  await login(page, `pf${tag}`)
  await expect(page.getByRole('heading', { name: 'POS billing' })).toBeVisible()
  await page.getByRole('link', { name: 'My profile' }).first().click()
  // show/hide on the change-password fields keeps the typed value
  const current = page.getByLabel('Current password', { exact: true })
  await current.fill('password123')
  await expect(current).toHaveAttribute('type', 'password')
  await page.getByRole('button', { name: 'Show current password' }).click()
  await expect(current).toHaveAttribute('type', 'text')
  await expect(current).toHaveValue('password123')

  // a username taken by another user (any letter case) is refused
  await page.getByLabel('Username', { exact: true }).fill('ADMIN')
  await page.getByRole('button', { name: 'Save profile' }).click()
  await expect(page.getByText('This username is already taken.')).toBeVisible()

  await page.getByLabel('Username', { exact: true }).fill(`PF.${tag}`)
  await page.getByLabel('Full name', { exact: true }).fill('Renamed Tester')
  await page.getByRole('button', { name: 'Save profile' }).click()
  await expect(page.getByText(`Profile saved. Sign in with “PF.${tag}” from now on.`)).toBeVisible()
  await expect(page.getByText(`Renamed Tester · PF.${tag} · cashier`)).toBeVisible()
  // the session continues after the rename
  await page.reload()
  await expect(page.getByText(`Renamed Tester · PF.${tag} · cashier`)).toBeVisible()

  // the new username is the login identifier; role is unchanged
  const users = await (await request.get('/api/v1/users', { headers: admin })).json()
  expect(users.find((u) => u.id === id)).toMatchObject({ username: `PF.${tag}`, full_name: 'Renamed Tester', role: 'cashier' })
  expect((await request.post('/api/v1/auth/login', { data: { username: `pf${tag}`, password: 'password123' } })).status()).toBe(401)
  await page.getByRole('button', { name: 'Sign out' }).first().click()
  await login(page, `pf.${tag}`)
  await expect(page.getByRole('heading', { name: 'POS billing' })).toBeVisible()
})
