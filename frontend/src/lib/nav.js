import { LayoutDashboard, Settings, UserCircle, Users } from 'lucide-react'

// Single source for navigation + route permissions (mirrors backend roles).
export const NAV = [
  { to: '/dashboard', label: 'Dashboard', icon: LayoutDashboard, roles: ['admin', 'manager'] },
  { to: '/users', label: 'Users', icon: Users, roles: ['admin'] },
  { to: '/settings', label: 'Store settings', icon: Settings, roles: ['admin'] },
  { to: '/profile', label: 'My profile', icon: UserCircle, roles: ['admin', 'manager', 'cashier'] },
]

export const navFor = (role) => NAV.filter((n) => n.roles.includes(role))
export const canAccess = (role, path) => NAV.some((n) => n.to === path && n.roles.includes(role))
export const homeFor = (role) => navFor(role)[0]?.to ?? '/profile'
