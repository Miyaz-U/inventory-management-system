import { expect, test } from '@playwright/test'

// Permanent WCAG 2.1 AA contrast checks, light + dark, against the real backend and seeded demo data.
//  - 1.4.3  text: 4.5:1, large text (>= 24px, or >= 18.66px bold) 3:1 — every visible text node, SVG chart
//           labels, field values and placeholders, measured against the real (composited) background.
//  - 1.4.11 non-text: 3:1 — form-control borders (inputs, selects, text areas) and payment-mix pie colours.
//  - Disabled controls are exempt (WCAG "inactive user interface components"); they are listed separately
//    and the exemption is only granted to elements that really are :disabled / aria-disabled.
//  - Text hidden under an open overlay (scrim) is skipped: it is not what the user is reading.
// Deterministic: no fixed sleeps for data (each view waits for its own content), animations reduced, colours
// read from computed styles (any colour notation is normalised through a canvas), no external services.

test.use({ actionTimeout: 10_000, navigationTimeout: 20_000, reducedMotion: 'reduce' })

/** Runs in the page: contrast problems of the current view. */
function measure() {
  const cv = document.createElement('canvas').getContext('2d', { willReadFrequently: true })
  const rgba = (c) => {
    cv.clearRect(0, 0, 1, 1); cv.fillStyle = '#000'; cv.fillStyle = c; cv.fillRect(0, 0, 1, 1)
    const d = cv.getImageData(0, 0, 1, 1).data
    return [d[0], d[1], d[2], d[3] / 255]
  }
  const over = (top, under) => [0, 1, 2].map((i) => top[i] * top[3] + under[i] * (1 - top[3])).concat(1)
  const lum = ([r, g, b]) => [r, g, b].map((v) => v / 255)
    .map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4))
    .reduce((a, v, i) => a + v * [0.2126, 0.7152, 0.0722][i], 0)
  const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05) }
  const round = (n) => Math.round(n * 100) / 100
  const page0 = rgba(getComputedStyle(document.body).backgroundColor)
  /** Composited background behind `el` (stops at the first opaque layer). */
  const backgroundOf = (el) => {
    const layers = []
    for (let n = el; n && n.nodeType === 1; n = n.parentElement) {
      const c = rgba(getComputedStyle(n).backgroundColor)
      if (c[3] > 0) { layers.push(c); if (c[3] >= 1) break }
    }
    let bg = page0[3] >= 1 ? page0 : [255, 255, 255, 1]
    for (let i = layers.length - 1; i >= 0; i--) bg = over(layers[i], bg)
    return bg
  }
  const opacityOf = (el) => { let o = 1; for (let n = el; n && n.nodeType === 1; n = n.parentElement) o *= Number(getComputedStyle(n).opacity); return o }
  const shown = (el) => {
    const r = el.getBoundingClientRect(); const s = getComputedStyle(el)
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && opacityOf(el) > 0.05
  }
  // Covered by an overlay (e.g. the content behind the phone menu's scrim)?
  const covered = (el) => {
    const r = el.getBoundingClientRect()
    const x = r.left + r.width / 2; const y = r.top + r.height / 2
    if (x < 0 || y < 0 || x > innerWidth || y > innerHeight) return false // off-screen: not covered by an overlay
    const hit = document.elementFromPoint(x, y)
    return !!hit && !el.contains(hit) && !hit.contains(el) && !!hit.closest('.fixed')
  }
  const isDisabled = (el) => !!el.closest(':disabled, [aria-disabled="true"]')

  const failures = []; const exempt = []; const seen = new Set()
  const report = (list, item) => { const k = JSON.stringify(item); if (!seen.has(k)) { seen.add(k); list.push(item) } }

  const text = (el, colour, label, kind) => {
    if (!shown(el) || covered(el)) return
    const s = getComputedStyle(el)
    const bg = backgroundOf(el); const fg0 = rgba(colour)
    const fg = over([fg0[0], fg0[1], fg0[2], fg0[3] * opacityOf(el)], bg)
    const size = parseFloat(s.fontSize)
    const need = size >= 24 || (size >= 18.66 && Number(s.fontWeight) >= 700) ? 3 : 4.5
    const r = ratio(fg, bg)
    if (r >= need) return
    report(isDisabled(el) ? exempt : failures, { kind, text: label.slice(0, 50), ratio: round(r), need })
  }
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT)
  for (let t = walker.nextNode(); t; t = walker.nextNode()) {
    const label = t.textContent.trim(); const el = t.parentElement
    if (!label || !el || el.closest('script, style, noscript, option')) continue
    const svg = !!el.closest('svg')
    text(el, svg ? getComputedStyle(el).fill : getComputedStyle(el).color, label, svg ? 'chart label' : 'text')
  }
  const controls = [...document.querySelectorAll('input, select, textarea')]
    .filter((el) => !['checkbox', 'radio', 'hidden', 'range', 'color'].includes(el.type) && shown(el) && !covered(el))
  for (const el of controls) {
    if (el.value && el.tagName !== 'SELECT') text(el, getComputedStyle(el).color, `[value] ${el.value}`, 'field value')
    else if (el.placeholder) text(el, getComputedStyle(el, '::placeholder').color, `[placeholder] ${el.placeholder}`, 'placeholder')
    // 1.4.11: the 1px ring is the control's boundary (Tailwind ring = box-shadow "<colour> 0 0 0 1px").
    if (el === document.activeElement) continue // focused: the rose focus ring replaces the border
    const ring = getComputedStyle(el).boxShadow.split(/,(?![^(]*\))/).map((x) => x.trim())
      .find((x) => /0px 0px 0px 1px$/.test(x))
    const label = el.getAttribute('aria-label') || el.id || el.name || el.tagName
    if (!ring) { report(isDisabled(el) ? exempt : failures, { kind: 'border', text: label, ratio: 0, need: 3, note: 'no ring' }); continue }
    const bg = backgroundOf(el.parentElement)
    const r = ratio(over(rgba(ring.replace(/\s+0px 0px 0px 1px$/, '')), bg), bg)
    if (r < 3) report(isDisabled(el) ? exempt : failures, { kind: 'border', text: label, ratio: round(r), need: 3 })
  }
  const sectors = [...document.querySelectorAll('.recharts-pie-sector path')]
  for (const s of sectors) {
    const bg = backgroundOf(s.closest('.recharts-wrapper'))
    const r = ratio(rgba(s.getAttribute('fill')), bg)
    if (r < 3) report(failures, { kind: 'pie', text: s.getAttribute('fill'), ratio: round(r), need: 3 })
  }
  return {
    failures, exempt, controls: controls.length, sectors: sectors.length,
    overflow: document.documentElement.scrollWidth > innerWidth + 1,
  }
}

