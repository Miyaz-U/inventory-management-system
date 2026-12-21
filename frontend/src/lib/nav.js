import { ArrowLeftRight, BarChart3, Building2, Bot, Boxes, Contact, History, LayoutDashboard, PackagePlus, Receipt, ScanBarcode, Settings, Shirt, ShoppingCart, Tags, Truck, UserCircle, Users } from 'lucide-react'

const ALL = ['admin', 'manager', 'cashier']
const MGR = ['admin', 'manager']

// Single source for navigation + route permissions (mirrors backend roles).
export const NAV = [
  { to: '/dashboard', label: 'Dashboard', icon: LayoutDashboard, roles: MGR },
  { to: '/pos', label: 'POS billing', icon: ScanBarcode, roles: ALL, section: 'Sales' },
  { to: '/sales', label: 'Sales history', icon: Receipt, roles: ALL, section: 'Sales' },
  { to: '/customers', label: 'Customers', icon: Contact, roles: ALL, section: 'Sales' },
  { to: '/reports', label: 'Reports', icon: BarChart3, roles: MGR, section: 'Sales' },
  { to: '/assistant', label: 'AI assistant', icon: Bot, roles: MGR, section: 'Insights' },
  { to: '/products', label: 'Products', icon: Shirt, roles: ALL, section: 'Catalogue' },
  { to: '/catalog', label: 'Brands & categories', icon: Tags, roles: MGR, section: 'Catalogue' },
  { to: '/inventory', label: 'Stock', icon: Boxes, roles: MGR, section: 'Inventory' },
  { to: '/movements', label: 'Stock movements', icon: History, roles: MGR, section: 'Inventory' },
  { to: '/transfers', label: 'Stock transfers', icon: ArrowLeftRight, roles: MGR, section: 'Inventory' },
  { to: '/replenishment', label: 'Replenishment', icon: PackagePlus, roles: MGR, section: 'Inventory' },
  { to: '/purchases', label: 'Purchases', icon: ShoppingCart, roles: MGR, section: 'Purchasing' },
  { to: '/suppliers', label: 'Suppliers', icon: Truck, roles: MGR, section: 'Purchasing' },
  { to: '/stores', label: 'Stores & locations', icon: Building2, roles: MGR, section: 'Administration' },
  { to: '/users', label: 'Users', icon: Users, roles: ['admin'], section: 'Administration' },
  { to: '/settings', label: 'Store settings', icon: Settings, roles: ['admin'], section: 'Administration' },
  { to: '/profile', label: 'My profile', icon: UserCircle, roles: ALL, section: 'Account' },
]

// Extra routes that are not in the menu: [path prefix, roles]
const EXTRA = [['/products/new', MGR], ['/products/', ALL], ['/purchases/', MGR], ['/labels', MGR], ['/sales/', ALL], ['/transfers/', MGR]]

export const navFor = (role) => NAV.filter((n) => n.roles.includes(role))
export function canAccess(role, path) {
  const extra = EXTRA.find(([p]) => (p.endsWith('/') ? path.startsWith(p) : path === p))
  if (extra) return extra[1].includes(role) && !(path.endsWith('/edit') && !MGR.includes(role))
  return NAV.some((n) => n.to === path && n.roles.includes(role))
}
export const homeFor = (role) => navFor(role)[0]?.to ?? '/profile'
