import { expect, test } from '@playwright/test'

// T2: theme exceptions, charts and light-only areas, in both themes, on screen and in print.
const INK = 'oklch(0.208 0.042 265.755)' // ink-900: always-dark panels
const WHITE = 'rgb(255, 255, 255)'
const INK_RGBA = [15, 23, 43, 255] // ink-900 / dark card surface
const ROSE = 'rgb(225, 29, 72)' // brand-solid
const THEMES = ['light', 'dark']

// computed colour as [r, g, b, a] (0–255), whatever notation the browser reports (rgb / oklch / oklab)
const rgba = (loc, prop) => loc.evaluate((el, p) => {
  const c = document.createElement('canvas').getContext('2d', { willReadFrequently: true })
  c.clearRect(0, 0, 1, 1)
  c.fillStyle = getComputedStyle(el).getPropertyValue(p)
  c.fillRect(0, 0, 1, 1)
  return [...c.getImageData(0, 0, 1, 1).data]
}, prop)
const near = (got, want) => expect(got.every((v, i) => Math.abs(v - want[i]) <= 2), `${got} ≈ ${want}`).toBe(true)
const css = (loc, prop) => loc.evaluate((el, p) => getComputedStyle(el).getPropertyValue(p), prop)
const setTheme = (page, t) => page.getByRole('radio', { name: `${t === 'light' ? 'Light' : 'Dark'} theme` }).first().click()
const themeOf = (page) => page.evaluate(() => document.documentElement.getAttribute('data-theme'))

// Every colour of an element and all its descendants (to prove a light-only area does not change).
const paint = (loc) => loc.evaluate((root) => [root, ...root.querySelectorAll('*')].map((el) => {
  const s = getComputedStyle(el)
  return [el.tagName, s.color, s.backgroundColor, s.borderTopColor, s.fill, s.stroke, s.colorScheme].join('|')
}))

async function login(page, user = 'manager', pw = 'password123') {
  await page.goto('/login')
  await page.getByLabel('Username').fill(user)
  await page.getByLabel('Password', { exact: true }).fill(pw)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('navigation', { name: 'Main' })).toBeVisible()
}

test('always-dark panels and solid buttons are the same in both themes', async ({ page }) => {
  await page.goto('/login')
  const panel = page.getByText('Run your fashion store').locator('xpath=ancestor::div[contains(@class,"bg-ink-900")]')
  const signIn = page.getByRole('button', { name: 'Sign in' })
  for (const t of THEMES) {
    await setTheme(page, t)
    expect(await themeOf(page)).toBe(t)
    expect(await css(panel, 'background-color')).toBe(INK)
    expect(await css(page.getByText('Run your fashion store'), 'color')).toBe(WHITE)
    expect(await css(signIn, 'background-color')).toBe(ROSE)
    expect(await css(signIn, 'color')).toBe(WHITE)
  }
  await login(page)
  const sidebar = page.getByRole('navigation', { name: 'Main' }).locator('..')
  for (const t of THEMES) {
    await setTheme(page, t)
    expect(await css(sidebar, 'background-color')).toBe(INK)
    expect(await css(sidebar.getByText('Trendz Retail'), 'color')).toBe(WHITE)
    expect(await css(sidebar.getByRole('link', { name: 'Dashboard' }), 'color')).toBe(WHITE) // active item
    expect(await css(sidebar.getByRole('link', { name: 'POS billing' }), 'color')).toBe('oklch(0.869 0.022 252.894)') // ink-300
  }
  // POS amount-due box
  await page.goto('/pos')
  const box = page.getByLabel('Find product variant').first()
  await box.fill('TSH100-BLA-M')
  await box.press('Enter')
  await page.getByRole('button', { name: /^Pay/ }).click()
  const due = page.getByTestId('amount-due').locator('..')
  for (const t of THEMES) {
    await page.evaluate((v) => { localStorage.setItem('trendz.theme', v); window.dispatchEvent(new StorageEvent('storage', { key: 'trendz.theme' })) }, t)
    await expect.poll(() => themeOf(page)).toBe(t)
    expect(await css(due, 'background-color')).toBe(INK)
    expect(await css(page.getByTestId('amount-due'), 'color')).toBe(WHITE)
  }
})