async function check(page, name, { minControls = 0, pie = false } = {}) {
  // Measure the loaded page, not its skeleton: page headings are already visible while content is loading.
  await expect(page.locator('[aria-busy="true"]'), `${name}: still loading`).toHaveCount(0)
  // Measure only once CSS transitions have settled (e.g. a button fading in from its disabled opacity).
  await page.waitForFunction(() => document.getAnimations().every((a) => a.playState !== 'running'))
  const r = await page.evaluate(measure)
  expect.soft(r.failures, `${name}: contrast failures`).toEqual([])
  expect.soft(r.overflow, `${name}: horizontal overflow`).toBe(false)
  if (minControls) expect.soft(r.controls, `${name}: form controls measured`).toBeGreaterThanOrEqual(minControls)
  if (pie) expect.soft(r.sectors, `${name}: pie sectors measured`).toBe(3)
  return r
}

async function signIn(page, theme) {
  await page.goto('/login')
  await page.evaluate((t) => { localStorage.setItem('trendz.theme', t); sessionStorage.clear() }, theme)
  await page.goto('/login')
  await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
  await expect(page.getByRole('button', { name: 'Sign in' })).toBeVisible()
  await check(page, 'login', { minControls: 2 })
  await page.getByLabel('Username').fill('admin')
  await page.getByLabel('Password', { exact: true }).fill('admin12345')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await page.waitForURL((u) => !u.pathname.startsWith('/login'))
}

