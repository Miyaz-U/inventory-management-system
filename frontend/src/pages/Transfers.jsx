import { ArrowRight, Plus, Trash2 } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom'
import { Alert, Badge, Button, Card, EmptyState, Input, Modal, PageHeader, Select } from '../components/ui.jsx'
import { DetailSkeleton, FormSkeleton, TableSkeleton } from '../components/Skeleton.jsx'
import { Pagination, Table, Td, VariantPicker, variantLabel } from '../components/widgets.jsx'
import { api } from '../lib/api.js'
import { formatDateTime, formatNumber, toNumber } from '../lib/format.js'
import { qs, useListParams } from '../lib/hooks.js'
import { useStore } from '../lib/store.jsx'
import { DIRECTIONS, TRANSFER_STATUS, validateTransfer, validateTransferReceipt } from '../lib/transfers.js'
import { useApi } from '../lib/useApi.js'

const today = () => new Date().toLocaleDateString('en-CA', { timeZone: 'Asia/Kolkata' })
const qty = (v) => formatNumber(Number(Number(v ?? 0).toFixed(3)))
const side = (t, k) => `${t[`${k}_store_code`]} · ${t[`${k}_location_name`]}`

export function TransferStatusBadge({ status }) {
  const [label, color] = TRANSFER_STATUS[status] ?? [status, 'slate']
  return <Badge color={color}>{label}</Badge>
}

const LIST_HEAD = ['Number', 'From → to', 'Status', { label: 'Units', right: true, className: 'hidden sm:table-cell' }, { label: 'In transit', right: true }]

/** Transfers to and from the active store. */
export function TransferList() {
  const lp = useListParams()
  const navigate = useNavigate()
  const { store } = useStore()
  const direction = lp.get('direction')
  const status = lp.get('status')
  const { data, error, loading } = useApi(`/transfers${qs({ direction, status, page: lp.page, page_size: 25 })}`)
  return (
    <>
      <PageHeader
        title="Stock transfers"
        subtitle={`Stock sent between stores${store ? ` — to and from ${store.name}` : ''}. To move stock inside one store, use Move on the Stock page.`}
        actions={
          <Button onClick={() => navigate('/transfers/new')}>
            <Plus className="size-4" aria-hidden /> New transfer
          </Button>
        }
      />
      <Card>
        <p className="mb-3 text-sm text-slate-500">
          A transfer is approved by the sending store. Dispatched stock leaves the sending location and is held <strong>in transit</strong> at the receiving store until it is received there; it is not on hand and cannot be sold until then.
        </p>
        <div className="mb-4 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:w-2/3">
          <Select label="Direction" value={direction} onChange={(e) => lp.set({ direction: e.target.value, status })} options={DIRECTIONS} />
          <Select
            label="Status"
            value={status}
            onChange={(e) => lp.set({ status: e.target.value, direction })}
            options={[{ value: '', label: 'All statuses' }, ...Object.entries(TRANSFER_STATUS).map(([k, [l]]) => ({ value: k, label: l }))]}
          />
        </div>
        {error ? (
          <Alert>{error}</Alert>
        ) : loading ? (
          <TableSkeleton head={LIST_HEAD} />
        ) : (
          <>
            <Table head={LIST_HEAD} empty={data.items.length === 0 && <EmptyState>No stock transfers{status || direction ? ' match these filters' : ' yet'}.</EmptyState>}>
              {data.items.map((t) => (
                <tr key={t.id} className="hover:bg-slate-50">
                  <Td>
                    <Link className="font-medium hover:text-brand-600" to={`/transfers/${t.id}`}>
                      {t.number}
                    </Link>
                    <div className="text-xs text-slate-500">{formatDateTime(t.created_at)}</div>
                  </Td>
                  <Td>
                    <span className="flex flex-wrap items-center gap-1">
                      {side(t, 'from')} <ArrowRight className="size-3.5 text-slate-500" aria-label="to" /> {side(t, 'to')}
                    </span>
                    <span className="text-xs text-slate-500">{t.direction === 'outgoing' ? 'Outgoing' : t.direction === 'incoming' ? 'Incoming' : ''}</span>
                  </Td>
                  <Td>
                    <TransferStatusBadge status={t.status} />
                  </Td>
                  <Td right className="hidden sm:table-cell">
                    {qty(t.total_qty)}
                  </Td>
                  <Td right className="font-medium">
                    {toNumber(t.in_transit_qty) > 0 ? qty(t.in_transit_qty) : '—'}
                  </Td>
                </tr>
              ))}
            </Table>
            <Pagination page={data.page} pageSize={data.page_size} total={data.total} onPage={(page) => lp.set({ page, direction, status })} />
          </>
        )}
      </Card>
    </>
  )
}

