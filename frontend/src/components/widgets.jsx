import { ChevronLeft, ChevronRight, Search } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { api } from '../lib/api.js'
import { formatINR, formatNumber } from '../lib/format.js'
import { useDebounced } from '../lib/hooks.js'

export function SearchBox({ value, onChange, placeholder = 'Search…', label = 'Search' }) {
  const [text, setText] = useState(value)
  const debounced = useDebounced(text)
  const first = useRef(true)
  useEffect(() => {
    if (first.current) {
      first.current = false
      return
    }
    if (debounced !== value) onChange(debounced)
  }, [debounced]) // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <div className="relative w-full sm:max-w-xs">
      <Search className="pointer-events-none absolute left-3 top-2.5 size-4 text-slate-400" aria-hidden />
      <input
        type="search"
        aria-label={label}
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder={placeholder}
        className="block w-full rounded-lg border-0 bg-white py-2 pl-9 pr-3 text-sm ring-1 ring-slate-300 focus:ring-2 focus:ring-brand-500 focus:outline-none"
      />
    </div>
  )
}

export function Pagination({ page, pageSize, total, onPage }) {
  const pages = Math.max(1, Math.ceil(total / pageSize))
  if (total <= pageSize) return <p className="mt-4 text-xs text-slate-500">{total} record{total === 1 ? '' : 's'}</p>
  return (
    <div className="mt-4 flex items-center justify-between text-sm text-slate-600">
      <span>
        {(page - 1) * pageSize + 1}–{Math.min(page * pageSize, total)} of {total}
      </span>
      <div className="flex gap-1">
        <button className="rounded-lg p-1.5 ring-1 ring-slate-300 disabled:opacity-40" disabled={page <= 1} onClick={() => onPage(page - 1)} aria-label="Previous page">
          <ChevronLeft className="size-4" />
        </button>
        <button className="rounded-lg p-1.5 ring-1 ring-slate-300 disabled:opacity-40" disabled={page >= pages} onClick={() => onPage(page + 1)} aria-label="Next page">
          <ChevronRight className="size-4" />
        </button>
      </div>
    </div>
  )
}

export function Table({ head, children, empty }) {
  return (
    <div className="-mx-5 overflow-x-auto px-5">
      <table className="min-w-full text-sm">
        <thead>
          <tr className="text-left text-xs uppercase tracking-wide text-slate-500">
            {head.map((h, i) => (
              <th key={i} className={`whitespace-nowrap pb-2 pr-4 font-medium ${h.right ? 'text-right' : ''} ${h.className ?? ''}`}>
                {h.label ?? h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">{children}</tbody>
      </table>
      {empty}
    </div>
  )
}

export const Td = ({ right, className = '', children, ...p }) => (
  <td className={`py-2.5 pr-4 align-middle ${right ? 'text-right tabular-nums' : ''} ${className}`} {...p}>
    {children}
  </td>
)

export const variantLabel = (v) => `${v.size} · ${v.color}`

/** Search variants by name / SKU / barcode; Enter with an exact barcode picks it immediately. */
export function VariantPicker({ onPick, placeholder = 'Scan barcode or search product / SKU', autoFocus }) {
  const [q, setQ] = useState('')
  const [results, setResults] = useState([])
  const [open, setOpen] = useState(false)
  const [error, setError] = useState('')
  const debounced = useDebounced(q.trim(), 250)

  useEffect(() => {
    if (!debounced) return setResults([])
    const ctrl = new AbortController()
    api(`/variants/search?q=${encodeURIComponent(debounced)}&limit=15`, { signal: ctrl.signal })
      .then((r) => {
        setResults(r)
        setOpen(true)
      })
      .catch((e) => e.name !== 'AbortError' && setError(e.message))
    return () => ctrl.abort()
  }, [debounced])

  const pick = (v) => {
    onPick(v)
    setQ('')
    setResults([])
    setOpen(false)
    setError('')
  }

  async function onKeyDown(e) {
    if (e.key !== 'Enter') return
    e.preventDefault()
    const code = q.trim()
    if (!code) return
    try {
      pick(await api(`/variants/barcode/${encodeURIComponent(code)}`))
    } catch {
      if (results.length === 1) pick(results[0])
      else setError(`No exact match for "${code}"`)
    }
  }

  return (
    <div className="relative">
      <Search className="pointer-events-none absolute left-3 top-2.5 size-4 text-slate-400" aria-hidden />
      <input
        aria-label="Find product variant"
        value={q}
        autoFocus={autoFocus}
        onChange={(e) => {
          setQ(e.target.value)
          setError('')
        }}
        onKeyDown={onKeyDown}
        onFocus={() => results.length && setOpen(true)}
        onBlur={() => setTimeout(() => setOpen(false), 150)}
        placeholder={placeholder}
        className="block w-full rounded-lg border-0 bg-white py-2 pl-9 pr-3 text-sm ring-1 ring-slate-300 focus:ring-2 focus:ring-brand-500 focus:outline-none"
      />
      {error && <p className="mt-1 text-xs text-red-600" role="alert">{error}</p>}
      {open && results.length > 0 && (
        <ul role="listbox" className="absolute z-20 mt-1 max-h-72 w-full overflow-y-auto rounded-lg bg-white py-1 shadow-lg ring-1 ring-slate-200">
          {results.map((v) => (
            <li key={v.id}>
              <button
                type="button"
                role="option"
                aria-selected="false"
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => pick(v)}
                className="flex w-full items-center justify-between gap-3 px-3 py-2 text-left text-sm hover:bg-slate-50"
              >
                <span>
                  <span className="font-medium text-slate-900">{v.product_name}</span>{' '}
                  <span className="text-slate-500">{variantLabel(v)}</span>
                  <span className="block text-xs text-slate-400">{v.sku}</span>
                </span>
                <span className="text-right text-xs text-slate-500">
                  {formatINR(v.price)}
                  <span className="block">Stock {formatNumber(v.stock_qty)}</span>
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
