import { Card } from './ui.jsx'
import { Bone, SkeletonChart, SkeletonRegion, SkeletonStatCard, SkeletonTable } from './Skeleton.jsx'

export { Bone } // kept for existing imports

const TOP_HEAD = ['#', 'Product', { label: 'Net units', right: true }, { label: 'Net revenue', right: true }]

/**
 * Loading placeholder with the Dashboard's own layout: 4 stat cards, the sales-trend chart, the payment-mix chart
 * with its legend, and the top-products table. Built from the shared Skeleton parts; section titles and column
 * headings are fixed labels, not data, so they stay readable.
 */
export default function DashboardSkeleton({ label = 'Loading the latest figures…' }) {
  return (
    <SkeletonRegion label={label} testId="dashboard-skeleton">
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {[0, 1, 2, 3].map((i) => <SkeletonStatCard key={i} />)}
      </div>

      <div className="mt-6 grid grid-cols-1 gap-6 xl:grid-cols-3">
        <Card title="Net sales — last 30 days" className="xl:col-span-2" action={<Bone className="h-4 w-36" />}>
          <SkeletonChart />
        </Card>

        <Card title="Payment mix — 30 days">
          <SkeletonChart kind="ring" />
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
        <SkeletonTable head={TOP_HEAD} rows={5} />
      </Card>
    </SkeletonRegion>
  )
}
