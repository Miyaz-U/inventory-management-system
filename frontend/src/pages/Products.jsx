import { Plus } from 'lucide-react'
import { Link, useNavigate } from 'react-router-dom'
import { Pagination, SearchBox, Table, Td } from '../components/widgets.jsx'
import { Alert, Badge, Button, Card, EmptyState, PageHeader } from '../components/ui.jsx'
import { TableSkeleton } from '../components/Skeleton.jsx'
import { useAuth } from '../lib/auth.jsx'
import { formatINR, formatNumber } from '../lib/format.js'
import { qs, useListParams } from '../lib/hooks.js'
import { useApi } from '../lib/useApi.js'


const PRODUCT_HEAD = ['Product', 'Style code', { label: 'Brand', className: 'hidden md:table-cell' }, { label: 'Category', className: 'hidden md:table-cell' }, { label: 'MRP', right: true }, { label: 'Price', right: true }, { label: 'Variants', right: true }, { label: 'Stock', right: true }, '']

export default function Products() {
  const { user } = useAuth()
  const navigate = useNavigate()
  const lp = useListParams()
  const brands = useApi('/brands')
  const cats = useApi('/categories')
  const { data, error, loading } = useApi(
    `/products${qs({ q: lp.get('q'), brand_id: lp.get('brand'), category_id: lp.get('cat'), page: lp.page, page_size: 20 })}`,
  )
  const canEdit = user.role !== 'cashier'
  const filterCls = 'rounded-lg border-0 bg-white py-2 pl-3 pr-8 text-sm ring-1 ring-field'

  return (
    <>
      <PageHeader
        title="Products"
        subtitle="Styles with their size and colour variants"
        actions={canEdit && <Button onClick={() => navigate('/products/new')}><Plus className="size-4" aria-hidden /> New product</Button>}
      />
      <Card>
        <div className="mb-4 flex flex-col gap-2 sm:flex-row">
          <SearchBox value={lp.get('q')} onChange={(q) => lp.set({ q })} placeholder="Name, style code, SKU or barcode" label="Search products" />
          <select aria-label="Filter by brand" className={filterCls} value={lp.get('brand')} onChange={(e) => lp.set({ brand: e.target.value })}>
            <option value="">All brands</option>
            {brands.data?.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
          </select>
          <select aria-label="Filter by category" className={filterCls} value={lp.get('cat')} onChange={(e) => lp.set({ cat: e.target.value })}>
            <option value="">All categories</option>
            {cats.data?.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
        </div>
        {error ? <Alert>{error}</Alert> : loading ? <TableSkeleton head={PRODUCT_HEAD} /> : (
          <>
            <Table
              head={PRODUCT_HEAD}
              empty={data.items.length === 0 && <EmptyState>No products found.</EmptyState>}
            >
              {data.items.map((p) => (
                <tr key={p.id} className="hover:bg-slate-50">
                  <Td><Link to={`/products/${p.id}`} className="font-medium text-slate-900 hover:text-brand-600">{p.name}</Link></Td>
                  <Td className="font-mono text-xs text-slate-600">{p.style_code}</Td>
                  <Td className="hidden md:table-cell">{p.brand?.name ?? '—'}</Td>
                  <Td className="hidden md:table-cell">{p.category?.name ?? '—'}</Td>
                  <Td right>{formatINR(p.mrp)}</Td>
                  <Td right>{formatINR(p.selling_price)}</Td>
                  <Td right>{p.variant_count}</Td>
                  <Td right>{formatNumber(p.total_stock)}</Td>
                  <Td>{!p.is_active && <Badge color="red">Inactive</Badge>}</Td>
                </tr>
              ))}
            </Table>
            <Pagination page={data.page} pageSize={data.page_size} total={data.total} onPage={(page) => lp.set({ page })} />
          </>
        )}
      </Card>
    </>
  )
}
