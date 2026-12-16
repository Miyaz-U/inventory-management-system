import { Card } from './ui.jsx'

const cx = (...c) => c.filter(Boolean).join(' ')
const BARS = [45, 60, 40, 70, 55, 80, 50, 65, 35, 75, 58, 68] // sales-trend placeholder bar heights (%)

/** One placeholder shape. Theme-aware (slate-200 is remapped in dark mode); the pulse stops for reduced motion. */
export function Bone({ className }) {
  return <span aria-hidden className={cx('block rounded-md bg-slate-200 motion-safe:animate-pulse', className)} />
}

function StatCardSkeleton() {
  return (
    <div className="rounded-xl bg-white p-5 shadow-sm ring-1 ring-slate-200" data-testid="skeleton-stat">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <Bone className="h-4 w-24" />
          <Bone className="mt-2 h-7 w-32" />
          <Bone className="mt-2 h-3 w-20" />
        </div>
        <Bone className="size-9 rounded-lg" />
      </div>
    </div>
  )
}

/**
 * Loading placeholder with the Dashboard's own layout: 4 stat cards, the sales-trend chart, the payment-mix chart
 * with its legend, and the top-products table. Section titles are fixed labels, not data, so they stay readable.
 */
export default function DashboardSkeleton({ label = 'Loading the latest figures…' }) {
  return (
    <div role="status" aria-live="polite" aria-busy="true" data-testid="dashboard-skeleton">
      <span className="sr-only">{label}</span>
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {[0, 1, 2, 3].map((i) => <StatCardSkeleton key={i} />)}
      </div>

      <div className="mt-6 grid grid-cols-1 gap-6 xl:grid-cols-3">
        <Card title="Net sales — last 30 days" className="xl:col-span-2" action={<Bone className="h-4 w-36" />}>
          <div className="flex h-72 items-end gap-2 pl-16" data-testid="skeleton-chart">
            {BARS.map((h, i) => (
              <span key={i} aria-hidden className="block flex-1 rounded-t-md bg-slate-200 motion-safe:animate-pulse" style={{ height: `${h}%` }} />
            ))}
          </div>
        </Card>

        <Card title="Payment mix — 30 days">
          <div className="flex h-48 items-center justify-center" data-testid="skeleton-pie">
            <span aria-hidden className="block size-40 rounded-full border-[30px] border-slate-200 motion-safe:animate-pulse" />
          </div>
          <ul className="mt-4 space-y-2" aria-hidden>
            {[0, 1, 2].map((i) => (
              <li key={i} className="flex items-center justify-between">
                <span className="flex items-center gap-2"><Bone className="size-2.5 rounded-full" /><Bone className="h-4 w-12" /></span>
                <Bone className="h-4 w-24" />
              </li>
            ))}
          </ul>
        </Card>
      </div>

      <Card title="Top products — 30 days" className="mt-6">
        <div className="space-y-0 divide-y divide-slate-100" data-testid="skeleton-table">
          <div className="flex gap-4 pb-3"><Bone className="h-3 w-4" /><Bone className="h-3 w-20" /><Bone className="ml-auto h-3 w-16" /><Bone className="h-3 w-16" /></div>
          {[0, 1, 2, 3, 4].map((i) => (
            <div key={i} className="flex items-center gap-4 py-3" data-testid="skeleton-row">
              <Bone className="h-4 w-4" />
              <Bone className="h-4 w-40 max-w-[50%]" />
              <Bone className="ml-auto h-4 w-10" />
              <Bone className="h-4 w-16" />
            </div>
          ))}
        </div>
      </Card>
    </div>
  )
}