/** Store and location pickers over the directory (every active store, even ones the user does not work in). */
function SideSelect({ label, directory, storeId, locationId, onChange }) {
  const store = directory.find((s) => String(s.id) === String(storeId))
  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
      <Select
        label={`${label} store`}
        value={storeId ? String(storeId) : ''}
        onChange={(e) => {
          const s = directory.find((x) => String(x.id) === e.target.value)
          // a store with a single location has only one possible choice; otherwise the user picks
          onChange(e.target.value, s?.locations.length === 1 ? String(s.locations[0].id) : '')
        }}
        options={[{ value: '', label: 'Choose a store…' }, ...directory.map((s) => ({ value: String(s.id), label: `${s.name} (${s.code})` }))]}
      />
      <Select
        label={`${label} location`}
        value={locationId ? String(locationId) : ''}
        disabled={!store}
        onChange={(e) => onChange(storeId, e.target.value)}
        options={[{ value: '', label: store ? 'Choose a location…' : 'Choose the store first' }, ...(store?.locations ?? []).map((l) => ({ value: String(l.id), label: `${l.name} (${l.code})` }))]}
      />
    </div>
  )
}

/** Create a transfer, or edit one that is still a draft. */
export function TransferForm() {
  const { id } = useParams()
  const navigate = useNavigate()
  const { storeId } = useStore()
  const dir = useApi('/transfers/directory')
  const directory = useMemo(() => dir.data ?? [], [dir.data])
  const [f, setF] = useState({ from_store: storeId ? String(storeId) : '', from_location_id: '', to_store: '', to_location_id: '', notes: '' })
  const [lines, setLines] = useState([])
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [loaded, setLoaded] = useState(!id)

  useEffect(() => {
    if (!id) return
    api(`/transfers/${id}`)
      .then((t) => {
        if (t.status !== 'draft') return navigate(`/transfers/${id}`, { replace: true })
        setF({ from_store: String(t.from_store_id), from_location_id: String(t.from_location_id), to_store: String(t.to_store_id), to_location_id: String(t.to_location_id), notes: t.notes })
        setLines(t.items.map((i) => ({ variant_id: i.variant_id, sku: i.sku, name: i.product_name, label: `${i.size} · ${i.color}`, unit: i.unit, quantity: String(Number(i.quantity)) })))
        setLoaded(true)
      })
      .catch((e) => {
        setError(e.message)
        setLoaded(true)
      })
  }, [id, navigate])

  // Preselect the only location of the active store once the directory is known.
  useEffect(() => {
    if (id || !directory.length || f.from_location_id) return
    const s = directory.find((x) => String(x.id) === f.from_store)
    if (s?.locations.length === 1) setF((x) => ({ ...x, from_location_id: String(s.locations[0].id) }))
  }, [directory, id, f.from_store, f.from_location_id])

  const add = (v) =>
    setLines((ls) =>
      ls.some((l) => l.variant_id === v.id)
        ? ls.map((l) => (l.variant_id === v.id ? { ...l, quantity: String(Number(l.quantity || 0) + 1) } : l))
        : [...ls, { variant_id: v.id, sku: v.sku, name: v.product_name, label: variantLabel(v), unit: v.unit, quantity: '1' }],
    )

  async function submit(e) {
    e.preventDefault()
    const v = validateTransfer(f, lines, directory)
    if (v) return setError(v)
    setBusy(true)
    setError('')
    const body = {
      from_location_id: Number(f.from_location_id),
      to_location_id: Number(f.to_location_id),
      notes: f.notes,
      items: lines.map((l) => ({ variant_id: l.variant_id, quantity: String(l.quantity) })),
    }
    try {
      const t = await api(id ? `/transfers/${id}` : '/transfers', { method: id ? 'PUT' : 'POST', body })
      navigate(`/transfers/${t.id}`, { state: { notice: `Transfer ${t.number} saved as a draft. Submit it for approval by the sending store when ready.` } })
    } catch (err) {
      setError(err.message)
      setBusy(false)
    }
  }

  if (!loaded || dir.loading) return <FormSkeleton title="Transfer details" label="Loading transfer…" />
  return (
    <form onSubmit={submit} noValidate>
      <PageHeader
        title={id ? 'Edit stock transfer' : 'New stock transfer'}
        subtitle="Saved as a draft. Stock moves only when the sending store dispatches it, and arrives when the receiving store records the delivery."
        actions={
          <>
            <Button type="button" variant="secondary" onClick={() => navigate(id ? `/transfers/${id}` : '/transfers')}>
              Cancel
            </Button>
            <Button type="submit" loading={busy}>
              Save draft
            </Button>
          </>
        }
      />
      {(error || dir.error) && (
        <div className="mb-4">
          <Alert>{error || dir.error}</Alert>
        </div>
      )}
      <Card title="From and to" className="mb-6">
        <div className="space-y-4">
          <SideSelect label="From" directory={directory} storeId={f.from_store} locationId={f.from_location_id} onChange={(s, l) => setF({ ...f, from_store: s, from_location_id: l })} />
          <SideSelect label="To" directory={directory.filter((s) => String(s.id) !== f.from_store)} storeId={f.to_store} locationId={f.to_location_id} onChange={(s, l) => setF({ ...f, to_store: s, to_location_id: l })} />
          <Input label="Notes" value={f.notes} maxLength={300} onChange={(e) => setF({ ...f, notes: e.target.value })} />
        </div>
      </Card>
      <Card title="Items">
        <p className="mb-3 text-sm text-slate-500">The sending location must hold every quantity when the transfer is dispatched; otherwise nothing is sent.</p>
        <div className="mb-4">
          <VariantPicker onPick={add} />
        </div>
        <Table head={['Item', { label: 'Quantity', right: true }, '']} empty={!lines.length && <EmptyState>Scan or search to add items.</EmptyState>}>
          {lines.map((l) => (
            <tr key={l.variant_id}>
              <Td>
                <span className="font-medium">{l.name}</span> <span className="text-slate-500">{l.label}</span>
                <span className="block font-mono text-xs text-slate-500">{l.sku}</span>
              </Td>
              <Td right>
                <input
                  aria-label={`Quantity ${l.sku}`}
                  type="number"
                  min="0"
                  value={l.quantity}
                  onChange={(e) => setLines(lines.map((x) => (x === l ? { ...x, quantity: e.target.value } : x)))}
                  className="w-20 rounded-lg border-0 px-2 py-1 text-right ring-1 ring-field"
                />
              </Td>
              <Td right>
                <button type="button" aria-label={`Remove ${l.sku}`} onClick={() => setLines(lines.filter((x) => x !== l))} className="p-1 text-slate-500 hover:text-red-600">
                  <Trash2 className="size-4" />
                </button>
              </Td>
            </tr>
          ))}
        </Table>
      </Card>
    </form>
  )
}

