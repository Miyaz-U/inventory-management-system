import { Pagination, SearchBox, Table, Td } from '../components/widgets.jsx'
import { Alert, Badge, Card, EmptyState, PageHeader } from '../components/ui.jsx'
import { TableSkeleton } from '../components/Skeleton.jsx'
import { formatDateTime, formatINR, formatNumber, toNumber } from '../lib/format.js'
import { qs, useListParams } from '../lib/hooks.js'
import { useApi } from '../lib/useApi.js'

export const MOVEMENT_TYPES = {
  purchase: ['Purchase', 'green'], stock_in: ['Stock in', 'green'], sale: ['Sale', 'blue'], return: ['Return', 'brand'],
  stock_out: ['Stock out', 'red'], adjustment: ['Adjustment', 'amber'],
}


const MOVEMENT_HEAD = ['Date', 'Type', 'Product', { label: 'Change', right: true }, { label: 'Balance', right: true }, { label: 'Unit cost', right: true, className: 'hidden md:table-cell' }, { label: 'Reason', className: 'hidden lg:table-cell' }, { label: 'By', className: 'hidden md:table-cell' }]

export default function Movements() {
  const lp = useListParams()
  const { data, error, loading } = useApi(`/inventory/movements${qs({ q: lp.get('q'), type: lp.get('type'), variant_id: lp.get('variant'), page: lp.page, page_size: 30 })}`)
  return (
    <>
      <PageHeader title="Stock movements" subtitle="Every change to stock, newest first" />
      <Card>
        <div className="mb-4 flex flex-col gap-2 sm:flex-row">
          <SearchBox value={lp.get('q')} onChange={(q) => lp.set({ q, type: lp.get('type') })} placeholder="Product or SKU" label="Search movements" />
          <select aria-label="Movement type" value={lp.get('type')} onChange={(e) => lp.set({ type: e.target.value, q: lp.get('q') })} className="rounded-lg border-0 bg-white py-2 pl-3 pr-8 text-sm ring-1 ring-field">
            <option value="">All types</option>
            {Object.entries(MOVEMENT_TYPES).map(([k, [label]]) => <option key={k} value={k}>{label}</option>)}
          </select>
        </div>
        {error ? <Alert>{error}</Alert> : loading ? <TableSkeleton head={MOVEMENT_HEAD} /> : (
          <>
            <Table
              head={MOVEMENT_HEAD}
              empty={data.items.length === 0 && <EmptyState>No movements.</EmptyState>}
            >
              {data.items.map((m) => {
                const [label, color] = MOVEMENT_TYPES[m.type] ?? [m.type, 'slate']
                const q = toNumber(m.quantity)
                return (
                  <tr key={m.id}>
                    <Td className="whitespace-nowrap text-slate-500">{formatDateTime(m.created_at)}</Td>
                    <Td><Badge color={color}>{label}</Badge></Td>
                    <Td><span className="font-medium">{m.product_name}</span> <span className="text-slate-500">{m.size} · {m.color}</span><span className="block font-mono text-xs text-slate-500">{m.sku}</span></Td>
                    <Td right className={q > 0 ? 'text-emerald-700' : 'text-red-700'}>{q > 0 ? '+' : ''}{formatNumber(q)}</Td>
                    <Td right>{formatNumber(m.balance_after)}</Td>
                    <Td right className="hidden md:table-cell">{formatINR(m.unit_cost)}</Td>
                    <Td className="hidden max-w-56 truncate lg:table-cell">{m.reason}</Td>
                    <Td className="hidden md:table-cell">{m.user_name ?? '—'}</Td>
                  </tr>
                )
              })}
            </Table>
            <Pagination page={data.page} pageSize={data.page_size} total={data.total} onPage={(page) => lp.set({ page, q: lp.get('q'), type: lp.get('type') })} />
          </>
        )}
      </Card>
    </>
  )
}
