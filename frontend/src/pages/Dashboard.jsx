import { AlertTriangle, IndianRupee, Package, Receipt, RefreshCw, ShoppingBag } from 'lucide-react'
import { Area, AreaChart, CartesianGrid, Cell, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import DashboardSkeleton from '../components/DashboardSkeleton.jsx'
import { Alert, Button, Card, EmptyState, PageHeader, StatCard } from '../components/ui.jsx'
import { formatCompactINR, formatDate, formatINR, formatNumber, toNumber } from '../lib/format.js'
import { useChartColors } from '../lib/theme.jsx'
import { useApi } from '../lib/useApi.js'

const METHOD = { cash: { label: 'Cash' }, upi: { label: 'UPI' }, card: { label: 'Card' } }

export default function Dashboard() {
  const { data, error, loading, reload } = useApi('/dashboard')
  const chart = useChartColors()
  // Refresh = a genuine reload: drop the figures on screen, fetch /dashboard again (bypassing the HTTP cache)
  // and replace the whole state with the response. useApi runs at most one reload at a time.
  const refresh = () => reload({ clear: true, fresh: true })

  const header = (
    <PageHeader
      title="Dashboard"
      subtitle="Today's performance and the last 30 days at a glance"
      actions={
        <Button variant="secondary" onClick={refresh} loading={loading} aria-busy={loading} aria-label="Refresh dashboard">
          {!loading && <RefreshCw className="size-4" aria-hidden />} {loading ? 'Refreshing…' : 'Refresh'}
        </Button>
      }
    />
  )
  if (loading || (!data && !error)) return <>{header}<DashboardSkeleton /></>
  if (error) {
    return (
      <>
        {header}
        <Alert>{error}</Alert>
        <div className="mt-3 flex flex-wrap items-center gap-3">
          <p className="text-sm text-slate-600">The dashboard could not be loaded, so no figures are shown.</p>
          <Button variant="secondary" onClick={refresh}>
            <RefreshCw className="size-4" aria-hidden /> Try again
          </Button>
        </div>
      </>
    )
  }

  const trend = data.sales_trend.map((d) => ({ ...d, net: toNumber(d.net_sales) }))
  const mix = data.payment_mix.map((m) => ({ ...m, value: toNumber(m.amount), ...METHOD[m.method], color: chart[m.method] }))
  const mixTotal = mix.reduce((s, m) => s + m.value, 0)
  const avgBill = data.last_30_days.bills ? toNumber(data.last_30_days.net_sales) / data.last_30_days.bills : 0

  return (
    <>
      {header}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard label="Today's sales" value={formatINR(data.today.sales)} sub={`Net of refunds · ${data.today.bills} bills issued`} icon={IndianRupee} />
        <StatCard label="Items sold today" value={formatNumber(data.today.items_sold)} sub={`Before returns · avg bill (30d) ${formatINR(avgBill, { whole: true })}`} icon={ShoppingBag} tone="blue" />
        <StatCard label="Stock value" value={formatCompactINR(data.stock_value)} sub={`${data.active_products} active products · at cost`} icon={Package} tone="green" />
        <StatCard label="Low-stock variants" value={formatNumber(data.low_stock_count)} sub="Below reorder level" icon={AlertTriangle} tone="amber" />
      </div>

      <div className="mt-6 grid grid-cols-1 gap-6 xl:grid-cols-3">
        <Card
          title="Net sales — last 30 days"
          className="xl:col-span-2"
          action={<span className="text-sm font-medium text-slate-600">{formatINR(data.last_30_days.net_sales, { whole: true })} · {data.last_30_days.bills} bills</span>}
        >
          <div className="h-72" aria-label="Sales trend chart">
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={trend} margin={{ left: 0, right: 8, top: 8 }}>
                <defs>
                  <linearGradient id="sales" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor={chart.sales} stopOpacity={0.25} />
                    <stop offset="100%" stopColor={chart.sales} stopOpacity={0} />
                  </linearGradient>
                </defs>
                <CartesianGrid strokeDasharray="3 3" stroke={chart.grid} vertical={false} />
                <XAxis dataKey="date" tickFormatter={(d) => formatDate(d)} tick={{ fontSize: 12, fill: chart.axis }} minTickGap={24} />
                <YAxis tickFormatter={formatCompactINR} tick={{ fontSize: 12, fill: chart.axis }} width={64} />
                <Tooltip
                  {...chart.tooltipProps}
                  formatter={(v) => [formatINR(v), 'Net sales']}
                  labelFormatter={(d) => formatDate(d, { weekday: 'short', day: 'numeric', month: 'short' })}
                />
                <Area isAnimationActive={false} type="monotone" dataKey="net" stroke={chart.sales} strokeWidth={2} fill="url(#sales)" />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        </Card>

        <Card title="Payment mix — 30 days">
          {mixTotal <= 0 ? (
            <EmptyState>No payments yet.</EmptyState>
          ) : (
            <>
              <div className="h-48">
                <ResponsiveContainer width="100%" height="100%">
                  <PieChart>
                    <Pie isAnimationActive={false} data={mix} dataKey="value" nameKey="label" innerRadius={50} outerRadius={80} paddingAngle={2}>
                      {mix.map((m) => (
                        <Cell key={m.method} fill={m.color} />
                      ))}
                    </Pie>
                    <Tooltip {...chart.tooltipProps} formatter={(v) => formatINR(v)} />
                  </PieChart>
                </ResponsiveContainer>
              </div>
              <ul className="mt-4 space-y-2 text-sm">
                {mix.map((m) => (
                  <li key={m.method} className="flex items-center justify-between">
                    <span className="flex items-center gap-2">
                      <span className="size-2.5 rounded-full" style={{ background: m.color }} />
                      {m.label}
                    </span>
                    <span className="font-medium">
                      {formatINR(m.value, { whole: true })}{' '}
                      <span className="text-slate-500">({Math.round((m.value / mixTotal) * 100)}%)</span>
                    </span>
                  </li>
                ))}
              </ul>
            </>
          )}
        </Card>
      </div>

      <Card title="Top products — 30 days" className="mt-6">
        {data.top_products.length === 0 ? (
          <EmptyState>No sales in the last 30 days.</EmptyState>
        ) : (
          <div className="overflow-x-auto">
            <table className="min-w-full text-sm">
              <thead>
                <tr className="text-left text-xs uppercase tracking-wide text-slate-500">
                  <th className="pb-2 font-medium">#</th>
                  <th className="pb-2 font-medium">Product</th>
                  <th className="pb-2 text-right font-medium">Net units</th>
                  <th className="pb-2 text-right font-medium">Net revenue</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {data.top_products.map((p, i) => (
                  <tr key={p.product_id}>
                    <td className="py-2.5 text-slate-500">{i + 1}</td>
                    <td className="py-2.5 font-medium text-slate-900">{p.name}</td>
                    <td className="py-2.5 text-right">{formatNumber(p.quantity)}</td>
                    <td className="py-2.5 text-right">{formatINR(p.revenue, { whole: true })}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="mt-2 text-xs text-slate-500">Net of returns and refunds processed in the last 30 days, the same basis as net sales.</p>
          </div>
        )}
      </Card>
      <p className="mt-4 flex items-center gap-1 text-xs text-slate-500">
        <Receipt className="size-3.5" aria-hidden /> Net sales are bill totals minus refunds, by store date (IST).
      </p>
    </>
  )
}