const MESSAGES = {
  submit: 'Submitted: the sending store can now approve it.',
  approve: 'Approved: the sending store can dispatch it.',
  dispatch: 'Dispatched: the stock is now in transit to the receiving store.',
}

/** One transfer: the actions this user may take, receiving with a delivery reference, close short, receipts. */
export function TransferDetail() {
  const { id } = useParams()
  const location = useLocation()
  const navigate = useNavigate()
  const { data: t, error, loading, reload } = useApi(`/transfers/${id}`)
  const dir = useApi('/transfers/directory')
  const [notice, setNotice] = useState(location.state?.notice ?? '')
  const [actionError, setActionError] = useState('')
  const [busy, setBusy] = useState(false)
  const [dialog, setDialog] = useState(null)

  if (loading && !t) return <DetailSkeleton head={['Item', { label: 'Requested', right: true }, { label: 'Received', right: true }, { label: 'In transit', right: true }]} label="Loading transfer…" />
  if (error) return <Alert>{error}</Alert>

  const can = new Set(t.actions)
  const act = async (path, body, message) => {
    setBusy(true)
    setActionError('')
    try {
      await api(`/transfers/${id}/${path}`, { method: 'POST', body })
      setDialog(null)
      setNotice(message)
      await reload()
    } catch (e) {
      setActionError(e.message)
      setDialog(null)
    } finally {
      setBusy(false)
    }
  }
  const destination = (dir.data ?? []).find((s) => s.id === t.to_store_id)
  const inTransit = toNumber(t.in_transit_qty)

  return (
    <>
      <PageHeader
        title={`Stock transfer ${t.number}`}
        subtitle={`${side(t, 'from')} → ${side(t, 'to')} · created ${formatDateTime(t.created_at)}`}
        actions={
          <Button variant="secondary" onClick={() => navigate('/transfers')}>
            All transfers
          </Button>
        }
      />
      <div className="space-y-4">
        {notice && (
          <Alert type="success" onClose={() => setNotice('')}>
            {notice}
          </Alert>
        )}
        {actionError && <Alert onClose={() => setActionError('')}>{actionError}</Alert>}
        <Card>
          <div className="flex flex-wrap items-start justify-between gap-4">
            <dl className="grid grid-cols-2 gap-x-6 gap-y-2 text-sm sm:grid-cols-4">
              <div>
                <dt className="text-slate-500">Status</dt>
                <dd>
                  <TransferStatusBadge status={t.status} />
                </dd>
              </div>
              <div>
                <dt className="text-slate-500">From</dt>
                <dd>
                  {t.from_store_name}
                  <span className="block text-xs text-slate-500">{t.from_location_name} ({t.from_location_code})</span>
                </dd>
              </div>
              <div>
                <dt className="text-slate-500">To</dt>
                <dd>
                  {t.to_store_name}
                  <span className="block text-xs text-slate-500">{t.to_location_name} ({t.to_location_code})</span>
                </dd>
              </div>
              <div>
                <dt className="text-slate-500">In transit</dt>
                <dd className="font-semibold" data-testid="transfer-in-transit">
                  {qty(t.in_transit_qty)}
                </dd>
              </div>
              <div>
                <dt className="text-slate-500">Approved</dt>
                <dd>{t.approved_at ? formatDateTime(t.approved_at) : '—'}</dd>
              </div>
              <div>
                <dt className="text-slate-500">Dispatched</dt>
                <dd>{t.dispatched_at ? formatDateTime(t.dispatched_at) : '—'}</dd>
              </div>
            </dl>
            <div className="flex flex-wrap gap-2">
              {can.has('edit') && (
                <Button variant="secondary" onClick={() => navigate(`/transfers/${id}/edit`)}>
                  Edit
                </Button>
              )}
              {can.has('submit') && (
                <Button onClick={() => act('submit', undefined, MESSAGES.submit)} loading={busy}>
                  Submit for approval
                </Button>
              )}
              {can.has('approve') && (
                <Button onClick={() => act('approve', undefined, MESSAGES.approve)} loading={busy}>
                  Approve
                </Button>
              )}
              {can.has('reject') && (
                <Button variant="secondary" onClick={() => setDialog('reject')}>
                  Reject…
                </Button>
              )}
              {can.has('dispatch') && <Button onClick={() => setDialog('dispatch')}>Dispatch…</Button>}
              {can.has('receive') && <Button onClick={() => setDialog('receive')}>Receive goods…</Button>}
              {can.has('close_short') && (
                <Button variant="secondary" onClick={() => setDialog('close')}>
                  Close short…
                </Button>
              )}
              {can.has('cancel') && (
                <Button variant="ghost" onClick={() => setDialog('cancel')}>
                  Cancel transfer…
                </Button>
              )}
            </div>
          </div>
          {!t.actions.length && ['submitted', 'approved', 'dispatched', 'partially_received'].includes(t.status) && (
            <p className="mt-3 text-sm text-slate-500">
              {t.status === 'submitted' || t.status === 'approved' ? 'Waiting for the sending store.' : 'Waiting for the receiving store to record the delivery.'}
            </p>
          )}
          {t.status_reason && <p className="mt-3 text-sm text-slate-600">Reason: {t.status_reason}</p>}
          {t.notes && <p className="mt-1 text-sm text-slate-500">Notes: {t.notes}</p>}
        </Card>
        <Card title="Items">
          <Table head={['Item', { label: 'Requested', right: true }, { label: 'Dispatched', right: true, className: 'hidden sm:table-cell' }, { label: 'Received', right: true }, { label: 'Written off', right: true, className: 'hidden sm:table-cell' }, { label: 'In transit', right: true }]}>
            {t.items.map((i) => (
              <tr key={i.id}>
                <Td>
                  <span className="font-medium">{i.product_name}</span> <span className="text-slate-500">{i.size} · {i.color}</span>
                  <span className="block font-mono text-xs text-slate-500">{i.sku}</span>
                  {toNumber(i.lost_qty) > 0 && <span className="block text-xs text-slate-500 sm:hidden">written off {qty(i.lost_qty)}</span>}
                </Td>
                <Td right>{qty(i.quantity)}</Td>
                <Td right className="hidden sm:table-cell">{qty(i.dispatched_qty)}</Td>
                <Td right>{qty(i.received_qty)}</Td>
                <Td right className="hidden sm:table-cell">{qty(i.lost_qty)}</Td>
                <Td right className="font-medium">
                  {qty(i.in_transit_qty)}
                </Td>
              </tr>
            ))}
          </Table>
        </Card>
        <Card title="Deliveries received">
          {t.receipts.length === 0 ? (
            <EmptyState>Nothing received yet.</EmptyState>
          ) : (
            <Table head={['Delivery reference', 'Received', 'Into', { label: 'Units', right: true }]}>
              {t.receipts.map((r) => (
                <tr key={r.id}>
                  <Td className="font-mono text-xs">{r.delivery_reference}</Td>
                  <Td>{r.received_date}</Td>
                  <Td>{r.location_code ?? '—'}</Td>
                  <Td right>{qty(r.lines.reduce((s, l) => s + toNumber(l.quantity), 0))}</Td>
                </tr>
              ))}
            </Table>
          )}
        </Card>
      </div>
      <Modal open={dialog === 'dispatch'} title="Dispatch transfer" onClose={() => setDialog(null)}>
        <div className="space-y-4">
          <p className="text-sm text-slate-600">
            {qty(t.total_qty)} units leave {t.from_location_name} ({t.from_store_code}) now and are held in transit at {t.to_store_name} until received. If any item is short at the sending location, nothing is sent.
          </p>
          <div className="flex justify-end">
            <Button onClick={() => act('dispatch', undefined, MESSAGES.dispatch)} loading={busy}>
              Dispatch now
            </Button>
          </div>
        </div>
      </Modal>
      <ReasonDialog open={dialog === 'reject'} title="Reject transfer" label="Reason" required busy={busy} onClose={() => setDialog(null)} onSubmit={(reason) => act('reject', { reason }, 'Transfer rejected.')} />
      <ReasonDialog open={dialog === 'cancel'} title="Cancel transfer" label="Reason (optional)" busy={busy} onClose={() => setDialog(null)} onSubmit={(reason) => act('cancel', { reason }, 'Transfer cancelled. No stock was moved.')} />
      <ReasonDialog
        open={dialog === 'close'}
        title="Close short"
        label="Reason"
        required
        busy={busy}
        note={`The ${qty(inTransit)} units still in transit are written off as lost in transit and leave the stock total. Received goods are kept.`}
        onClose={() => setDialog(null)}
        onSubmit={(reason) => act('close-short', { reason }, 'Transfer closed short: what was still in transit is written off.')}
      />
      {dialog === 'receive' && (
        <ReceiveDialog
          transfer={t}
          locations={destination?.locations ?? []}
          onClose={() => setDialog(null)}
          onDone={(r) => {
            setDialog(null)
            setNotice(r.replayed ? `Delivery ${r.receipt.delivery_reference} was already recorded: nothing changed.` : `Delivery ${r.receipt.delivery_reference} received into ${r.receipt.location_code}.`)
            reload()
          }}
        />
      )}
    </>
  )
}

