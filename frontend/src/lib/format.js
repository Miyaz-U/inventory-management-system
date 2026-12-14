const inr = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 2 })
const inr0 = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 0 })
const num = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 3 })

export const toNumber = (v) => (v === null || v === undefined || v === '' ? 0 : Number(v))
export const formatINR = (v, { whole = false } = {}) => (whole ? inr0 : inr).format(toNumber(v))
export const formatNumber = (v) => num.format(toNumber(v))

export function formatCompactINR(v) {
  const n = toNumber(v)
  if (Math.abs(n) >= 1e7) return `₹${(n / 1e7).toFixed(2)} Cr`
  if (Math.abs(n) >= 1e5) return `₹${(n / 1e5).toFixed(2)} L`
  if (Math.abs(n) >= 1e3) return `₹${(n / 1e3).toFixed(1)}K`
  return formatINR(n, { whole: true })
}

export function formatDate(iso, opts = { day: '2-digit', month: 'short' }) {
  if (!iso) return ''
  const d = iso.length === 10 ? new Date(`${iso}T00:00:00`) : new Date(iso)
  return d.toLocaleDateString('en-IN', opts)
}

export function formatDateTime(iso) {
  if (!iso) return ''
  return new Date(iso).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' })
}
