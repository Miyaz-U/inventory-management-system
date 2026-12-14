import { lazy, Suspense } from 'react'
import { Navigate, Route, Routes, useLocation } from 'react-router-dom'
import Layout from './components/Layout.jsx'
import { Spinner } from './components/ui.jsx'
import { useAuth } from './lib/auth.jsx'
import { canAccess, homeFor } from './lib/nav.js'
import Login from './pages/Login.jsx'
import NotFound from './pages/NotFound.jsx'
import Profile from './pages/Profile.jsx'
import Settings from './pages/Settings.jsx'
import Users from './pages/Users.jsx'

const Dashboard = lazy(() => import('./pages/Dashboard.jsx'))

export function RequireAuth({ children }) {
  const { user, loading } = useAuth()
  const location = useLocation()
  if (loading) return <Spinner />
  if (!user) return <Navigate to="/login" replace state={{ from: location.pathname }} />
  return children
}

export function RequireRole({ path, children }) {
  const { user } = useAuth()
  if (!canAccess(user.role, path)) return <Navigate to={homeFor(user.role)} replace state={{ denied: path }} />
  return children
}

function Home() {
  const { user } = useAuth()
  return <Navigate to={homeFor(user.role)} replace />
}

const guarded = (path, el) => (
  <RequireRole path={path}>
    <Suspense fallback={<Spinner />}>{el}</Suspense>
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
        <Route path="/users" element={guarded('/users', <Users />)} />
        <Route path="/settings" element={guarded('/settings', <Settings />)} />
        <Route path="/profile" element={guarded('/profile', <Profile />)} />
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
  )
}
