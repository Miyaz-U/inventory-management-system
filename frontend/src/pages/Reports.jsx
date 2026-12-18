import { Download } from 'lucide-react'
import { useState } from 'react'
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Alert, Button, Card, EmptyState, PageHeader, StatCard } from '../components/ui.jsx'
import { TableSkeleton } from '../components/Skeleton.jsx'
import { Table, Td } from '../components/widgets.jsx'
import { download } from '../lib/api.js'
import { formatCompactINR, formatDate, formatINR, formatNumber, toNumber } from '../lib/format.js'
import { qs, useListParams } from '../lib/hooks.js'
import { useChartColors } from '../lib/theme.jsx'
import { useApi } from '../lib/useApi.js'

const TABS = [
  ['daily', 'Daily sales'],
  ['inventory', 'Inventory'],
  ['low', 'Low stock'],
]

function DownloadButton({ path }) {
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  return (
    <span className="flex items-center gap-2">
      {error && <span className="text-xs text-red-600">{error}</span>}
      <Button variant="secondary" loading={busy} onClick={async () => {
        setBusy(true)
        setError('')
        try { await download(path) } catch (e) { setError(e.message) } finally { setBusy(false) }
      }}>
        <Download className="size-4" aria-hidden /> CSV
      </Button>
    </span>
  )
}


const DAILY_HEAD = ['Date', { label: 'Bills', right: true }, { label: 'Items', right: true }, { label: 'Sales', right: true }, { label: 'Refunds', right: true }, { label: 'Net', right: true }]

function DailySales({ lp }) {
  const range = { start: lp.get('start'), end: lp.get('end') }
  const { data, error, loading } = useApi(`/reports/daily-sales${qs(range)}`)
  const chart = useChartColors()
  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end gap-2">
        <label className="text-sm">From <input type="date" aria-label="From date" value={range.start} onChange={(e) => lp.set({ tab: 'daily', ...range, start: e.target.value })} className="ml-1 rounded-lg border-0 py-2 px-3 text-sm ring-1 ring-field" /></label>
        <label className="text-sm">To <input type="date" aria-label="To date" value={range.end} onChange={(e) => lp.set({ tab: 'daily', ...range, end: e.target.value })} className="ml-1 rounded-lg border-0 py-2 px-3 text-sm ring-1 ring-field" /></label>
        <span className="text-xs text-slate-500">Default: last 7 days</span>
        <span className="ml-auto"><DownloadButton path={`/reports/daily-sales${qs({ ...range, format: 'csv' })}`} /></span>
      </div>
      {error ? <Alert>{error}</Alert> : loading ? <TableSkeleton head={DAILY_HEAD} /> : (
        <>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <StatCard label="Net sales" value={formatINR(data.totals.net_sales, { whole: true })} sub={`${formatDate(data.start)} – ${formatDate(data.end)}`} />
            <StatCard label="Bills" value={formatNumber(data.totals.bills)} tone="blue" />
            <StatCard label="Items sold" value={formatNumber(data.totals.items)} tone="green" />
            <StatCard label="Refunds" value={formatINR(data.totals.refunds, { whole: true })} tone="amber" />
          </div>
          <Card title="Net sales by day">
            <div className="h-64">
              <ResponsiveContainer>
                <BarChart data={data.days.map((d) => ({ ...d, net: toNumber(d.net_sales) }))}>
                  <CartesianGrid strokeDasharray="3 3" vertical={false} stroke={chart.grid} />
                  <XAxis dataKey="date" tickFormatter={(d) => formatDate(d)} tick={{ fontSize: 12, fill: chart.axis }} />
                  <YAxis tickFormatter={formatCompactINR} tick={{ fontSize: 12, fill: chart.axis }} width={60} />
                  <Tooltip {...chart.tooltipProps} formatter={(v) => formatINR(v)} labelFormatter={(d) => formatDate(d, { weekday: 'short', day: '2-digit', month: 'short' })} />
                  <Bar dataKey="net" name="Net sales" fill={chart.sales} radius={[4, 4, 0, 0]} isAnimationActive={false} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </Card>
          <div className="grid gap-6 lg:grid-cols-3">
            <Card title="Day by day" className="lg:col-span-2">
              <Table head={DAILY_HEAD}>
                {data.days.map((d) => (
                  <tr key={d.date}>
                    <Td>{formatDate(d.date, { weekday: 'short', day: '2-digit', month: 'short' })}</Td>
                    <Td right>{d.bills}</Td><Td right>{formatNumber(d.items)}</Td><Td right>{formatINR(d.sales)}</Td>
                    <Td right>{formatINR(d.refunds)}</Td><Td right className="font-medium">{formatINR(d.net_sales)}</Td>
                  </tr>
                ))}
              </Table>
            </Card>
            <div className="space-y-6">
              <Card title="Payments (net of refunds)">
                <ul className="space-y-1 text-sm">
                  {data.payment_mix.map((m) => <li key={m.method} className="flex justify-between"><span className="capitalize">{m.method === 'upi' ? 'UPI' : m.method}</span><span>{formatINR(m.amount)}</span></li>)}
                </ul>
              </Card>
              <Card title="Top products — net units · net revenue">
                {data.top_products.length === 0 ? <EmptyState>No sales.</EmptyState> : (
                  <ol className="space-y-1 text-sm">
                    {data.top_products.map((p) => <li key={p.product_id} className="flex justify-between gap-2"><span className="truncate">{p.name}</span><span className="text-slate-500">{formatNumber(p.quantity)} · {formatINR(p.revenue, { whole: true })}</span></li>)}
                  </ol>
                )}
              </Card>
            </div>
          </div>
        </>
      )}
    </div>
  )
}