function ReasonDialog({ open, title, label, required, note, busy, onClose, onSubmit }) {
  const [reason, setReason] = useState('')
  const [err, setErr] = useState('')
  return (
    <Modal open={open} title={title} onClose={onClose}>
      <form
        className="space-y-4"
        noValidate
        onSubmit={(e) => {
          e.preventDefault()
          if (required && !reason.trim()) return setErr('A reason is required.')
          onSubmit(reason.trim())
        }}
      >
        {note && <p className="text-sm text-slate-600">{note}</p>}
        <Input label={label} value={reason} onChange={(e) => setReason(e.target.value)} maxLength={300} error={err} />
        <div className="flex justify-end">
          <Button type="submit" loading={busy}>
            Confirm
          </Button>
        </div>
      </form>
    </Modal>
  )
}

function ReceiveDialog({ transfer, locations, onClose, onDone }) {
  const [f, setF] = useState({ delivery_reference: '', received_date: today(), location_id: String(transfer.to_location_id), notes: '' })
  const [lines, setLines] = useState(
    transfer.items.filter((i) => toNumber(i.in_transit_qty) > 0).map((i) => ({ variant_id: i.variant_id, sku: i.sku, unit: i.unit, in_transit: i.in_transit_qty, quantity: String(Number(i.in_transit_qty)) })),
  )
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  const submit = async (e) => {
    e.preventDefault()
    const v = validateTransferReceipt(f, lines)
    if (v) return setErr(v)
    setBusy(true)
    setErr('')
    try {
      const r = await api(`/transfers/${transfer.id}/receive`, {
        method: 'POST',
        body: {
          delivery_reference: f.delivery_reference.trim(),
          received_date: f.received_date,
          notes: f.notes,
          location_id: Number(f.location_id),
          lines: lines.filter((l) => Number(l.quantity) > 0).map((l) => ({ variant_id: l.variant_id, quantity: String(l.quantity) })),
        },
      })
      onDone(r)
    } catch (x) {
      setErr(x.message)
      setBusy(false)
    }
  }
  const options = locations.length ? locations : [{ id: transfer.to_location_id, name: transfer.to_location_name, code: transfer.to_location_code }]
  return (
    <Modal open title={`Receive goods — ${transfer.number}`} onClose={onClose}>
      <form className="space-y-4" onSubmit={submit} noValidate>
        <p className="text-sm text-slate-600">Enter what actually arrived. Each delivery needs its own unique reference; re-sending the same delivery never adds stock twice. Anything not received stays in transit.</p>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Input label="Delivery reference" value={f.delivery_reference} onChange={(e) => setF({ ...f, delivery_reference: e.target.value })} maxLength={50} />
          <Input label="Received date" type="date" value={f.received_date} onChange={(e) => setF({ ...f, received_date: e.target.value })} />
          <Select label="Receive into" value={f.location_id} onChange={(e) => setF({ ...f, location_id: e.target.value })} options={options.map((l) => ({ value: String(l.id), label: `${l.name} (${l.code})` }))} />
          <Input label="Notes" value={f.notes} onChange={(e) => setF({ ...f, notes: e.target.value })} maxLength={300} />
        </div>
        <Table head={['Item', { label: 'In transit', right: true }, { label: 'Received now', right: true }]}>
          {lines.map((l) => (
            <tr key={l.variant_id}>
              <Td className="font-mono text-xs">{l.sku}</Td>
              <Td right>{qty(l.in_transit)}</Td>
              <Td right>
                <input
                  aria-label={`Received ${l.sku}`}
                  type="number"
                  min="0"
                  value={l.quantity}
                  onChange={(e) => setLines(lines.map((x) => (x === l ? { ...x, quantity: e.target.value } : x)))}
                  className="w-24 rounded-lg border-0 px-2 py-1 text-right ring-1 ring-field"
                />
              </Td>
            </tr>
          ))}
        </Table>
        {err && <Alert>{err}</Alert>}
        <div className="flex justify-end">
          <Button type="submit" loading={busy}>
            Record delivery
          </Button>
        </div>
      </form>
    </Modal>
  )
}
