import { ArrowLeft, Printer } from 'lucide-react'
import { Link, useParams } from 'react-router-dom'
import { Alert, Button } from '../components/ui.jsx'
import { DetailSkeleton } from '../components/Skeleton.jsx'
import { formatDateTime, formatINR, formatNumber, toNumber } from '../lib/format.js'
import { useApi } from '../lib/useApi.js'

const METHOD = { cash: 'Cash', upi: 'UPI', card: 'Card', exchange: 'Exchange credit' }

/** Printable GST tax invoice (fits A4 and 80 mm thermal paper). */
export default function Invoice() {
  const { id } = useParams()
  const sale = useApi(`/sales/${id}`)
  const store = useApi('/pos/store')
  if (sale.error || store.error) return <Alert>{sale.error || store.error}</Alert>
  if (!sale.data || !store.data) return <DetailSkeleton cards={1} head={['Item', { label: 'Qty', right: true }, { label: 'Rate', right: true }, { label: 'Amount', right: true }]} label="Loading invoice…" />
  const s = sale.data
  const st = store.data
  const byRate = {}
  for (const it of s.items) {
    const r = (byRate[it.gst_rate] ??= { taxable: 0, tax: 0 })
    r.taxable += toNumber(it.taxable_value)
    r.tax += toNumber(it.tax_amount)
  }
  return (
    <div>
      <div className="mb-4 flex gap-2 print:hidden">
        <Link to={`/sales/${s.id}`}><Button variant="secondary"><ArrowLeft className="size-4" aria-hidden /> Back</Button></Link>
        <Button onClick={() => window.print()}><Printer className="size-4" aria-hidden /> Print</Button>
      </div>
      <article data-theme="light" className="mx-auto max-w-2xl bg-white p-6 text-sm text-slate-900 shadow-sm ring-1 ring-slate-200 print:max-w-none print:p-0 print:shadow-none print:ring-0" aria-label="Tax invoice">
        <header className="border-b border-dashed border-slate-300 pb-3 text-center">
          <h1 className="text-xl font-semibold">{st.store_name}</h1>
          {st.address && <p>{st.address}</p>}
          {st.phone && <p>Phone {st.phone}</p>}
          {st.gstin && <p>GSTIN {st.gstin}</p>}
          <p className="mt-2 font-semibold uppercase tracking-wide">Tax invoice</p>
        </header>
        <div className="flex flex-wrap justify-between gap-2 border-b border-dashed border-slate-300 py-2">
          <span>Invoice <strong>{s.invoice_no}</strong></span>
          <span>{formatDateTime(s.created_at)}</span>
          <span className="w-full">Customer: {s.customer_name ? `${s.customer_name} · ${s.customer_phone}` : 'Walk-in'} · Cashier: {s.cashier_name}</span>
        </div>
        <table className="w-full border-b border-dashed border-slate-300">
          <thead>
            <tr className="text-left text-xs uppercase">
              <th className="py-1">Item</th><th className="py-1 text-right">Qty</th><th className="py-1 text-right">Rate</th><th className="py-1 text-right">Amount</th>
            </tr>
          </thead>
          <tbody>
            {s.items.map((it) => (
              <tr key={it.id} className="align-top">
                <td className="py-1">
                  {it.name} ({it.size}/{it.color})
                  <span className="block text-xs text-slate-500">{it.sku} · GST {formatNumber(it.gst_rate)}%{toNumber(it.discount) > 0 && ` · disc ${formatINR(it.discount)}`}</span>
                </td>
                <td className="py-1 text-right">{formatNumber(it.quantity)}</td>
                <td className="py-1 text-right">{formatINR(it.unit_price)}</td>
                <td className="py-1 text-right">{formatINR(it.net_amount)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <dl className="space-y-0.5 border-b border-dashed border-slate-300 py-2">
          <Row k="Subtotal" v={formatINR(s.subtotal)} />
          {toNumber(s.discount_total) > 0 && <Row k="Discount" v={`−${formatINR(s.discount_total)}`} />}
          <Row k="Taxable value" v={formatINR(s.taxable_total)} />
          <Row k="CGST" v={formatINR(s.cgst)} />
          <Row k="SGST" v={formatINR(s.sgst)} />
          {toNumber(s.round_off) !== 0 && <Row k="Round off" v={formatINR(s.round_off)} />}
          <Row k="Total" v={formatINR(s.total)} strong />
        </dl>
        <table className="w-full border-b border-dashed border-slate-300 text-xs" aria-label="GST summary">
          <thead><tr className="text-left"><th className="py-1">GST %</th><th className="py-1 text-right">Taxable</th><th className="py-1 text-right">CGST</th><th className="py-1 text-right">SGST</th></tr></thead>
          <tbody>
            {Object.entries(byRate).map(([rate, r]) => (
              <tr key={rate}>
                <td>{formatNumber(rate)}%</td><td className="text-right">{formatINR(r.taxable)}</td>
                <td className="text-right">{formatINR(r.tax / 2)}</td><td className="text-right">{formatINR(r.tax - Math.round((r.tax / 2) * 100) / 100)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <div className="py-2">
          {s.payments.map((p) => <Row key={p.id} k={`Paid by ${METHOD[p.method] ?? p.method}${p.reference ? ` (${p.reference})` : ''}`} v={formatINR(p.amount)} />)}
          {s.returns.map((r) => <Row key={r.id} k={`Return ${r.number}`} v={`−${formatINR(r.refund_total)}`} />)}
        </div>
        <footer className="pt-2 text-center text-xs text-slate-500">
          Prices include GST. Returns accepted within {st.return_window_days} days with this invoice. Thank you for shopping with us!
        </footer>
      </article>
    </div>
  )
}

function Row({ k, v, strong }) {
  return (
    <div className={`flex justify-between ${strong ? 'text-base font-semibold' : ''}`}>
      <dt>{k}</dt>
      <dd>{v}</dd>
    </div>
  )
}
