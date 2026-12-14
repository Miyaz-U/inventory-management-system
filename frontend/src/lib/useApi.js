import { useCallback, useEffect, useState } from 'react'
import { api } from './api.js'

/** Load data from a GET endpoint; returns { data, error, loading, reload }. */
export function useApi(path) {
  const [state, setState] = useState({ data: null, error: null, loading: true })
  const load = useCallback(
    (signal) => {
      setState((s) => ({ ...s, loading: true, error: null }))
      return api(path, { signal })
        .then((data) => setState({ data, error: null, loading: false }))
        .catch((e) => {
          if (e.name !== 'AbortError') setState({ data: null, error: e.message, loading: false })
        })
    },
    [path],
  )
  useEffect(() => {
    const ctrl = new AbortController()
    load(ctrl.signal)
    return () => ctrl.abort()
  }, [load])
  return { ...state, reload: () => load() }
}
