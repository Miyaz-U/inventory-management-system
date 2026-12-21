import { describe, expect, it, vi } from 'vitest'
import { api, ApiError, tokenStore } from './api.js'
import { formatCompactINR, formatINR, formatNumber } from './format.js'
import { canAccess, homeFor, navFor } from './nav.js'
import { json } from '../test/utils.jsx'

describe('format', () => {
  it('formats INR with Indian grouping', () => {
    expect(formatINR('123456.5')).toBe('₹1,23,456.50')
    expect(formatINR(1999.4, { whole: true })).toBe('₹1,999')
    expect(formatNumber('15.000')).toBe('15')
  })
  it('compacts large amounts', () => {
    expect(formatCompactINR(476380)).toBe('₹4.76 L')
    expect(formatCompactINR(25000000)).toBe('₹2.50 Cr')
    expect(formatCompactINR(950)).toBe('₹950')
  })
})

describe('nav permissions', () => {
  it('filters navigation by role', () => {
    const sales = ['/pos', '/sales', '/customers']
    const all = ['/dashboard', ...sales, '/reports', '/assistant', '/products', '/catalog', '/inventory', '/movements', '/transfers', '/replenishment', '/purchases', '/suppliers']
    expect(navFor('admin').map((n) => n.to)).toEqual([...all, '/stores', '/users', '/settings', '/profile'])
    expect(navFor('manager').map((n) => n.to)).toEqual([...all, '/stores', '/profile'])
    expect(navFor('cashier').map((n) => n.to)).toEqual([...sales, '/products', '/profile'])
  })
  it('decides access and home page', () => {
    expect(canAccess('manager', '/users')).toBe(false)
    expect(canAccess('admin', '/settings')).toBe(true)
    expect(homeFor('cashier')).toBe('/pos')
    expect(canAccess('cashier', '/sales/5/invoice')).toBe(true)
    expect(canAccess('cashier', '/reports')).toBe(false)
    expect(canAccess('cashier', '/products/12')).toBe(true)
    expect(canAccess('cashier', '/products/12/edit')).toBe(false)
    expect(canAccess('cashier', '/products/new')).toBe(false)
    expect(canAccess('manager', '/products/12/edit')).toBe(true)
    expect(canAccess('cashier', '/purchases/new')).toBe(false)
    expect(canAccess('manager', '/purchases/3')).toBe(true)
    expect(homeFor('manager')).toBe('/dashboard')
    // replenishment and purchase orders: managers and admins only
    expect(canAccess('cashier', '/replenishment')).toBe(false)
    expect(canAccess('manager', '/replenishment')).toBe(true)
    expect(canAccess('admin', '/replenishment')).toBe(true)
    expect(canAccess('cashier', '/purchases/orders/1')).toBe(false)
    // stock transfers (multi-store Phase 2): managers and admins only
    expect(canAccess('cashier', '/transfers')).toBe(false)
    expect(canAccess('cashier', '/transfers/4')).toBe(false)
    expect(canAccess('manager', '/transfers/new')).toBe(true)
    expect(canAccess('manager', '/transfers/4/edit')).toBe(true)
    expect(canAccess('cashier', '/purchases/orders/new')).toBe(false)
    expect(canAccess('manager', '/purchases/orders/1/edit')).toBe(true)
    expect(canAccess('cashier', '/suppliers')).toBe(false)
  })
})

describe('api client', () => {
  it('sends bearer token and JSON body', async () => {
    tokenStore.set('abc')
    const spy = vi.spyOn(globalThis, 'fetch').mockReturnValue(json(200, { ok: true }))
    await expect(api('/x', { method: 'POST', body: { a: 1 } })).resolves.toEqual({ ok: true })
    const [url, init] = spy.mock.calls[0]
    expect(url).toBe('/api/v1/x')
    expect(init.headers.Authorization).toBe('Bearer abc')
    expect(init.body).toBe('{"a":1}')
  })
  it('turns backend errors into readable messages', async () => {
    vi.spyOn(globalThis, 'fetch').mockReturnValueOnce(json(409, { detail: 'Username already exists' }))
    await expect(api('/users')).rejects.toMatchObject({ status: 409, message: 'Username already exists' })
    vi.spyOn(globalThis, 'fetch').mockReturnValueOnce(
      json(422, { detail: [{ loc: ['body', 'gstin'], msg: 'String should match pattern' }] }),
    )
    await expect(api('/settings')).rejects.toThrow('gstin: String should match pattern')
    vi.spyOn(globalThis, 'fetch').mockReturnValueOnce(json(404, { detail: { code: 'not_found', message: 'Nope' } }))
    await expect(api('/a')).rejects.toThrow('Nope')
  })
  it('reports network failures and expired sessions', async () => {
    vi.spyOn(globalThis, 'fetch').mockRejectedValueOnce(new TypeError('fail'))
    await expect(api('/x')).rejects.toBeInstanceOf(ApiError)
    tokenStore.set('old')
    const expired = vi.fn()
    window.addEventListener('auth:expired', expired)
    vi.spyOn(globalThis, 'fetch').mockReturnValueOnce(json(401, { detail: 'Not authenticated' }))
    await expect(api('/x')).rejects.toMatchObject({ status: 401 })
    expect(expired).toHaveBeenCalledOnce()
    window.removeEventListener('auth:expired', expired)
  })
  it('returns null for 204', async () => {
    vi.spyOn(globalThis, 'fetch').mockReturnValue(Promise.resolve(new Response(null, { status: 204 })))
    await expect(api('/x', { method: 'POST', body: {} })).resolves.toBeNull()
  })
})

describe('global text area rule', () => {
  it('makes every textarea non-resizable in the base styles (applied by the browser; checked in Playwright)', async () => {
    const { readFileSync } = await import('node:fs')
    const css = readFileSync(`${process.cwd()}/src/index.css`, 'utf8')
    expect(css).toMatch(/@layer base\s*{[\s\S]*textarea\s*{\s*resize:\s*none\s*!important;\s*overflow-y:\s*auto;\s*}/)
  })
})