function StockReport({ low }) {
  const path = low ? '/reports/low-stock' : '/reports/inventory'
  const { data, error, loading } = useApi(path)
  if (error) return <Alert>{error}</Alert>
  if (loading) return <TableSkeleton head={['SKU', 'Product', { label: 'In stock', right: true }, { label: low ? 'Reorder level' : 'Value', right: true }]} label="Loading report…" />
  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center gap-4">
        {low ? (
          <StatCard label="Variants below reorder level" value={formatNumber(data.totals.variants)} tone="amber" />
        ) : (
          <div className="grid flex-1 gap-4 sm:grid-cols-3">
            <StatCard label="Units in stock" value={formatNumber(data.totals.units)} sub={`${data.totals.variants} variants`} />
            <StatCard label="Stock value (cost)" value={formatINR(data.totals.stock_value, { whole: true })} tone="green" />
            <StatCard label="Retail value" value={formatINR(data.totals.retail_value, { whole: true })} tone="blue" />
          </div>
        )}
        <span className="ml-auto"><DownloadButton path={`${path}?format=csv`} /></span>
      </div>
      <Card>
        <Table
          head={['Product', 'SKU', { label: 'Stock', right: true }, { label: 'Reorder at', right: true }, low ? { label: 'Shortfall', right: true } : { label: 'Avg cost', right: true, className: 'hidden md:table-cell' }, ...(low ? [] : [{ label: 'Value', right: true }])]}
          empty={data.rows.length === 0 && <EmptyState>{low ? 'Nothing is low on stock.' : 'No stock.'}</EmptyState>}
        >
          {data.rows.map((r) => (
            <tr key={r.sku}>
              <Td><span className="font-medium">{r.product}</span> <span className="text-slate-500">{r.size} · {r.color}</span><span className="block text-xs text-slate-500">{[r.brand, r.category].filter(Boolean).join(' · ')}</span></Td>
              <Td className="font-mono text-xs">{r.sku}</Td>
              <Td right className={toNumber(r.stock_qty) < toNumber(r.reorder_level) ? 'font-medium text-red-700' : ''}>{formatNumber(r.stock_qty)}</Td>
              <Td right>{formatNumber(r.reorder_level)}</Td>
              {low ? <Td right>{formatNumber(r.shortfall)}</Td> : <Td right className="hidden md:table-cell">{formatINR(r.avg_cost)}</Td>}
              {!low && <Td right>{formatINR(r.stock_value)}</Td>}
            </tr>
          ))}
        </Table>
      </Card>
    </div>
  )
}

export default function Reports() {
  const lp = useListParams({ tab: 'daily' })
  const tab = lp.get('tab')
  return (
    <>
      <PageHeader title="Reports" subtitle="Daily sales, inventory valuation and low stock" />
      <div role="tablist" className="mb-6 flex gap-1 rounded-lg bg-slate-100 p-1 sm:inline-flex">
        {TABS.map(([k, label]) => (
          <button key={k} role="tab" aria-selected={tab === k} onClick={() => lp.set({ tab: k })} className={`flex-1 rounded-md px-4 py-1.5 text-sm font-medium ${tab === k ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-600 hover:text-slate-900'}`}>
            {label}
          </button>
        ))}
      </div>
      {tab === 'daily' && <DailySales lp={lp} />}
      {tab === 'inventory' && <StockReport />}
      {tab === 'low' && <StockReport low />}
    </>
  )
}
