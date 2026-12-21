import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import { api, storeIdStore } from './api.js'
import { useAuth } from './auth.jsx'
import { Select } from '../components/ui.jsx'

const StoreContext = createContext({ stores: [], store: null, ready: true, select: () => {}, reload: () => {} })

/** Pick the remembered store if the user may still use it, else their first active store. */
function pick(stores) {
  const active = stores.filter((s) => s.is_active)
  const saved = storeIdStore.saved()
  return active.find((s) => s.id === saved) ?? active[0] ?? null
}

/**
 * Loads the stores the signed-in user may use and keeps the active one.
 * Every API request carries the active store (X-Store-Id), so pages only render once it is known.
 */
export function StoreProvider({ children }) {
  const { user } = useAuth()
  const [stores, setStores] = useState([])
  const [storeId, setStoreId] = useState(null)
  const [ready, setReady] = useState(false)

  const reload = useCallback(
    () =>
      api('/stores')
        .then((list) => {
          const chosen = pick(list)
          storeIdStore.set(chosen?.id)
          setStores(list)
          setStoreId(chosen?.id ?? null)
        })
        // Without the list the server still uses the user's only store; nothing is sent.
        .catch(() => storeIdStore.clear())
        .finally(() => setReady(true)),
    [],
  )

  useEffect(() => {
    if (!user) return undefined
    reload()
    return () => storeIdStore.clear()
  }, [user?.id, reload]) // eslint-disable-line react-hooks/exhaustive-deps

  const select = useCallback((id) => {
    storeIdStore.set(id)
    setStoreId(id)
  }, [])

  const value = useMemo(() => {
    const store = stores.find((s) => s.id === storeId) ?? null
    return { stores, store, storeId, ready, select, reload }
  }, [stores, storeId, ready, select, reload])
  return <StoreContext.Provider value={value}>{children}</StoreContext.Provider>
}

export const useStore = () => useContext(StoreContext)

/** The active store's locations that are open for use. The In-transit system location is left out: only stock
 * transfers move stock in and out of it. */
export const activeLocations = (store) => (store?.locations ?? []).filter((l) => l.is_active && !l.is_system && l.type !== 'transit')

/**
 * Where purchased goods go in the active store. Hidden when the store has one location.
 * An empty value means the store's receiving location, which the server applies (its name is shown).
 */
export function ReceivingLocationSelect({ value, onChange }) {
  const { store } = useStore()
  const locations = activeLocations(store)
  if (locations.length < 2) return null
  const receiving = locations.find((l) => l.is_receiving_location)
  return (
    <Select
      label="Receive into"
      value={value && value !== receiving?.id ? String(value) : ''}
      onChange={(e) => onChange(e.target.value ? Number(e.target.value) : (receiving?.id ?? null))}
      options={[
        { value: '', label: `${receiving?.name ?? 'Receiving location'} (default)` },
        ...locations.filter((l) => l !== receiving).map((l) => ({ value: String(l.id), label: `${l.name} (${l.code})` })),
      ]}
    />
  )
}