async function ids(request) {
  const login = await request.post('/api/v1/auth/login', { data: { username: 'admin', password: 'admin12345' } })
  const h = { Authorization: `Bearer ${(await login.json()).access_token}` }
  const get = async (u) => (await request.get(`/api/v1${u}`, { headers: h })).json()
  const product = (await get('/products?page_size=1')).items[0]
  const sale = (await get('/sales?page_size=1')).items[0]
  const variant = (await get(`/products/${product.id}`)).variants[0]
  const po = await (await request.post('/api/v1/purchase-orders', {
    headers: h, data: { supplier_id: 1, items: [{ variant_id: variant.id, quantity: '5', unit_cost: '300' }] },
  })).json()
  for (const a of ['submit', 'approve']) await request.post(`/api/v1/purchase-orders/${po.id}/${a}`, { headers: h, data: {} })
  return { product: product.id, sale: sale.id, po: po.id }
}

const heading = (name) => async (p) => expect(p.getByRole('heading', { name, level: 1 })).toBeVisible()
const dialog = (button) => async (p) => {
  await p.getByRole('button', { name: button }).first().click()
  await expect(p.getByRole('dialog')).toBeVisible()
}
const table = async (p) => expect(p.getByRole('row').nth(1)).toBeVisible()

/** [name, url, ready(page), options] — `ready` waits for the view's own content before measuring. */
const DESKTOP = (id) => [
  ['dashboard', '/dashboard', async (p) => expect(p.locator('.recharts-pie-sector').first()).toBeVisible(), { pie: true }],
  ['products', '/products', table, { minControls: 1 }],
  ['product form errors', '/products/new', async (p) => {
    await p.getByRole('button', { name: 'Create product' }).click()
    await expect(p.getByRole('alert').first()).toBeVisible()
  }, { minControls: 8 }],
  ['product detail', `/products/${id.product}`, table],
  ['brands and categories', '/catalog', heading('Brands & categories'), { minControls: 2 }],
  ['stock', '/inventory', table, { minControls: 1 }],
  ['stock in dialog', '/inventory', async (p) => { await table(p); await dialog(/^Stock in /)(p) }, { minControls: 2 }],
  ['stock movements', '/movements', table, { minControls: 2 }],
  ['suppliers', '/suppliers', table, { minControls: 1 }],
  ['purchases', '/purchases', table, { minControls: 1 }],
  ['purchase orders', '/purchases?tab=orders', table],
  ['receive goods dialog', `/purchases/orders/${id.po}`, dialog(/receive goods/i), { minControls: 2 }],
  ['pos payment', '/pos', async (p) => {
    const box = p.getByLabel('Find product variant').first()
    await box.fill('TSH100-BLA-M'); await box.press('Enter')
    await p.getByRole('button', { name: /^Pay/ }).click()
    const d = p.getByRole('dialog', { name: 'Payment' })
    await d.getByLabel('Amount').fill('100')
    await d.getByRole('button', { name: /split payment/i }).click()
    await expect(d.getByTestId('upi-qr')).toBeVisible()
    await p.evaluate(() => document.activeElement?.blur())
  }, { minControls: 4 }],
  ['sales', '/sales', table, { minControls: 3 }],
  ['return dialog', `/sales/${id.sale}`, dialog(/^Return$/), { minControls: 1 }],
  ['customers', '/customers', table, { minControls: 1 }],
  ['reports', '/reports', async (p) => expect(p.getByTestId('stat-Net sales')).toBeVisible(), { minControls: 2 }],
  ['replenishment plan', '/replenishment', async (p) => {
    await p.getByRole('button', { name: 'Generate plan' }).click()
    await expect(p.getByText(/plan generated|existing plan/)).toBeVisible()
    await p.getByRole('button', { name: /^Show details for/ }).first().click()
  }],
  ['falling demand', '/replenishment?tab=falling', heading('Replenishment')],
  ['excess and dead stock', '/replenishment?tab=excess', heading('Replenishment')],
  ['festival calendar', '/replenishment?tab=calendar', async (p) => {
    await expect(p.getByRole('heading', { name: 'Festival calendar', level: 2 })).toBeVisible()
    await dialog(/add entry/i)(p)
  }, { minControls: 4 }],
  ['planning settings', '/replenishment?tab=settings', heading('Replenishment'), { minControls: 10 }],
  ['forecast check', '/replenishment?tab=check', heading('Replenishment')],
  ['assistant answer', '/assistant', async (p) => {
    await p.getByRole('button', { name: 'What should I reorder before the next festival?' }).first().click()
    await expect(p.getByText('Stock Replenishment Agent').nth(1)).toBeVisible({ timeout: 30_000 })
    await expect(p.getByText(/Advice only/)).toBeVisible()
  }, { minControls: 1 }],
  ['users', '/users', table],
  ['settings', '/settings', heading('Store settings'), { minControls: 6 }],
  ['profile', '/profile', heading('My profile'), { minControls: 3 }],
  ['not found', '/no-such-page', async (p) => expect(p.getByText('404')).toBeVisible()],
  ['error state', '/dashboard', async (p) => {
    await p.route('**/api/v1/dashboard', (r) => r.fulfill({ status: 500, body: '{"detail":{"code":"x","message":"Simulated server error"}}' }))
    await p.reload()
    await expect(p.getByText('Simulated server error')).toBeVisible()
  }],
  ['empty state', '/sales?q=zzzz-no-match', async (p) => expect(p.getByText(/no sales/i).first()).toBeVisible()],
]

