import { screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { mockApi, renderApp, USERS } from './test/utils.jsx'

// Route pages are loaded on first visit (React.lazy in App.jsx). These checks keep that working: the fallback is
// the page skeleton, a denied role is redirected before any page code loads, and every module a route loads has
// the export the route uses (a missing export would only fail when that route is opened).

describe('lazy-loaded routes', () => {
  // First in this file, so the Customers page module has not been loaded yet when the route opens.
  it('shows the page skeleton while a route page is loaded, then the page', async () => {
    mockApi({ 'GET /auth/me': [200, USERS.cashier], 'GET /customers': [200, { items: [], total: 0, page: 1, page_size: 25 }] })
    renderApp('/customers', { as: 'cashier' })
    // after the sign-in check ("Checking sign-in…"), the route's Suspense fallback: the page skeleton
    const label = await screen.findByText('Loading…')
    expect(label.closest('[data-testid="page-skeleton"]')).toBeInTheDocument()
    expect(document.querySelector('.animate-spin')).toBeNull()
    expect(await screen.findByRole('heading', { name: 'Customers' })).toBeInTheDocument()
  })

  it('redirects a role that may not open a route, without showing that page', async () => {
    mockApi({ 'GET /auth/me': [200, USERS.cashier] })
    renderApp('/users', { as: 'cashier' })
    expect(await screen.findByRole('heading', { name: 'POS billing' })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Users' })).not.toBeInTheDocument()
  })

  it.each([
    ['Catalog', 'default'], ['Inventory', 'default'], ['Labels', 'default'], ['Movements', 'default'],
    ['ProductDetail', 'default'], ['ProductForm', 'default'], ['Products', 'default'], ['Profile', 'default'],
    ['Suppliers', 'default'], ['Settings', 'default'], ['Stores', 'default'], ['Users', 'default'],
    ['POS', 'default'], ['Invoice', 'default'], ['Customers', 'default'], ['Dashboard', 'default'],
    ['Reports', 'default'], ['Assistant', 'default'], ['Replenishment', 'default'],
    ['Purchases', 'PurchaseList'], ['Purchases', 'PurchaseNew'], ['Purchases', 'PurchaseDetail'],
    ['PurchaseOrders', 'POForm'], ['PurchaseOrders', 'PODetail'],
    ['Transfers', 'TransferList'], ['Transfers', 'TransferForm'], ['Transfers', 'TransferDetail'],
    ['Sales', 'SaleList'], ['Sales', 'SaleDetail'],
  ])('pages/%s.jsx provides the %s export its route loads', async (file, name) => {
    const mod = await import(`./pages/${file}.jsx`)
    expect(typeof mod[name]).toBe('function')
  })
})
