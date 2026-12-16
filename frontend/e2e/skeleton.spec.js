import { expect, test } from '@playwright/test'

// Application-wide Skeleton UI against the real backend. Each page's main request is held back so the
// loading state can be inspected, then released so the real content must replace the skeleton.

/** page URL, the API path (pathname) to hold, and a test that the loaded content arrived. */
const PAGES = [
  { url: '/products', api: '/api/v1/products', done: (p) => p.getByRole('table') },
  { url: '/inventory', api: '/api/v1/inventory', done: (p) => p.getByRole('table') },
  { url: '/movements', api: '/api/v1/inventory/movements', done: (p) => p.getByRole('table') },
  { url: '/suppliers', api: '/api/v1/suppliers', done: (p) => p.getByRole('table') },
  { url: '/purchases', api: '/api/v1/purchases', done: (p) => p.getByRole('table') },
  { url: '/sales', api: '/api/v1/sales', done: (p) => p.getByRole('table') },
  { url: '/customers', api: '/api/v1/customers', done: (p) => p.getByRole('table') },
  { url: '/reports', api: '/api/v1/reports/daily-sales', done: (p) => p.getByTestId('stat-Net sales') },
  { url: '/users', api: '/api/v1/users', done: (p) => p.getByRole('table') },
  { url: '/settings', api: '/api/v1/settings', done: (p) => p.getByLabel('Store name') },
  { url: '/assistant', api: '/api/v1/ai/status', done: (p) => p.getByText('Stock Replenishment', { exact: false }).first() },
]

async function signIn(page, theme) {
  await page.goto('/login')
  await page.evaluate((t) => { localStorage.setItem('trendz.theme', t); sessionStorage.clear() }, theme)
  await page.goto('/login')
  await page.getByLabel('Username').fill('admin')
  await page.getByLabel('Password', { exact: true }).fill('admin12345')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('heading', { name: 'Dashboard' })).toBeVisible()
}

/** Open `url` with requests to `api` held; returns a function that lets them through. */
async function openHeld(page, url, api) {
  let release
  const held = new Promise((r) => { release = r })
  await page.route((u) => u.pathname === api, async (route) => { await held; await route.continue() })
  await page.goto(url)
  return release
}

const look = (page) => page.evaluate(() => {
  const region = document.querySelector('[role="status"][aria-busy="true"]')
  const bone = region?.querySelector('[data-skeleton]')
  let bg = region
  while (bg && getComputedStyle(bg).backgroundColor === 'rgba(0, 0, 0, 0)') bg = bg.parentElement
  return {
    found: !!bone,
    bone: bone && getComputedStyle(bone).backgroundColor,
    behind: bg ? getComputedStyle(bg).backgroundColor : null,
    animation: bone && getComputedStyle(bone).animationName,
    spinner: !!document.querySelector('main .animate-spin'),
    overflow: document.documentElement.scrollWidth > innerWidth + 1,
  }
})

for (const theme of ['light', 'dark']) {
  test(`every main page shows a skeleton, then its content (${theme})`, async ({ page }) => {
    await page.emulateMedia({ reducedMotion: 'no-preference' })
    await signIn(page, theme)
    for (const p of PAGES) {
      const release = await openHeld(page, p.url, p.api)
      await expect(page.locator('[role="status"][aria-busy="true"]').first(), p.url).toBeVisible()
      const l = await look(page)
      expect(l.found, `${p.url}: placeholder shapes`).toBe(true)
      expect(l.spinner, `${p.url}: no page spinner`).toBe(false)
      expect(l.bone, `${p.url}: placeholders stand out from their background`).not.toBe(l.behind)
      expect(l.animation, p.url).toBe('pulse')
      expect(l.overflow, `${p.url}: no sideways scrolling`).toBe(false)
      release()
      await expect(p.done(page), p.url).toBeVisible()
      await expect(page.locator('[role="status"][aria-busy="true"]'), `${p.url}: skeleton gone`).toHaveCount(0)
      await page.unrouteAll({ behavior: 'ignoreErrors' })
    }
  })
}

test('System theme follows the device setting; reduced motion stops the pulse', async ({ page }) => {
  const colours = {}
  for (const scheme of ['light', 'dark']) {
    await page.emulateMedia({ colorScheme: scheme, reducedMotion: 'no-preference' })
    await signIn(page, 'system')
    const release = await openHeld(page, '/products', '/api/v1/products')
    await expect(page.getByTestId('skeleton-table')).toBeVisible()
    colours[scheme] = (await look(page)).bone
    release()
    await page.unrouteAll({ behavior: 'ignoreErrors' })
  }
  expect(colours.dark).not.toBe(colours.light)

  await page.emulateMedia({ colorScheme: 'light', reducedMotion: 'reduce' })
  const release = await openHeld(page, '/products', '/api/v1/products')
  await expect(page.getByTestId('skeleton-table')).toBeVisible()
  expect((await look(page)).animation).toBe('none')
  release()
})

test('a failed load replaces the skeleton with the error message', async ({ page }) => {
  await signIn(page, 'light')
  await page.route((u) => u.pathname === '/api/v1/suppliers', (route) => route.fulfill({ status: 503, contentType: 'application/json', body: JSON.stringify({ detail: 'Service unavailable' }) }))
  await page.goto('/suppliers')
  await expect(page.getByText('Service unavailable')).toBeVisible()
  await expect(page.locator('[role="status"][aria-busy="true"]')).toHaveCount(0)
})

test('searching shows the table skeleton instead of the previous rows', async ({ page }) => {
  await signIn(page, 'light')
  await page.goto('/products')
  await expect(page.getByRole('table')).toBeVisible()
  let release
  const held = new Promise((r) => { release = r })
  await page.route((u) => u.pathname === '/api/v1/products' && u.searchParams.has('q'), async (route) => { await held; await route.continue() })
  await page.getByLabel('Search products').fill('zzz-no-such-product')
  await expect(page.getByTestId('skeleton-table')).toBeVisible()
  await expect(page.getByRole('table')).toHaveCount(0) // old rows are not kept on screen
  release()
  await expect(page.getByText('No products found.')).toBeVisible()
  await expect(page.getByTestId('skeleton-table')).toHaveCount(0)
})

test('skeletons keep the phone layout in both themes @mobile', async ({ page }) => {
  for (const theme of ['light', 'dark']) {
    await signIn(page, theme)
    for (const p of PAGES.filter((x) => ['/products', '/suppliers', '/reports', '/settings'].includes(x.url))) {
      const release = await openHeld(page, p.url, p.api)
      await expect(page.locator('[role="status"][aria-busy="true"]').first()).toBeVisible()
      const l = await look(page)
      expect(l.found, p.url).toBe(true)
      expect(l.overflow, `${p.url}: no sideways scrolling on a phone`).toBe(false)
      release()
      await expect(p.done(page), p.url).toBeVisible()
      await page.unrouteAll({ behavior: 'ignoreErrors' })
    }
  }
})