test('modal backdrop and dialog surface suit each theme', async ({ page }) => {
  await login(page)
  await page.goto('/suppliers')
  const seen = {}
  for (const t of THEMES) {
    await setTheme(page, t)
    await page.getByRole('button', { name: /add supplier/i }).click()
    const dialog = page.getByRole('dialog')
    await expect(dialog).toBeVisible()
    seen[t] = { scrim: await rgba(dialog.locator('..'), 'background-color'), surface: await rgba(dialog, 'background-color'), text: await rgba(dialog.getByRole('heading').first(), 'color') }
    await page.keyboard.press('Escape')
    if (await dialog.isVisible()) await dialog.getByRole('button', { name: 'Close' }).click()
  }
  expect(seen.dark.scrim).toEqual([0, 0, 0, 102]) // black at 40 %
  expect(seen.light.scrim).not.toEqual(seen.dark.scrim)
  expect(seen.light.surface).toEqual([255, 255, 255, 255])
  expect(seen.dark.surface).toEqual(INK_RGBA)
  expect(seen.dark.text).not.toEqual(seen.light.text)
})

test('charts switch colours immediately with the theme', async ({ page }) => {
  await login(page)
  await page.goto('/dashboard')
  const grid = page.locator('.recharts-cartesian-grid-horizontal line').first()
  const line = page.locator('.recharts-area-curve').first()
  const cell = page.locator('.recharts-pie-sector path').first()
  const tick = page.locator('.recharts-cartesian-axis-tick-value').first()
  await expect(grid).toBeAttached()
  const read = async () => ({ grid: await grid.getAttribute('stroke'), line: await line.getAttribute('stroke'), cell: await cell.getAttribute('fill'), tick: await tick.getAttribute('fill') })
  await setTheme(page, 'light')
  expect(await read()).toEqual({ grid: '#e2e8f0', line: '#e11d48', cell: '#059669', tick: '#64748b' })
  await page.evaluate(() => { window.__same = true })
  await setTheme(page, 'dark')
  await expect.poll(read).toEqual({ grid: '#334155', line: '#fb7185', cell: '#34d399', tick: '#94a3b8' })
  expect(await page.evaluate(() => window.__same)).toBe(true) // no reload
  await page.goto('/reports')
  const bar = page.locator('.recharts-bar-rectangle path').first()
  await expect(bar).toBeAttached()
  expect(await bar.getAttribute('fill')).toBe('#fb7185')
  await setTheme(page, 'light')
  await expect.poll(() => bar.getAttribute('fill')).toBe('#e11d48')
})

