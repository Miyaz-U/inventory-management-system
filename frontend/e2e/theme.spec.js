import { expect, test } from '@playwright/test'

// T1: theme foundation against the real app. Colours are compared as computed rgb() values.
const themeOf = (page) => page.evaluate(() => document.documentElement.getAttribute('data-theme'))
const bodyBg = (page) => page.evaluate(() => getComputedStyle(document.body).backgroundColor)
const LIGHT_BG = 'oklch(0.984 0.003 247.858)' // slate-50
const DARK_BG = 'oklch(0.129 0.042 264.695)' // slate-950 (dark page background)

async function login(page) {
  await page.goto('/login')
  await page.getByLabel('Username').fill('manager')
  await page.getByLabel('Password', { exact: true }).fill('password123')
  await page.getByRole('button', { name: 'Sign in' }).click()
}

test('switches immediately without a reload and keeps the choice after refresh and in a new tab', async ({ page, context }) => {
  await page.emulateMedia({ colorScheme: 'light' })
  await page.goto('/login')
  expect(await themeOf(page)).toBe('light')
  await expect(page.getByRole('radio', { name: 'System theme' })).toHaveAttribute('aria-checked', 'true')
  await page.evaluate(() => { window.__noReload = true })
  await page.getByRole('radio', { name: 'Dark theme' }).click()
  expect(await themeOf(page)).toBe('dark')
  expect(await bodyBg(page)).toBe(DARK_BG)
  expect(await page.evaluate(() => window.__noReload)).toBe(true) // same page: no reload happened
  expect(await page.evaluate(() => localStorage.getItem('trendz.theme'))).toBe('dark')

  await login(page)
  await expect(page.getByRole('navigation', { name: 'Main' })).toBeVisible()
  expect(await themeOf(page)).toBe('dark')
  await page.reload()
  await expect(page.getByRole('navigation', { name: 'Main' })).toBeVisible()
  expect(await themeOf(page)).toBe('dark')
  await expect(page.getByRole('radio', { name: 'Dark theme' }).first()).toHaveAttribute('aria-checked', 'true')

  const other = await context.newPage() // same browser profile, as after closing and reopening the app
  await other.goto('/login')
  expect(await themeOf(other)).toBe('dark')
  await other.close()

  await page.getByRole('navigation', { name: 'Main' }).locator('..').getByRole('radio', { name: 'Light theme' }).click()
  expect(await themeOf(page)).toBe('light')
  expect(await bodyBg(page)).toBe(LIGHT_BG)
})

test('the saved theme is applied before the app runs (no flash of the wrong theme)', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'light' })
  await page.goto('/login')
  await page.evaluate(() => localStorage.setItem('trendz.theme', 'dark'))
  // Block the React bundle: only index.html's inline script can set the theme now. (In the dev server
  // the stylesheet is injected by that bundle, so only the data-theme attribute the CSS keys on is checked.)
  await page.route('**/src/main.jsx', (r) => r.abort())
  await page.goto('/login')
  expect(await themeOf(page)).toBe('dark')
  expect(await page.evaluate(() => document.getElementById('root').childElementCount)).toBe(0) // React did not run
  await page.unroute('**/src/main.jsx')
  // and with React running, the first theme it sees is the same (no switch after load)
  await page.addInitScript(() => {
    window.__themes = []
    new MutationObserver(() => window.__themes.push(document.documentElement.getAttribute('data-theme')))
      .observe(document, { attributes: true, subtree: true, attributeFilter: ['data-theme'] })
  })
  await page.goto('/login')
  await expect(page.getByRole('radiogroup', { name: 'Theme' })).toBeVisible()
  expect(await page.evaluate(() => window.__themes)).not.toContain('light')
})

test('System follows the device setting live; an explicit choice overrides it', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'dark' })
  await page.goto('/login')
  expect(await themeOf(page)).toBe('dark')
  await page.emulateMedia({ colorScheme: 'light' })
  await expect.poll(() => themeOf(page)).toBe('light')
  await page.getByRole('radio', { name: 'Dark theme' }).click()
  await page.emulateMedia({ colorScheme: 'light' })
  expect(await themeOf(page)).toBe('dark')
})

test('a nested light area restores every light variable inside dark mode', async ({ page }) => {
  await page.goto('/login')
  await page.getByRole('radio', { name: 'Dark theme' }).click()
  const r = await page.evaluate(() => {
    const css = [...document.styleSheets].flatMap((s) => { try { return [...s.cssRules] } catch { return [] } })
    const block = css.find((x) => /^\[data-theme=["']dark["']\]$/.test(x.selectorText || ''))
    const darkVars = [...block.style].filter((p) => p.startsWith('--'))
    const box = document.createElement('div')
    box.setAttribute('data-theme', 'light')
    const inner = document.createElement('p') // nested, inherits only from the light wrapper
    inner.className = 'text-slate-500'
    box.append(inner)
    document.body.append(box)
    const root = getComputedStyle(document.documentElement)
    const cs = getComputedStyle(box)
    // reference: the same variables on a page with no theme at all (Tailwind's light defaults)
    document.documentElement.removeAttribute('data-theme')
    const ref = getComputedStyle(document.documentElement)
    const lightBlock = css.find((x) => /^\[data-theme=["']light["']\]$/.test(x.selectorText || ''))
    // inside the wrapper every variable must equal the light block's value and differ from the dark one;
    // where Tailwind emits a default for it (only for colours some class uses), it must equal that too
    const leaked = darkVars.filter((v) => {
      const got = cs.getPropertyValue(v).trim()
      const def = ref.getPropertyValue(v).trim()
      return got !== lightBlock.style.getPropertyValue(v).trim() || got === block.style.getPropertyValue(v).trim() || (def && got !== def)
    })
    const probe = (v) => { const p = document.createElement('p'); p.style.color = `var(${v})`; document.body.append(p); const c = getComputedStyle(p).color; p.remove(); return c }
    const out = { count: darkVars.length, leaked, scheme: cs.colorScheme, color: cs.color, refColor: probe('--color-slate-800'),
      innerColor: getComputedStyle(inner).color, refMuted: probe('--color-slate-500'), rootSlate: root.getPropertyValue('--color-slate-500') }
    document.documentElement.setAttribute('data-theme', 'dark')
    box.remove()
    return out
  })
  expect(r.count).toBeGreaterThan(40)
  expect(r.leaked).toEqual([])
  expect(r.scheme).toBe('light')
  expect(r.color).toBe(r.refColor) // text colour is reset, not inherited from the dark body
  expect(r.innerColor).toBe(r.refMuted)
  expect(r.innerColor).not.toBe(r.color)
})

test('the theme switch works on a phone @mobile', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'light' })
  await login(page)
  const header = page.locator('header')
  await header.getByRole('radio', { name: 'Dark theme' }).click()
  expect(await themeOf(page)).toBe('dark')
  await page.getByRole('button', { name: 'Open menu' }).click()
  const drawer = page.getByRole('navigation', { name: 'Main' }).locator('..')
  await expect(drawer.getByRole('radio', { name: 'Dark theme' })).toHaveAttribute('aria-checked', 'true')
  await drawer.getByRole('radio', { name: 'Light theme' }).click()
  expect(await themeOf(page)).toBe('light')
  const [sw, vw] = await page.evaluate(() => [document.documentElement.scrollWidth, window.innerWidth])
  expect(sw).toBeLessThanOrEqual(vw)
})
