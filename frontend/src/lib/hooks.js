import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'

export function useDebounced(value, ms = 300) {
  const [v, setV] = useState(value)
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms)
    return () => clearTimeout(t)
  }, [value, ms])
  return v
}

/** List state (q, page and extra filters) kept in the URL query string. */
export function useListParams(defaults = {}) {
  const [params, setParams] = useSearchParams()
  const get = (k) => params.get(k) ?? defaults[k] ?? ''
  const set = (updates) => {
    const next = new URLSearchParams(params)
    for (const [k, v] of Object.entries(updates)) {
      if (v === '' || v === null || v === undefined || v === false) next.delete(k)
      else next.set(k, String(v))
    }
    if (!('page' in updates)) next.delete('page')
    setParams(next, { replace: true })
  }
  return { get, set, page: Number(params.get('page') || 1) }
}

export function qs(obj) {
  const p = new URLSearchParams()
  for (const [k, v] of Object.entries(obj)) if (v !== '' && v !== null && v !== undefined && v !== false) p.set(k, v)
  const s = p.toString()
  return s ? `?${s}` : ''
}
