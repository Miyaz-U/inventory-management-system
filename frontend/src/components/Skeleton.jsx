import { Card } from './ui.jsx'

// Skeleton UI: placeholders shaped like the content they stand in for, shown only while that content loads.
//  - Colours use slate-200 / slate-100, which the theme remaps in dark mode; inside a data-theme="light" area
//    (invoice) they stay light.
//  - The pulse is `motion-safe:` only, so it stops when the user prefers reduced motion.
//  - Shapes are aria-hidden; each loading region is announced once by <SkeletonRegion> (role="status").
//  - Fixed labels (card titles, table headings) are real text, so the layout does not shift when data arrives.

const cx = (...c) => c.filter(Boolean).join(' ')
const WIDTHS = ['w-3/4', 'w-1/2', 'w-2/3', 'w-5/6', 'w-2/5', 'w-3/5']

/** One placeholder shape. */
export function Bone({ className, style }) {
  return <span aria-hidden data-skeleton="" style={style} className={cx('block rounded-md bg-slate-200 motion-safe:animate-pulse', className)} />
}

/** Announces a loading region once to assistive technology and marks it busy. */
export function SkeletonRegion({ label = 'Loading…', className, testId = 'skeleton', children }) {
  return (
    <div role="status" aria-live="polite" aria-busy="true" data-testid={testId} className={className}>
      <span className="sr-only">{label}</span>
      {children}
    </div>
  )
}

export function SkeletonText({ lines = 3, className }) {
  return (
    <div className={cx('space-y-2', className)} aria-hidden>
      {Array.from({ length: lines }, (_, i) => <Bone key={i} className={cx('h-3.5', i === lines - 1 ? 'w-2/5' : WIDTHS[i % WIDTHS.length])} />)}
    </div>
  )
}

export function SkeletonHeading({ className }) {
  return <Bone className={cx('h-7 w-48', className)} />
}

/** Same frame as <StatCard>. */
export function SkeletonStatCard() {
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

/** A <Card> whose body is placeholder lines (or `children`). The title is a fixed label and stays readable. */
export function SkeletonCard({ title, className, lines = 3, children }) {
  return <Card title={title} className={className}>{children ?? <SkeletonText lines={lines} />}</Card>
}

/**
 * Same markup as the shared <Table>: real column headings (fixed labels) over placeholder rows, so widths and
 * row heights match the loaded table. `head` takes the same entries as <Table head>, or a column count.
 */
export function SkeletonTable({ head = 5, rows = 6 }) {
  const cols = typeof head === 'number' ? Array.from({ length: head }, () => '') : head
  return (
    <div className="-mx-5 overflow-x-auto px-5" data-testid="skeleton-table">
      <table className="min-w-full text-sm" aria-hidden>
        <thead>
          <tr className="text-left text-xs uppercase tracking-wide text-slate-500">
            {cols.map((h, i) => (
              <th key={i} className={cx('whitespace-nowrap pb-2 pr-4 font-medium', h?.right && 'text-right', h?.className)}>
                {h?.label ?? h ?? ''}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {Array.from({ length: rows }, (_, r) => (
            <tr key={r} data-testid="skeleton-row">
              {cols.map((h, c) => (
                <td key={c} className="py-3 pr-4">
                  <Bone className={cx('h-4', c === 0 ? 'w-32' : 'w-16', h?.right && 'ml-auto')} />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

const BARS = [45, 60, 40, 70, 55, 80, 50, 65, 35, 75, 58, 68]

/** Bar-chart or ring (pie/donut) placeholder. */
export function SkeletonChart({ kind = 'bars', className }) {
  if (kind === 'ring') {
    return (
      <div className={cx('flex h-48 items-center justify-center', className)} data-testid="skeleton-pie">
        <span aria-hidden data-skeleton="" className="block size-40 rounded-full border-[30px] border-slate-200 motion-safe:animate-pulse" />
      </div>
    )
  }
  return (
    <div className={cx('flex h-72 items-end gap-2 pl-16', className)} data-testid="skeleton-chart">
      {BARS.map((h, i) => <Bone key={i} className="flex-1 rounded-b-none" style={{ height: `${h}%` }} />)}
    </div>
  )
}

export function SkeletonThumbnail({ className }) {
  return <Bone className={cx('size-12 rounded-lg', className)} />
}

/** Label + input-sized placeholder. */
export function SkeletonField({ className }) {
  return (
    <div className={className} data-testid="skeleton-field">
      <Bone className="h-4 w-24" />
      <Bone className="mt-1.5 h-9 w-full rounded-lg" />
    </div>
  )
}

export function SkeletonForm({ fields = 6, columns = 2 }) {
  return (
    <div className={cx('grid grid-cols-1 gap-4', columns > 1 && 'sm:grid-cols-2')}>
      {Array.from({ length: fields }, (_, i) => <SkeletonField key={i} />)}
    </div>
  )
}

export function SkeletonList({ items = 4 }) {
  return (
    <ul className="divide-y divide-slate-100" aria-hidden data-testid="skeleton-list">
      {Array.from({ length: items }, (_, i) => (
        <li key={i} className="flex items-center justify-between gap-4 py-3">
          <Bone className={cx('h-4', WIDTHS[i % WIDTHS.length])} />
          <Bone className="h-4 w-16" />
        </li>
      ))}
    </ul>
  )
}

// ---------- region-level layouts (each is one announced loading region) ----------

/** A list or table area inside an existing card: the table skeleton announced as loading. */
export function TableSkeleton({ head, rows, label = 'Loading…' }) {
  return <SkeletonRegion label={label}><SkeletonTable head={head} rows={rows} /></SkeletonRegion>
}

/** Plain-list area (e.g. inside a dialog). */
export function ListSkeleton({ items, label = 'Loading…' }) {
  return <SkeletonRegion label={label}><SkeletonList items={items} /></SkeletonRegion>
}

/** A form area: fields in a card. */
export function FormSkeleton({ title, fields = 6, columns = 2, label = 'Loading…' }) {
  return (
    <SkeletonRegion label={label}>
      <Card title={title}><SkeletonForm fields={fields} columns={columns} /></Card>
    </SkeletonRegion>
  )
}

/** A detail page: summary card(s) beside or above a line-items table. */
export function DetailSkeleton({ cards = 2, head, rows = 4, label = 'Loading…' }) {
  return (
    <SkeletonRegion label={label}>
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-1">
          {Array.from({ length: cards }, (_, i) => <SkeletonCard key={i} lines={i === 0 ? 4 : 3} />)}
        </div>
        <Card className="lg:col-span-2"><SkeletonTable head={head} rows={rows} /></Card>
      </div>
    </SkeletonRegion>
  )
}

/** A whole page whose code or session is still loading: header, then a card with a table. */
export function PageSkeleton({ label = 'Loading…' }) {
  return (
    <SkeletonRegion label={label} testId="page-skeleton">
      <div className="mb-6">
        <SkeletonHeading />
        <Bone className="mt-2 h-4 w-72 max-w-full" />
      </div>
      <Card><SkeletonTable head={5} rows={6} /></Card>
    </SkeletonRegion>
  )
}
