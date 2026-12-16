import { Printer } from 'lucide-react'
import { useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import Barcode from '../components/Barcode.jsx'
import { Alert, Button, PageHeader } from '../components/ui.jsx'
import { TableSkeleton } from '../components/Skeleton.jsx'
import { formatINR } from '../lib/format.js'
import { useApi } from '../lib/useApi.js'

export default function Labels() {
  const [params] = useSearchParams()
  const { data: p, error, loading } = useApi(`/products/${params.get('product')}`)
  const [copies, setCopies] = useState({})
  if (loading) return <TableSkeleton head={['SKU', 'Variant', { label: 'Labels', right: true }]} label="Loading labels…" />
  if (error) return <Alert>{error}</Alert>
  const count = (v) => copies[v.id] ?? 1
  const labels = p.variants.filter((v) => v.is_active).flatMap((v) => Array.from({ length: count(v) }, (_, i) => ({ v, key: `${v.id}-${i}` })))
  return (
    <>
      <div className="print:hidden">
        <PageHeader title="Barcode labels" subtitle={`${p.name} (${p.style_code})`} actions={<Button onClick={() => window.print()}><Printer className="size-4" aria-hidden /> Print</Button>} />
        <div className="mb-6 flex flex-wrap gap-3">
          {p.variants.filter((v) => v.is_active).map((v) => (
            <label key={v.id} className="flex items-center gap-2 rounded-lg bg-white px-3 py-2 text-sm ring-1 ring-slate-200">
              {v.size} · {v.color}
              <input type="number" min="0" max="100" aria-label={`Copies of ${v.sku}`} value={count(v)} onChange={(e) => setCopies({ ...copies, [v.id]: Math.max(0, Math.min(100, Number(e.target.value) || 0)) })} className="w-16 rounded border-0 px-2 py-1 ring-1 ring-field" />
            </label>
          ))}
        </div>
      </div>
      {/* label sheet: always black on white (printing and scanning), in either theme */}
      <div data-theme="light" data-testid="label-sheet" className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4 print:grid-cols-4 print:gap-2">
        {labels.map(({ v, key }) => (
          <div key={key} className="break-inside-avoid rounded-lg bg-white p-3 text-center ring-1 ring-field" data-testid="label">
            <p className="truncate text-xs font-semibold">{p.name}</p>
            <p className="text-xs text-slate-600">{v.size} · {v.color}</p>
            <div className="my-1 flex justify-center"><Barcode code={v.barcode} height={40} module={1.3} /></div>
            <p className="text-sm font-bold">{formatINR(v.price)} <span className="text-[10px] font-normal text-slate-500">MRP {formatINR(p.mrp)} incl. taxes</span></p>
          </div>
        ))}
      </div>
    </>
  )
}