for (const theme of ['light', 'dark']) {
  test(`WCAG AA contrast, every main view, ${theme} theme`, async ({ page, request }) => {
    test.setTimeout(6 * 60_000)
    const id = await ids(request)
    await signIn(page, theme)
    for (const [name, url, ready, opts] of DESKTOP(id)) {
      await test.step(name, async () => {
        await page.unrouteAll()
        await page.goto(url)
        await ready(page)
        await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
        await check(page, name, opts)
      })
    }
  })

  test(`WCAG AA contrast on a phone, ${theme} theme @mobile`, async ({ page }) => {
    test.setTimeout(3 * 60_000)
    await signIn(page, theme)
    const views = [
      ['dashboard', '/dashboard', async (p) => expect(p.locator('.recharts-pie-sector').first()).toBeVisible(), { pie: true }],
      ['pos', '/pos', heading('POS billing'), { minControls: 1 }],
      ['products', '/products', table, { minControls: 1 }],
      ['replenishment', '/replenishment?tab=settings', heading('Replenishment'), { minControls: 10 }],
      ['purchase orders', '/purchases?tab=orders', table],
      ['suppliers', '/suppliers', table, { minControls: 1 }],
      ['assistant', '/assistant', heading('AI assistant'), { minControls: 1 }],
    ]
    for (const [name, url, ready, opts] of views) {
      await test.step(name, async () => {
        await page.goto(url)
        await ready(page)
        await check(page, `phone ${name}`, opts)
      })
    }
    await test.step('menu open', async () => {
      await page.goto('/dashboard')
      await page.getByRole('button', { name: 'Open menu' }).click()
      await expect(page.getByRole('link', { name: 'Replenishment' })).toBeVisible()
      await check(page, 'phone menu')
    })
  })
}

test('disabled controls are the only contrast exemption', async ({ page }) => {
  await signIn(page, 'light')
  await page.goto('/settings')
  await expect(page.getByRole('heading', { name: 'Store settings', level: 1 })).toBeVisible()
  // A low-contrast disabled control is exempt; the same control enabled is reported.
  const probe = (disabled) => page.evaluate(([fn, disabled]) => {
    document.getElementById('a11y-probe')?.remove()
    const b = document.createElement('button')
    b.id = 'a11y-probe'; b.textContent = 'Probe'; b.disabled = disabled
    b.style.cssText = 'color:#cbd5e1;background:#fff;opacity:1'
    document.querySelector('main').prepend(b)
    const r = new Function(`return (${fn})()`)()
    b.remove()
    return { failed: r.failures.some((x) => x.text === 'Probe'), exempt: r.exempt.some((x) => x.text === 'Probe') }
  }, [measure.toString(), disabled])
  expect(await probe(true)).toEqual({ failed: false, exempt: true })
  expect(await probe(false)).toEqual({ failed: true, exempt: false })
})
