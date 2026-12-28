import { lazy, Suspense } from 'react'
import { Navigate, Route, Routes, useLocation } from 'react-router-dom'
import Layout from './components/Layout.jsx'
import { PageSkeleton } from './components/Skeleton.jsx'
import { useAuth } from './lib/auth.jsx'
import { canAccess, homeFor } from './lib/nav.js'
import Login from './pages/Login.jsx'
import NotFound from './pages/NotFound.jsx'
// Every route page is its own chunk, loaded on first visit (the Suspense fallback below shows its skeleton).
// Login and NotFound stay in the main bundle: the first screen of a signed-out visit, and a tiny fallback.
// `named` loads a module that exports several pages; each module is still one chunk, shared by its pages.
const named = (load, name) => lazy(() => load().then((m) => ({ default: m[name] })))
const purchases = () => import('./pages/Purchases.jsx')
const purchaseOrders = () => import('./pages/PurchaseOrders.jsx')
const transfers = () => import('./pages/Transfers.jsx')
const sales = () => import('./pages/Sales.jsx')

const Catalog = lazy(() => import('./pages/Catalog.jsx'))
const Inventory = lazy(() => import('./pages/Inventory.jsx'))
const Labels = lazy(() => import('./pages/Labels.jsx'))
const Movements = lazy(() => import('./pages/Movements.jsx'))
const ProductDetail = lazy(() => import('./pages/ProductDetail.jsx'))
const ProductForm = lazy(() => import('./pages/ProductForm.jsx'))
const Products = lazy(() => import('./pages/Products.jsx'))
const Profile = lazy(() => import('./pages/Profile.jsx'))
const PurchaseList = named(purchases, 'PurchaseList')
const PurchaseNew = named(purchases, 'PurchaseNew')
const PurchaseDetail = named(purchases, 'PurchaseDetail')
const POForm = named(purchaseOrders, 'POForm')
const PODetail = named(purchaseOrders, 'PODetail')
const Suppliers = lazy(() => import('./pages/Suppliers.jsx'))
const TransferList = named(transfers, 'TransferList')
const TransferForm = named(transfers, 'TransferForm')
const TransferDetail = named(transfers, 'TransferDetail')
const Settings = lazy(() => import('./pages/Settings.jsx'))
const Stores = lazy(() => import('./pages/Stores.jsx'))
const Users = lazy(() => import('./pages/Users.jsx'))
const POS = lazy(() => import('./pages/POS.jsx'))
const SaleList = named(sales, 'SaleList')
const SaleDetail = named(sales, 'SaleDetail')
const Invoice = lazy(() => import('./pages/Invoice.jsx'))
const Customers = lazy(() => import('./pages/Customers.jsx'))
const Dashboard = lazy(() => import('./pages/Dashboard.jsx'))
const Reports = lazy(() => import('./pages/Reports.jsx'))
const Assistant = lazy(() => import('./pages/Assistant.jsx'))
const Replenishment = lazy(() => import('./pages/Replenishment.jsx'))

export function RequireAuth({ children }) {
  const { user, loading } = useAuth()
  const location = useLocation()
  if (loading) return <PageSkeleton label="Checking sign-in…" />
  if (!user) return <Navigate to="/login" replace state={{ from: location.pathname }} />
  return children
}

export function RequireRole({ path, children }) {
  const { user } = useAuth()
  const location = useLocation()
  if (!canAccess(user.role, path ?? location.pathname)) return <Navigate to={homeFor(user.role)} replace state={{ denied: path }} />
  return children
}

function Home() {
  const { user } = useAuth()
  return <Navigate to={homeFor(user.role)} replace />
}

const guarded = (path, el) => (
  <RequireRole path={path}>
    <Suspense fallback={<PageSkeleton />}>{el}</Suspense>
  </RequireRole>
)

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route
        element={
          <RequireAuth>
            <Layout />
          </RequireAuth>
        }
      >
        <Route index element={<Home />} />
        <Route path="/dashboard" element={guarded('/dashboard', <Dashboard />)} />
        <Route path="/stores" element={guarded('/stores', <Stores />)} />
        <Route path="/users" element={guarded('/users', <Users />)} />
        <Route path="/settings" element={guarded('/settings', <Settings />)} />
        <Route path="/profile" element={guarded('/profile', <Profile />)} />
        <Route path="/products" element={guarded('/products', <Products />)} />
        <Route path="/products/new" element={guarded('/products/new', <ProductForm />)} />
        <Route path="/products/:id" element={guarded(null, <ProductDetail />)} />
        <Route path="/products/:id/edit" element={guarded(null, <ProductForm />)} />
        <Route path="/labels" element={guarded('/labels', <Labels />)} />
        <Route path="/catalog" element={guarded('/catalog', <Catalog />)} />
        <Route path="/inventory" element={guarded('/inventory', <Inventory />)} />
        <Route path="/movements" element={guarded('/movements', <Movements />)} />
        <Route path="/transfers" element={guarded('/transfers', <TransferList />)} />
        <Route path="/transfers/new" element={guarded('/transfers/new', <TransferForm />)} />
        <Route path="/transfers/:id" element={guarded(null, <TransferDetail />)} />
        <Route path="/transfers/:id/edit" element={guarded(null, <TransferForm />)} />
        <Route path="/suppliers" element={guarded('/suppliers', <Suppliers />)} />
        <Route path="/purchases" element={guarded('/purchases', <PurchaseList />)} />
        <Route path="/purchases/new" element={guarded(null, <PurchaseNew />)} />
        <Route path="/purchases/:id" element={guarded(null, <PurchaseDetail />)} />
        <Route path="/purchases/orders/new" element={guarded(null, <POForm />)} />
        <Route path="/purchases/orders/:id" element={guarded(null, <PODetail />)} />
        <Route path="/purchases/orders/:id/edit" element={guarded(null, <POForm />)} />
        <Route path="/replenishment" element={guarded('/replenishment', <Replenishment />)} />
        <Route path="/pos" element={guarded('/pos', <POS />)} />
        <Route path="/sales" element={guarded('/sales', <SaleList />)} />
        <Route path="/sales/:id" element={guarded(null, <SaleDetail />)} />
        <Route path="/sales/:id/invoice" element={guarded(null, <Invoice />)} />
        <Route path="/customers" element={guarded('/customers', <Customers />)} />
        <Route path="/reports" element={guarded('/reports', <Reports />)} />
        <Route path="/assistant" element={guarded('/assistant', <Assistant />)} />
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
  )
}
