const TOKEN_KEY = 'retail.token'
export const API_BASE = '/api/v1'

export const tokenStore = {
  get: () => sessionStorage.getItem(TOKEN_KEY),
  set: (t) => sessionStorage.setItem(TOKEN_KEY, t),
  clear: () => sessionStorage.removeItem(TOKEN_KEY),
}

const STORE_KEY = 'trendz.store'
let activeStore = null

/** The store every request works in (sent as X-Store-Id). Remembered per browser so a reload keeps it. */
export const storeIdStore = {
  get: () => activeStore,
  saved: () => Number(localStorage.getItem(STORE_KEY)) || null,
  set: (id) => {
    activeStore = id ?? null
    if (id) localStorage.setItem(STORE_KEY, String(id))
  },
  clear: () => {
    activeStore = null
  },
}

function baseHeaders() {
  const headers = {}
  const token = tokenStore.get()
  if (token) headers.Authorization = `Bearer ${token}`
  if (activeStore) headers['X-Store-Id'] = String(activeStore)
  return headers
}

export class ApiError extends Error {
  constructor(status, message, details) {
    super(message)
    this.status = status
    this.details = details
  }
}

function messageFrom(status, body) {
  const d = body?.detail
  if (typeof d === 'string') return d
  if (d?.message) return d.message
  if (Array.isArray(d) && d.length) {
    return d.map((e) => `${e.loc?.slice(-1)[0] ?? 'field'}: ${e.msg}`).join('; ')
  }
  return status >= 500 ? 'Server error. Please try again.' : `Request failed (${status})`
}

export async function api(path, { method = 'GET', body, signal, cache } = {}) {
  const headers = { Accept: 'application/json', ...baseHeaders() }
  const token = tokenStore.get()
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  let res
  try {
    res = await fetch(`${API_BASE}${path}`, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal,
      ...(cache ? { cache } : {}),
    })
  } catch (e) {
    if (e.name === 'AbortError') throw e
    throw new ApiError(0, 'Cannot reach the server. Check your connection.')
  }
  if (res.status === 204) return null
  const NOT_JSON = Symbol('not-json')
  const data = await res.json().catch(() => NOT_JSON)
  if (res.ok && data === NOT_JSON) {
    // e.g. the single-server SPA page returned for an unknown path: never treat it as an empty result
    throw new ApiError(res.status, 'Unexpected response from the server.')
  }
  if (!res.ok) {
    const body = data === NOT_JSON ? null : data
    if (res.status === 401 && token) window.dispatchEvent(new Event('auth:expired'))
    throw new ApiError(res.status, messageFrom(res.status, body), body?.detail)
  }
  return data
}

/** Download an authenticated file (e.g. a CSV report) and save it with the server's filename. */
export async function download(path) {
  const res = await fetch(`${API_BASE}${path}`, { headers: baseHeaders() })
  if (!res.ok) throw new ApiError(res.status, messageFrom(res.status, await res.json().catch(() => null)))
  const name = /filename="([^"]+)"/.exec(res.headers.get('Content-Disposition') || '')?.[1] || 'download.csv'
  const url = URL.createObjectURL(await res.blob())
  const a = Object.assign(document.createElement('a'), { href: url, download: name })
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
  return name
}
