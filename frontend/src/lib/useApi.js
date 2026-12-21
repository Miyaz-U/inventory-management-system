import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from './api.js'

/**
 * Load data from a GET endpoint; returns { data, error, loading, reload }.
 *
 * `reload(options)` fetches again. Options (all optional, default off, so existing callers behave as before):
 *  - clear: drop the current data first, so old figures are never shown while the new request runs;
 *  - fresh: bypass the browser's HTTP cache (`cache: 'no-store'`).
 * Only one reload runs at a time: calling reload while one is in flight returns that same request instead of
 * starting another. A reload in flight is cancelled when the component unmounts or the path changes.
 * The response always replaces the previous data as a whole; on failure the data is dropped and `error` is set.
 */
export function useApi(path) {
  const [state, setState] = useState({ data: null, error: null, loading: true })
  const inFlight = useRef(null)
  const controller = useRef(null)
  const load = useCallback(
    (signal, { clear = false, fresh = false } = {}) => {
      // A null path means "nothing to load yet" (e.g. an optional lookup).
      if (!path) {
        setState({ data: null, error: null, loading: false })
        return Promise.resolve()
      }
      setState((s) => ({ data: clear ? null : s.data, error: null, loading: true }))
      return api(path, { signal, cache: fresh ? 'no-store' : undefined })
        .then((data) => setState({ data, error: null, loading: false }))
        .catch((e) => {
          if (e.name !== 'AbortError') setState({ data: null, error: e.message || 'Request failed.', loading: false })
        })
    },
    [path],
  )
  useEffect(() => {
    const ctrl = new AbortController()
    load(ctrl.signal)
    return () => {
      ctrl.abort()
      controller.current?.abort()
      controller.current = null
      inFlight.current = null
    }
  }, [load])
  const reload = useCallback(
    (options) => {
      if (inFlight.current) return inFlight.current
      const ctrl = new AbortController()
      controller.current = ctrl
      const request = load(ctrl.signal, options).finally(() => {
        if (inFlight.current === request) inFlight.current = null
        if (controller.current === ctrl) controller.current = null
      })
      inFlight.current = request
      return request
    },
    [load],
  )
  return { ...state, reload }
}