test('invoice, barcode labels and UPI QR stay black on white in dark mode, on screen and in print', async ({ page, request }, info) => {
  await login(page)
  const r = await request.post('/api/v1/auth/login', { data: { username: 'manager', password: 'password123' } })
  const h = { Authorization: `Bearer ${(await r.json()).access_token}` }
  const sale = (await (await request.get('/api/v1/sales?page_size=1', { headers: h })).json()).items[0]
  const product = (await (await request.get('/api/v1/products?page_size=1', { headers: h })).json()).items[0]
  const shots = info.outputPath('')

  const areas = [
    [`/sales/${sale.id}/invoice`, (p) => p.getByRole('article', { name: 'Tax invoice' })],
    [`/labels?product=${product.id}`, (p) => p.getByTestId('label-sheet')],
  ]
  for (const [url, area] of areas) {
    await page.goto(url)
    await expect(area(page)).toBeVisible()
    await setTheme(page, 'light')
    const light = await paint(area(page))
    await setTheme(page, 'dark')
    expect(await themeOf(page)).toBe('dark')
    expect(await paint(area(page))).toEqual(light) // screen preview in dark mode: identical colours
    expect(await css(area(page), 'color-scheme')).toBe('light')
    await page.screenshot({ path: `${shots}/screen-dark${url.split('?')[0].replaceAll('/', '-')}.png`, fullPage: true })
    await page.emulateMedia({ media: 'print' })
    expect(await paint(area(page))).toEqual(light) // print preview: identical colours
    // the rest of the page prints with light colours too (dark text on white)
    const bodyPrint = await css(page.locator('body'), 'color')
    await page.screenshot({ path: `${shots}/print-dark${url.split('?')[0].replaceAll('/', '-')}.png`, fullPage: true })
    await page.emulateMedia({ media: 'screen' })
    await setTheme(page, 'light')
    expect(bodyPrint).toBe(await css(page.locator('body'), 'color'))
  }
  // barcode bars and background are fixed black on white
  const bars = await page.getByTestId('label-sheet').locator('svg rect').evaluateAll((els) => [...new Set(els.map((e) => e.getAttribute('fill')))])
  expect(bars.sort()).toEqual(['#000', '#fff'])

  // UPI QR in the POS payment dialog
  await page.goto('/pos')
  const box = page.getByLabel('Find product variant').first()
  await box.fill('TSH100-BLA-M')
  await box.press('Enter')
  await page.getByRole('button', { name: /^Pay/ }).click()
  const dialog = page.getByRole('dialog', { name: 'Payment' })
  await dialog.getByLabel('Amount').fill('100')
  await dialog.getByRole('button', { name: /split payment/i }).click()
  const qr = dialog.getByTestId('upi-qr')
  await expect(qr.getByRole('img', { name: /UPI QR/ })).toBeVisible()
  const qrLight = await paint(qr)
  await page.evaluate(() => { localStorage.setItem('trendz.theme', 'dark'); window.dispatchEvent(new StorageEvent('storage', { key: 'trendz.theme' })) })
  await expect.poll(() => themeOf(page)).toBe('dark')
  expect(await paint(qr)).toEqual(qrLight)
  expect(await rgba(qr, 'background-color')).toEqual([255, 255, 255, 255])
  await qr.screenshot({ path: `${shots}/qr-dark.png` })
})

test('print uses light colours on any page in dark mode', async ({ page }) => {
  await login(page)
  await page.goto('/dashboard')
  await setTheme(page, 'light')
  const card = page.getByTestId('stat-Today\'s sales')
  const light = { body: await css(page.locator('body'), 'color'), card: await css(card, 'color'), scheme: await css(page.locator('html'), 'color-scheme') }
  await setTheme(page, 'dark')
  expect(await css(card, 'color')).not.toBe(light.card)
  await page.emulateMedia({ media: 'print' })
  expect({ body: await css(page.locator('body'), 'color'), card: await css(card, 'color'), scheme: await css(page.locator('html'), 'color-scheme') }).toEqual(light)
})

test('mobile header follows the theme @mobile', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'light' })
  await login(page).catch(() => {}) // the Main nav is in the closed drawer on a phone
  await expect(page.getByRole('button', { name: 'Open menu' })).toBeVisible()
  const header = page.locator('header')
  const light = await rgba(header, 'background-color')
  await header.getByRole('radio', { name: 'Dark theme' }).click()
  const dark = await rgba(header, 'background-color')
  near(light, [255, 255, 255, 230]) // white at 90 %
  near(dark, [...INK_RGBA.slice(0, 3), 230]) // dark surface at 90 %
  expect(await rgba(header.getByText('Trendz Retail'), 'color')).not.toEqual(dark)
  await page.getByRole('button', { name: 'Open menu' }).click()
  expect(await rgba(page.locator('.bg-scrim\\/50'), 'background-color')).toEqual([0, 0, 0, 128])
})
