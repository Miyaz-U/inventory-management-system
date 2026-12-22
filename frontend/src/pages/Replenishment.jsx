import { CalendarDays, ChevronDown, ChevronRight, PackagePlus, RefreshCw, Settings2, TrendingDown, Warehouse } from 'lucide-react'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { Alert, Badge, Button, Card, EmptyState, Input, Modal, PageHeader, Select, StatCard } from '../components/ui.jsx'
import { Bone, FormSkeleton, SkeletonCard, SkeletonRegion, SkeletonStatCard, SkeletonTable, TableSkeleton } from '../components/Skeleton.jsx'
import { Table, Td } from '../components/widgets.jsx'
import { api } from '../lib/api.js'
import { formatDate, formatDateTime, formatINR, formatNumber } from '../lib/format.js'
import {
  DATA_LABEL,
  FESTIVAL_SOURCE,
  PRICE_SOURCE,
  isQuotation,
  moqLabel,
  PRIORITY,
  REC_STATUS,
  SETTING_GROUPS,
  SOURCE,
  num,
  validateFestival,
  validateSettings,
} from '../lib/replenishment.js'
import { useApi } from '../lib/useApi.js'

const TABS = [
  ['plan', 'Replenishment plan'],
  ['falling', 'Falling demand'],
  ['excess', 'Excess & dead stock'],
  ['calendar', 'Festival calendar'],
  ['settings', 'Planning settings'],
  ['check', 'Forecast check'],
]

const day = (iso) => (iso ? formatDate(iso, { day: '2-digit', month: 'short', year: 'numeric' }) : '—')
const qty = (v) => (v === null || v === undefined ? '—' : formatNumber(Number(Number(v).toFixed(2))))
const dec = (v, d = 3) => (v === null || v === undefined ? '—' : Number(v).toFixed(d))

/** A small badge saying what kind of information a figure is (calculated, actual, configured, simulated, default). */
export function SourceBadge({ kind }) {
  const s = SOURCE[kind]
  if (!s) return null
  return (
    <span title={s[2]}>
      <Badge color={s[1]}>{s[0]}</Badge>
    </span>
  )
}

function DataBanner({ data }) {
  const d = DATA_LABEL[data]
  if (!d) return null
  return (
    <div className={`flex flex-wrap items-center gap-2 rounded-lg px-3 py-2 text-sm ${data === 'actual' ? 'bg-emerald-50 text-emerald-800' : data === 'simulated' ? 'bg-red-50 text-red-800' : 'bg-amber-50 text-amber-900'}`} data-testid="data-label">
      <Badge color={d[1]}>{d[0]}</Badge>
      {d[2] && <span>{d[2]}</span>}
    </div>
  )
}

function Legend() {
  return (
    <div className="flex flex-wrap items-center gap-2 text-xs text-slate-500" aria-label="Source legend">
      <span>Labels:</span>
      {Object.keys(SOURCE).map((k) => (
        <span key={k} className="inline-flex items-center gap-1">
          <SourceBadge kind={k} /> <span className="hidden sm:inline">{SOURCE[k][2]}</span>
        </span>
      ))}
    </div>
  )
}

// ---------------------------------------------------------------- page

export default function Replenishment() {
  const [params, setParams] = useSearchParams()
  const tab = TABS.some(([k]) => k === params.get('tab')) ? params.get('tab') : 'plan'
  const plan = usePlan()

  return (
    <div className="space-y-6">
      <PageHeader
        title="Replenishment"
        subtitle="Deterministic order suggestions from sales, stock, incoming purchase orders, festivals and supplier prices. Nothing is ordered until you approve it."
      />
      <div role="tablist" aria-label="Replenishment sections" className="-mx-1 flex gap-1 overflow-x-auto border-b border-slate-200 px-1">
        {TABS.map(([k, label]) => (
          <button
            key={k}
            role="tab"
            aria-selected={tab === k}
            onClick={() => setParams(k === 'plan' ? {} : { tab: k })}
            className={`whitespace-nowrap border-b-2 px-3 py-2 text-sm font-medium ${tab === k ? 'border-brand-600 text-brand-700' : 'border-transparent text-slate-500 hover:text-slate-800'}`}
          >
            {label}
          </button>
        ))}
      </div>
      {tab === 'plan' && <PlanTab {...plan} />}
      {tab === 'falling' && <IndicatorTab {...plan} kind="falling" />}
      {tab === 'excess' && <IndicatorTab {...plan} kind="excess" />}
      {tab === 'calendar' && <CalendarTab />}
      {tab === 'settings' && <SettingsTab />}
      {tab === 'check' && <ForecastCheck />}
    </div>
  )
}

/** Latest saved plan (with recommendations) plus on-demand generation. */
function usePlan() {
  const [state, setState] = useState({ plan: null, loading: true, error: '' })
  const load = useCallback(async () => {
    setState((s) => ({ ...s, loading: true, error: '' }))
    try {
      const list = await api('/replenishment/plans?page=1&page_size=1')
      const id = list.items?.[0]?.id
      const plan = id ? await api(`/replenishment/plans/${id}`) : null
      setState({ plan, loading: false, error: '' })
    } catch (e) {
      setState({ plan: null, loading: false, error: e.message })
    }
  }, [])
  useEffect(() => {
    load()
  }, [load])
  const [generating, setGenerating] = useState(false)
  const [notice, setNotice] = useState('')
  const generate = async () => {
    setGenerating(true)
    setNotice('')
    try {
      const r = await api('/replenishment/plans', { method: 'POST' })
      setState({ plan: r.plan, loading: false, error: '' })
      setNotice(r.created ? 'New plan generated.' : 'Nothing has changed since the last plan today: showing the existing plan.')
    } catch (e) {
      setState((s) => ({ ...s, error: e.message }))
    } finally {
      setGenerating(false)
    }
  }
  return { ...state, reload: load, generate, generating, notice, setNotice }
}

function PlanToolbar({ plan, generate, generating }) {
  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-slate-500">
          {plan ? (
            <>
              Plan #{plan.id} · calculated as of <strong className="text-slate-700">{formatDateTime(plan.as_of)}</strong>
            </>
          ) : (
            'No plan generated yet.'
          )}
        </p>
        <Button onClick={generate} loading={generating}>
          <RefreshCw className="size-4" aria-hidden /> Generate plan
        </Button>
      </div>
      {plan?.out_of_date && <OutOfDate changes={plan.changes_since ?? []} />}
    </>
  )
}

/** A saved plan is a snapshot: the server reports when the current data would give a different plan. */
function OutOfDate({ changes }) {
  return (
    <div className="rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-900" role="status" data-testid="plan-out-of-date">
      <p className="font-medium">This saved plan is out of date: generate a new plan to recalculate it.</p>
      {changes.length > 0 && (
        <ul className="mt-1 list-disc pl-5">
          {changes.map((c) => (
            <li key={c.kind}>{c.message}</li>
          ))}
        </ul>
      )}
      <p className="mt-1 text-xs">
        Its figures, including incoming stock from approved purchase orders, are as of the time shown above.
      </p>
    </div>
  )
}

// ---------------------------------------------------------------- plan tab

function PlanTab({ plan, loading, error, generate, generating, notice, setNotice, reload }) {
  const [priority, setPriority] = useState('')
  const [open, setOpen] = useState(null)
  const wide = useWide()
  const [drafts, setDrafts] = useState(null)
  const [actionError, setActionError] = useState('')
  const [making, setMaking] = useState(false)
  const recs = useMemo(() => {
    const order = { critical: 0, high: 1, medium: 2, low: 3, none: 4 }
    return [...(plan?.recommendations ?? [])]
      .filter((r) => !priority || r.priority === priority)
      .sort((a, b) => order[a.priority] - order[b.priority] || a.data.sku.localeCompare(b.data.sku))
  }, [plan, priority])

  if (loading) return <PlanSkeleton />
  const s = plan?.summary
  const approved = plan?.recommendations?.filter((r) => r.status === 'approved').length ?? 0

  const makeDrafts = async () => {
    setMaking(true)
    setActionError('')
    try {
      const r = await api(`/replenishment/plans/${plan.id}/draft-orders`, { method: 'POST' })
      setDrafts(r.purchase_order_ids)
      await reload()
    } catch (e) {
      setActionError(e.details?.code === 'superseded_plan' ? `${e.message} Generate or reload the plan.` : e.message)
    } finally {
      setMaking(false)
    }
  }

  return (
    <div className="space-y-4">
      <PlanToolbar plan={plan} generate={generate} generating={generating} />
      {error && <Alert>{error}</Alert>}
      {notice && (
        <Alert type="success" onClose={() => setNotice('')}>
          {notice}
        </Alert>
      )}
      {!plan ? (
        <Card>
          <EmptyState>Generate a plan to see what to reorder, when, from which supplier and why.</EmptyState>
        </Card>
      ) : (
        <>
          <DataBanner data={s.data} />
          <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
            <StatCard label="Variants analysed" value={formatNumber(s.variants_analysed)} icon={Warehouse} />
            <StatCard label="To reorder" value={formatNumber(s.recommendations)} icon={PackagePlus} tone="green" />
            <StatCard label="Critical / high" value={`${s.by_priority.critical} / ${s.by_priority.high}`} sub="Order-by date passed or close" icon={CalendarDays} tone="amber" />
            <StatCard label="No forecast" value={formatNumber(s.no_forecast.length)} sub="Not enough history" icon={TrendingDown} tone="blue" />
          </div>
          <Legend />
          <Card
            title="Recommendations"
            action={
              <div className="flex items-end gap-2">
                <div className="w-40">
                  <Select
                    label="Priority"
                    value={priority}
                    onChange={(e) => setPriority(e.target.value)}
                    options={[{ value: '', label: 'All' }, ...['critical', 'high', 'medium', 'low'].map((p) => ({ value: p, label: PRIORITY[p][0] }))]}
                  />
                </div>
              </div>
            }
          >
            {actionError && (
              <div className="mb-3">
                <Alert onClose={() => setActionError('')}>{actionError}</Alert>
              </div>
            )}
            {drafts && (
              <div className="mb-3">
                <Alert type="success" onClose={() => setDrafts(null)}>
                  {drafts.length ? (
                    <>
                      Draft purchase orders created:{' '}
                      {drafts.map((id, i) => (
                        <span key={id}>
                          {i > 0 && ', '}
                          <Link className="font-medium underline" to={`/purchases/orders/${id}`}>
                            PO #{id}
                          </Link>
                        </span>
                      ))}
                      . Review, submit and approve them in Purchases → Purchase orders.
                    </>
                  ) : (
                    'No new draft orders: approved items already have draft orders.'
                  )}
                </Alert>
              </div>
            )}
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2 text-sm text-slate-600">
              <span>
                {approved} approved · approve items, then create draft purchase orders (one per supplier). Stock changes only when goods are received.
              </span>
              <Button variant="secondary" onClick={makeDrafts} loading={making} disabled={!approved}>
                Create draft purchase orders
              </Button>
            </div>
            {wide ? (
              <Table
                head={['', 'Item', 'Priority', { label: 'Quantity', right: true }, 'Supplier', 'Order by', 'Stock-out', 'Support', 'Status']}
                empty={!recs.length && <EmptyState>No recommendations{priority ? ' at this priority' : ''}.</EmptyState>}
              >
                {recs.map((r) => (
                  <RecRows key={r.id} rec={r} open={open === r.id} onToggle={() => setOpen(open === r.id ? null : r.id)} onChanged={reload} onError={setActionError} />
                ))}
              </Table>
            ) : (
            /* phones: one card per recommendation; the evidence opens at full width */
            <ul className="space-y-3" aria-label="Recommendations">
              {!recs.length && <EmptyState>No recommendations{priority ? ' at this priority' : ''}.</EmptyState>}
              {recs.map((r) => (
                <RecCard key={r.id} rec={r} open={open === r.id} onToggle={() => setOpen(open === r.id ? null : r.id)} onChanged={reload} onError={setActionError} />
              ))}
            </ul>
            )}
          </Card>
          {s.no_forecast.length > 0 && (
            <Card title="Not enough history to forecast">
              <p className="mb-2 text-sm text-slate-500">These variants get no quantity: nothing is guessed.</p>
              <ul className="space-y-1 text-sm">
                {s.no_forecast.map((n) => (
                  <li key={n.variant_id}>
                    <span className="font-mono text-xs">{n.sku}</span> — {n.reason}
                  </li>
                ))}
              </ul>
            </Card>
          )}
        </>
      )}
    </div>
  )
}

function RecRows({ rec, open, onToggle, onChanged, onError }) {
  const d = rec.data
  const sup = d.suppliers?.suppliers?.find((x) => x.supplier_id === (rec.supplier_id ?? d.suppliers?.recommended))
  const [p, pc] = PRIORITY[rec.priority] ?? PRIORITY.none
  const [st, sc] = REC_STATUS[rec.status] ?? [rec.status, 'slate']
  return (
    <>
      <tr className="hover:bg-slate-50">
        <Td>
          <button onClick={onToggle} aria-expanded={open} aria-label={`${open ? 'Hide' : 'Show'} details for ${d.sku}`} className="rounded p-1 text-slate-500 hover:bg-slate-100">
            {open ? <ChevronDown className="size-4" /> : <ChevronRight className="size-4" />}
          </button>
        </Td>
        <Td>
          <div className="font-medium text-slate-900">{d.label}</div>
          <div className="font-mono text-xs text-slate-500">{d.sku}</div>
        </Td>
        <Td>
          <Badge color={pc}>{p}</Badge>
          {d.overdue && <span className="ml-1 text-xs text-red-600">overdue</span>}
        </Td>
        <Td right>
          {qty(rec.recommended_qty)}
          <TransferHint rec={rec} />
        </Td>
        <Td>
          {sup ? (
            sup.supplier_name
          ) : d.suppliers?.price_confirmation_required ? (
            <Badge color="amber">Price confirmation required</Badge>
          ) : (
            <span className="text-amber-700">No eligible supplier</span>
          )}
          {rec.status === 'approved' && !d.approved?.price_confirmed && <div className="text-xs text-amber-700">Price not confirmed</div>}
        </Td>
        <Td className="whitespace-nowrap">{day(d.order_by)}</Td>
        <Td className="whitespace-nowrap">{day(d.stock_out?.stock_out_date)}</Td>
        <Td className="capitalize">{d.support?.level ?? '—'}</Td>
        <Td>
          <Badge color={sc}>{st}</Badge>
          {rec.moq_decision && <div className="text-xs text-slate-500">MOQ {rec.moq_decision}</div>}
        </Td>
      </tr>
      {open && (
        <tr>
          <td colSpan={9} className="bg-slate-50/60 px-2 py-4 sm:px-4">
            <Evidence data={d} />
            <TransferOptions rec={rec} onChanged={onChanged} onError={onError} />
            <RecActions rec={rec} onChanged={onChanged} onError={onError} />
          </td>
        </tr>
      )}
    </>
  )
}

// Phones get cards instead of the wide table. Only one layout is rendered so
// each action button exists once; without matchMedia (tests) the table is used.
const WIDE = '(min-width: 768px)'
function useWide() {
  const mq = useMemo(() => (typeof window !== 'undefined' && window.matchMedia ? window.matchMedia(WIDE) : null), [])
  const [wide, setWide] = useState(mq ? mq.matches : true)
  useEffect(() => {
    if (!mq) return undefined
    const on = (e) => setWide(e.matches)
    mq.addEventListener('change', on)
    return () => mq.removeEventListener('change', on)
  }, [mq])
  return wide
}

function RecCard({ rec, open, onToggle, onChanged, onError }) {
  const d = rec.data
  const sup = d.suppliers?.suppliers?.find((x) => x.supplier_id === (rec.supplier_id ?? d.suppliers?.recommended))
  const [p, pc] = PRIORITY[rec.priority] ?? PRIORITY.none
  const [st, sc] = REC_STATUS[rec.status] ?? [rec.status, 'slate']
  return (
    <li className="rounded-lg ring-1 ring-slate-200">
      <button onClick={onToggle} aria-expanded={open} aria-label={`${open ? 'Hide' : 'Show'} details for ${d.sku}`} className="flex w-full items-start gap-2 p-3 text-left">
        {open ? <ChevronDown className="mt-0.5 size-4 shrink-0 text-slate-500" /> : <ChevronRight className="mt-0.5 size-4 shrink-0 text-slate-500" />}
        <span className="min-w-0 flex-1">
          <span className="flex flex-wrap items-center justify-between gap-2">
            <span className="font-medium text-slate-900">{d.label}</span>
            <span className="text-lg font-semibold tabular-nums">{qty(rec.recommended_qty)}</span>
          </span>
          <span className="block font-mono text-xs text-slate-500">{d.sku}</span>
          <span className="mt-1 flex flex-wrap gap-1">
            <Badge color={pc}>{p}</Badge>
            <Badge color={sc}>{st}</Badge>
            {d.overdue && <Badge color="red">overdue</Badge>}
          </span>
          <TransferHint rec={rec} block />
          <span className="mt-1 block text-xs text-slate-600">
            Order by {day(d.order_by)} · stock-out {day(d.stock_out?.stock_out_date)} · {sup ? sup.supplier_name : 'no eligible supplier'} · support {d.support?.level ?? '—'}
          </span>
        </span>
      </button>
      {open && (
        <div className="border-t border-slate-100 bg-slate-50/60 p-3">
          <Evidence data={d} />
          <TransferOptions rec={rec} onChanged={onChanged} onError={onError} />
          <RecActions rec={rec} onChanged={onChanged} onError={onError} />
        </div>
      )}
    </li>
  )
}

// ---------------------------------------------------------------- evidence

function Row({ label, value, kind, note }) {
  return (
    <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1 py-1">
      <dt className="text-slate-600">{label}</dt>
      <dd className="flex items-center gap-2 text-right tabular-nums text-slate-900">
        {value}
        {kind && <SourceBadge kind={kind} />}
      </dd>
      {note && <p className="w-full text-xs text-slate-500">{note}</p>}
    </div>
  )
}

function Box({ title, children }) {
  return (
    <section className="rounded-lg bg-white p-4 ring-1 ring-slate-200">
      <h3 className="mb-2 text-sm font-semibold text-slate-800">{title}</h3>
      <dl className="divide-y divide-slate-100 text-sm">{children}</dl>
    </section>
  )
}

/** Seasonal evidence: status, valid months, history length, windows used, limits reached, missing months. */
export function seasonalNote(se) {
  if (!se) return null
  const parts = [se.status, se.valid_months?.length ? `valid months ${se.valid_months.join(', ')}` : null, `history ${se.years_of_history ?? '—'}`, `${se.windows_used ?? 0} historical window(s)`]
  if (se.limited?.length) parts.push(`reached the configured limit in ${se.limited.length} month(s)`)
  if (se.missing_months?.length) parts.push(`missing or incomplete: ${se.missing_months.map((m) => String(m).split(':')[0]).join(', ')}`)
  return parts.filter(Boolean).join(' · ')
}

export function Evidence({ data }) {
  const f = data.figures ?? {}
  const dk = data.labels?.data === 'simulated' ? 'simulated' : 'actual'
  if (!data.has_forecast) {
    return <Alert>{(data.notes ?? []).join(' ') || 'No forecast: not enough history.'}</Alert>
  }
  return (
    <div className="space-y-4" data-testid="evidence">
      <div className="grid gap-4 lg:grid-cols-2">
        <Box title="Why this quantity">
          <Row label={`Demand ${day(f.window_start)} – ${day(f.window_end)} (${qty(f.window_days)} days)`} value={qty(f.window_demand)} kind="calculated" note={f.window_reasons?.length ? f.window_reasons.join('; ') : null} />
          <Row label="+ Safety stock" value={qty(f.safety_stock)} kind="calculated" />
          <Row label="− On hand" value={qty(f.on_hand)} kind={dk} />
          {Number(f.reserved_out) > 0 && (
            <Row label="+ Reserved for approved transfers to other stores" value={qty(f.reserved_out)} kind={dk} note="Approved, not yet dispatched: this stock is about to leave the store." />
          )}
          <Row
            label="− Incoming (approved purchase orders only)"
            value={qty(Number(f.incoming) - Number(f.in_transit ?? 0) - Number(f.transfer_in ?? 0))}
            kind={dk}
            note={f.incoming_orders?.length ? f.incoming_orders.map((o) => `PO #${o.order_id}: ${qty(o.quantity)} due ${day(o.expected_date)}`).join(' · ') : 'No approved orders still due.'}
          />
          {Number(f.in_transit) > 0 && <Row label="− In transit to this store" value={qty(f.in_transit)} kind={dk} note="Dispatched by another store, not yet received." />}
          {Number(f.transfer_in) > 0 && (
            <Row label="− Approved transfers to this store" value={qty(f.transfer_in)} kind={dk} note="Approved by the sending store, not yet dispatched." />
          )}
          <Row label="= Required" value={qty(f.required_qty)} kind="calculated" />
          <Row label="Recommended (rounded up; pack / MOQ per supplier below)" value={<strong>{qty(f.recommended_qty)}</strong>} kind="calculated" />
          <Row label="Sold today / still expected today" value={`${qty(f.today_sold)} / ${qty(f.today_demand_remaining)}`} note="Today's sales are already out of stock on hand, so only the remaining part of today's demand is added." />
        </Box>
        <Box title="Demand rate">
          {['recent', 'long'].map((k) => {
            const w = data.rate?.[k]
            return w ? (
              <Row key={k} label={`${k === 'recent' ? 'Recent' : 'Long'} window ${day(w.start)} – ${day(w.end)}`} value={`${dec(w.rate_adjusted)} / day`} kind={dk} note={`${qty(w.units)} units over ${qty(w.days_in_stock)} in-stock days${w.note ? ` · ${w.note}` : ''}`} />
            ) : null
          })}
          <Row label="Blended base rate (r)" value={`${dec(data.rate?.r)} / day`} kind="calculated" note={data.rate?.note} />
          <Row label="Trend factor (t)" value={dec(data.trend?.t)} kind="calculated" note={[data.trend?.limited && 'reached the configured limit', data.trend?.note].filter(Boolean).join(' · ') || null} />
          <Row
            label="Seasonal factor (this month)"
            value={dec(f.si_current_month)}
            kind="calculated"
            note={seasonalNote(data.seasonal)}
          />
        </Box>
        <Box title="Timing">
          <Row label="Projected stock-out" value={day(data.stock_out?.stock_out_date)} kind="calculated" />
          <Row label="Must arrive by" value={day(data.required_arrival)} kind="calculated" />
          <Row label={`Order by (lead time ${data.lead_time_days ?? '—'} days)`} value={day(data.order_by)} kind={data.lead_time_source === 'default' ? 'default' : 'calculated'} />
          {data.stock_out?.late_deliveries?.length > 0 && <Row label="Incoming orders arriving after the stock-out" value={data.stock_out.late_deliveries.length} />}
          {num(data.lost_sales_value) > 0 && <Row label="Sales at risk if not ordered" value={formatINR(data.lost_sales_value)} kind="calculated" />}
        </Box>
        <Box title="Uncertainty">
          <Row label="Evidence strength" value={<span className="capitalize">{data.support?.level}</span>} kind="calculated" />
          <ul className="list-disc space-y-0.5 py-1 pl-5 text-xs text-slate-600">
            {(data.support?.reasons ?? []).map((r) => (
              <li key={r}>{r}</li>
            ))}
            {(data.notes ?? []).map((r) => (
              <li key={r}>{r}</li>
            ))}
          </ul>
        </Box>
      </div>
      <Festivals list={data.festivals} />
      <SupplierComparison s={data.suppliers} />
      {data.spike_evidence?.length > 0 && (
        <details className="rounded-lg bg-white p-4 text-sm ring-1 ring-slate-200">
          <summary className="cursor-pointer font-semibold text-slate-800">Unusual sales days ({data.spike_evidence.length})</summary>
          <p className="my-2 text-xs text-slate-500">Classified using only what was known on each day; frozen afterwards. Capped days count at the cap level.</p>
          <Table head={['Day', 'Class', { label: 'Sold', right: true }, { label: 'Cap', right: true }, { label: 'Counted', right: true }, 'Note']}>
            {data.spike_evidence.map((e) => (
              <tr key={e.day}>
                <Td>{day(e.day)}</Td>
                <Td>{e.class}</Td>
                <Td right>{qty(e.gross)}</Td>
                <Td right>{qty(e.cap_level)}</Td>
                <Td right>{qty(e.adjusted)}</Td>
                <Td className="text-xs text-slate-500">{e.excluded ? 'festival day, excluded' : e.frozen ? 'frozen' : ''}</Td>
              </tr>
            ))}
          </Table>
        </details>
      )}
    </div>
  )
}

function Festivals({ list }) {
  if (!list?.length) return <p className="text-xs text-slate-500">No festival or promotion in the planning window.</p>
  return (
    <Box title="Festivals and promotions in the window">
      {list.map((x) => (
        <Row key={`${x.lineage_id}-${x.festival}`} label={x.festival} value={`× ${dec(x.u, 2)}`} kind={x.simulated ? 'simulated' : FESTIVAL_SOURCE(x.source)} note={`${x.source}${x.evidence ? ` · ${typeof x.evidence === 'string' ? x.evidence : JSON.stringify(x.evidence)}` : ''}`} />
      ))}
    </Box>
  )
}

export function SupplierComparison({ s }) {
  if (!s) return null
  const rows = s.suppliers ?? []
  return (
    <section className="rounded-lg bg-white p-4 ring-1 ring-slate-200" data-testid="supplier-comparison">
      <h3 className="mb-1 text-sm font-semibold text-slate-800">Supplier comparison</h3>
      <p className="mb-3 text-xs text-slate-500">
        Only a current price-list quotation can be recommended; historical purchase prices are reference only. Needed by {day(s.required_date)}. {s.total_cost_note}
        {s.historical_label ? ` · ${s.historical_label}` : ''}
      </p>
      {s.common_required_qty !== null && s.common_required_qty !== undefined && (
        <p className="mb-3 text-xs text-slate-600" data-testid="common-quantity">
          Every supplier is compared on the same required quantity, {qty(s.common_required_qty)} (the largest need over the suppliers&apos; lead times, from the {s.common_qty_lead_time_days}-day lead time), rounded to each supplier&apos;s pack size.
          {s.ranking_basis ? ` Ranked by ${s.ranking_basis}.` : ''}
        </p>
      )}
      {s.no_supplier_reason && <Alert>{s.no_supplier_reason}</Alert>}
      {s.price_confirmation_required && (
        <p className="mb-2 text-xs font-medium text-amber-700">Price confirmation required: choose a supplier and confirm the unit price when approving.</p>
      )}
      {s.arrives_late && rows.length > 0 && <p className="mb-2 text-xs font-medium text-amber-700">No current quotation can deliver before the projected stock-out.</p>}
      {rows.length > 0 && (
        <Table head={['Supplier', { label: 'Unit price', right: true }, 'Price source', 'Lead time', 'Delivery', { label: 'Qty', right: true }, 'MOQ', { label: 'Goods', right: true }, { label: 'Total', right: true }]}>
          {rows.map((r) => (
            <tr key={r.supplier_id} className={r.eligible ? '' : 'text-slate-500'}>
              <Td>
                <div className="font-medium">{r.supplier_name}</div>
                <div className="flex flex-wrap gap-1">
                  {s.recommended === r.supplier_id && <Badge color="green">Recommended</Badge>}
                  {s.lowest_price === r.supplier_id && <Badge color="brand">{isQuotation(r) ? 'Lowest price' : 'Lowest price (historical)'}</Badge>}
                  {s.lowest_current_quotation === r.supplier_id && s.lowest_price !== r.supplier_id && <Badge color="brand">Lowest current quotation</Badge>}
                  {s.lowest_feasible === r.supplier_id && <Badge color="blue">{isQuotation(r) ? 'Lowest that arrives in time' : 'Arrives in time (historical price)'}</Badge>}
                  {!r.eligible && <Badge color="red">Not eligible</Badge>}
                </div>
                {r.exclusion_reasons?.length > 0 && <div className="text-xs text-red-600">{r.exclusion_reasons.join('; ')}</div>}
              </Td>
              <Td right>{r.used ? formatINR(r.used.unit_price) : '—'}</Td>
              <Td className="text-xs">
                {r.used ? (
                  <>
                    {PRICE_SOURCE[r.used.source] ?? r.used.source} · {day(r.used.date)}
                    {r.used.age_days !== undefined && r.used.age_days !== null ? ` (${r.used.age_days} days old)` : ''}
                    {r.price_list && r.purchase_history && r.used.source !== 'purchase_history' && (
                      <div className="text-slate-500">Last paid {formatINR(r.purchase_history.unit_price)} on {day(r.purchase_history.date)}</div>
                    )}
                  </>
                ) : (
                  'No valid price'
                )}
              </Td>
              <Td className="text-xs">
                {r.lead_time_days ?? '—'} days {r.lead_time_source === 'default' && <SourceBadge kind="default" />}
                <div className="text-slate-500">{r.on_time?.note}</div>
              </Td>
              <Td className="whitespace-nowrap text-xs">
                {day(r.arrival_date)}
                <div className={r.feasibility === 'can meet date' ? 'text-emerald-700' : 'text-amber-700'}>{r.feasibility}</div>
              </Td>
              <Td right>
                {qty(r.quantity)}
                {r.moq && (
                  <div className="text-xs text-amber-700" data-testid={`moq-extra-${r.supplier_id}`}>
                    {qty(r.base_quantity ?? r.moq.adjusted_qty - r.moq.extra_units)} needed + {qty(r.moq.extra_units)} extra (minimum order)
                  </div>
                )}
                {r.lead_time_need !== undefined && r.lead_time_need !== r.required_qty && (
                  <div className="text-xs text-slate-500">need for this lead time alone: {qty(r.lead_time_need)}</div>
                )}
              </Td>
              <Td className="text-xs">
                {r.moq ? `Min ${qty(r.moq.min_order_qty)}: +${qty(r.moq.extra_units)} units, +${formatINR(r.moq.extra_cost)}` : moqLabel(r)}
                {r.moq && <div className="font-medium text-amber-700">Quantity and cost are at the minimum: the manager decides when approving</div>}
              </Td>
              <Td right>{r.goods_cost ? formatINR(r.goods_cost) : '—'}</Td>
              <Td right>
                {r.total_cost ? formatINR(r.total_cost) : '—'}
                {r.order_charge === null && r.eligible && <div className="text-xs text-slate-500">order charge unknown</div>}
                {r.order_charge !== null && r.order_charge !== undefined && r.eligible && <div className="text-xs text-slate-500">incl. order charge {formatINR(r.order_charge)}</div>}
              </Td>
            </tr>
          ))}
        </Table>
      )}
      {s.tie_notes?.length > 0 && <p className="mt-2 text-xs text-slate-500">Tie-break: {s.tie_notes.join('; ')}</p>}
    </section>
  )
}

// ---------------------------------------------------------------- actions

function RecActions({ rec, onChanged, onError }) {
  const rows = (rec.data.suppliers?.suppliers ?? []).filter((r) => r.eligible)
  const startSupplier = String(rec.supplier_id ?? rec.data.suppliers?.recommended ?? '')
  // The confirmed price starts as the current quotation; a historical purchase price is never pre-filled.
  const quotedPrice = (sid) => {
    const r = rows.find((x) => String(x.supplier_id) === sid)
    return isQuotation(r) ? String(Number(r.used.unit_price)) : ''
  }
  const [mode, setMode] = useState(null)
  const [supplier, setSupplier] = useState(startSupplier)
  const [price, setPrice] = useState(quotedPrice(startSupplier))
  const [reason, setReason] = useState('')
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  const chosen = rows.find((r) => String(r.supplier_id) === supplier)
  const confirmed = Boolean(rec.data.approved?.price_confirmed)
  if (rec.status !== 'open' && !(rec.status === 'approved' && !confirmed)) return null

  const send = async (path, body) => {
    setBusy(true)
    setErr('')
    try {
      await api(`/replenishment/recommendations/${rec.id}/${path}`, { method: 'POST', body })
      setMode(null)
      await onChanged()
    } catch (e) {
      if (e.details?.code === 'superseded_plan') onError(e.message)
      setErr(e.message)
    } finally {
      setBusy(false)
    }
  }
  const approve = (accept_moq) => {
    if (!chosen) return setErr('Choose a supplier.')
    if (!(Number(price) > 0)) return setErr('Enter the confirmed unit price.')
    send('approve', { supplier_id: Number(supplier), unit_price: price, accept_moq, reason })
  }
  const dismiss = () => {
    if (!reason.trim()) return setErr('Enter a reason for dismissing.')
    send('dismiss', { reason: reason.trim() })
  }
  const options = [
    ...(startSupplier ? [] : [{ value: '', label: 'Choose a supplier…' }]),
    ...rows.map((r) => ({
      value: String(r.supplier_id),
      label: `${r.supplier_name} — ${formatINR(r.used.unit_price)} ${isQuotation(r) ? 'current quotation' : 'historical, not a quotation'} · ${qty(r.base_quantity ?? r.quantity)} units${r.moq ? ` (minimum order ${qty(r.moq.adjusted_qty)})` : ''} · ${r.feasibility}`,
    })),
  ]

  return (
    <div className="mt-4 flex flex-wrap gap-2">
      <Button onClick={() => setMode('approve')} disabled={!rows.length}>
        {rec.status === 'approved' ? 'Confirm price…' : 'Approve…'}
      </Button>
      <Button variant="secondary" onClick={() => setMode('dismiss')}>
        Dismiss…
      </Button>
      {rec.status === 'approved' && !confirmed && (
        <p className="w-full text-xs text-amber-700">Approved before price confirmation was required: confirm the supplier and unit price before creating a draft order.</p>
      )}
      <Modal open={mode === 'approve'} title={`Approve ${rec.data.sku}`} onClose={() => setMode(null)}>
        <div className="space-y-4">
          <p className="text-sm text-slate-600">Approving records your decision only. Stock and purchases change when a purchase order is created, approved and received.</p>
          {!startSupplier && (
            <div className="rounded-lg bg-amber-50 p-3 text-sm text-amber-900" role="note">
              Price confirmation required: no current quotation backs a supplier. Choose a supplier and confirm the price with them.
            </div>
          )}
          <Select
            label="Supplier"
            value={supplier}
            onChange={(e) => {
              setSupplier(e.target.value)
              setPrice(quotedPrice(e.target.value))
            }}
            options={options}
          />
          <Input
            label="Confirmed unit price (₹, excl. GST)"
            type="number"
            min="0.01"
            step="0.01"
            inputMode="decimal"
            value={price}
            onChange={(e) => setPrice(e.target.value)}
            required
          />
          {chosen && (
            <p className="text-xs text-slate-500" data-testid="price-reference">
              {isQuotation(chosen)
                ? `Reference: current quotation ${formatINR(chosen.used.unit_price)} (${PRICE_SOURCE[chosen.used.source]}, from ${day(chosen.used.date)}).`
                : `Reference only: historical purchase price ${formatINR(chosen.used.unit_price)} on ${day(chosen.used.date)} — not a quotation. Confirm the current price with the supplier.`}
            </p>
          )}
          {chosen?.moq && (
            <div className="rounded-lg bg-amber-50 p-3 text-sm text-amber-900" role="note">
              Minimum order is {qty(chosen.moq.min_order_qty)}: ordering {qty(chosen.moq.adjusted_qty)} means {qty(chosen.moq.extra_units)} extra units costing{' '}
              {formatINR(chosen.moq.extra_cost)} more. Decide whether to proceed.
            </div>
          )}
          <Input label="Note (optional)" value={reason} onChange={(e) => setReason(e.target.value)} maxLength={300} />
          {err && <Alert>{err}</Alert>}
          <div className="flex flex-wrap justify-end gap-2">
            {chosen?.moq ? (
              <>
                <Button variant="secondary" onClick={() => approve(false)} loading={busy}>
                  Decline minimum order
                </Button>
                <Button onClick={() => approve(true)} loading={busy}>
                  Accept {qty(chosen.moq.adjusted_qty)} units
                </Button>
              </>
            ) : (
              <Button onClick={() => approve(undefined)} loading={busy}>
                {chosen ? `Approve ${qty(chosen.quantity)} units` : 'Approve'}
              </Button>
            )}
          </div>
        </div>
      </Modal>
      <Modal open={mode === 'dismiss'} title={`Dismiss ${rec.data.sku}`} onClose={() => setMode(null)}>
        <div className="space-y-4">
          <Input label="Reason" value={reason} onChange={(e) => setReason(e.target.value)} maxLength={300} required />
          {err && <Alert>{err}</Alert>}
          <div className="flex justify-end">
            <Button variant="danger" onClick={dismiss} loading={busy}>
              Dismiss recommendation
            </Button>
          </div>
        </div>
      </Modal>
    </div>
  )
}

// ---------------------------------------------------------------- transfers from other stores (multi-store Phase 3)

function TransferHint({ rec, block = false }) {
  const n = rec.data.transfers?.options?.length ?? 0
  const cls = `${block ? 'mt-1 block' : 'block'} text-xs`
  if (rec.transfer) return <span className={`${cls} text-slate-600`}>Transfer {rec.transfer.number} ({rec.transfer.status})</span>
  if (!n) return null
  return <span className={`${cls} text-emerald-700`}>{n === 1 ? 'Transfer option' : `${n} transfer options`}</span>
}

export function TransferOptions({ rec, onChanged, onError }) {
  const t = rec.data.transfers
  const opts = t?.options ?? []
  const [open, setOpen] = useState(false)
  if (!t || (!opts.length && !rec.transfer)) return null
  const actionable = ['open', 'approved'].includes(rec.status) && !rec.transfer
  return (
    <section className="mt-4 rounded-lg bg-white p-4 ring-1 ring-slate-200" data-testid="transfer-options">
      <h3 className="mb-1 text-sm font-semibold text-slate-800">Transfer from another store</h3>
      <p className="mb-3 text-xs text-slate-500">
        The purchase quantity stays {qty(t.purchase_qty)}: you decide whether to move stock from another store and buy only the rest. Another store is offered only what it can spare after its own{' '}
        forecast demand and safety stock. Arrival {day(t.arrival_date)} is an <strong>assumption</strong> ({t.transfer_days}-day transfer time, set in Planning settings); needed by {day(t.required_arrival)}.
      </p>
      {rec.transfer && (
        <p className="mb-3 text-sm text-slate-700" role="status">
          Draft transfer created:{' '}
          <Link className="font-medium underline" to={`/transfers/${rec.transfer.id}`}>
            {rec.transfer.number}
          </Link>{' '}
          ({rec.transfer.status}). Stock moves only when the sending store approves and dispatches it.
        </p>
      )}
      {opts.length > 0 && (
        <Table head={['Store', { label: 'Can spare', right: true }, { label: 'Move', right: true }, { label: 'Then buy', right: true }, 'Arrives']}>
          {opts.map((o) => (
            <tr key={o.store_id}>
              <Td>
                <div className="font-medium text-slate-900">{o.store_name}</div>
                {o.details && (
                  <div className="text-xs text-slate-500" data-testid="transfer-details">
                    On hand {qty(o.details.on_hand)}
                    {Number(o.details.reserved_out) > 0 ? ` (${qty(o.details.reserved_out)} reserved)` : ''} · incoming {qty(o.details.incoming)} · next {o.details.lookahead_days} days&apos; demand {qty(o.details.lookahead_demand)} · safety{' '}
                    {qty(o.details.safety_stock)}
                  </div>
                )}
              </Td>
              <Td right>{qty(o.transferable_qty)}</Td>
              <Td right>{qty(o.suggested_qty)}</Td>
              <Td right>{qty(o.purchase_remaining_qty)}</Td>
              <Td className="whitespace-nowrap">
                {day(o.arrival_date)} <Badge color={o.can_meet_date ? 'green' : 'amber'}>{o.can_meet_date ? 'in time' : 'after needed date'}</Badge>
              </Td>
            </tr>
          ))}
        </Table>
      )}
      {actionable && opts.length > 0 && (
        <div className="mt-3">
          <Button variant="secondary" onClick={() => setOpen(true)}>
            Create draft transfer…
          </Button>
        </div>
      )}
      {open && <TransferDialog rec={rec} options={opts} onClose={() => setOpen(false)} onChanged={onChanged} onError={onError} />}
    </section>
  )
}

function TransferDialog({ rec, options, onClose, onChanged, onError }) {
  const [storeId, setStoreId] = useState(String(options[0].store_id))
  const opt = options.find((o) => String(o.store_id) === storeId) ?? options[0]
  const [loc, setLoc] = useState(String(opt.default_location_id ?? opt.source_locations[0]?.id ?? ''))
  const [amount, setAmount] = useState(String(Number(opt.suggested_qty)))
  const [notes, setNotes] = useState('')
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  const pickStore = (id) => {
    const o = options.find((x) => String(x.store_id) === id)
    setStoreId(id)
    setLoc(String(o.default_location_id ?? o.source_locations[0]?.id ?? ''))
    setAmount(String(Number(o.suggested_qty)))
  }
  const submit = async () => {
    const n = Number(amount)
    if (!loc) return setErr('Choose the location to send from.')
    if (!(n > 0)) return setErr('Enter a quantity above zero.')
    if (n > Number(opt.transferable_qty)) return setErr(`At most ${qty(opt.transferable_qty)} can be moved from ${opt.store_name}.`)
    setBusy(true)
    setErr('')
    try {
      await api(`/replenishment/recommendations/${rec.id}/transfer`, {
        method: 'POST',
        body: { from_location_id: Number(loc), quantity: amount, notes: notes.trim() },
      })
      onClose()
      await onChanged()
    } catch (e) {
      if (e.details?.code === 'superseded_plan') onError(e.message)
      setErr(e.message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <Modal open title={`Transfer ${rec.data.sku}`} onClose={onClose}>
      <div className="space-y-4">
        <p className="text-sm text-slate-600">
          Creates a <strong>draft</strong> transfer into this store&apos;s receiving location. Nothing moves until the sending store approves and dispatches it. The purchase line stays {qty(rec.recommended_qty)} units: buy the rest if
          you still need it.
        </p>
        <Select
          label="From store"
          value={storeId}
          onChange={(e) => pickStore(e.target.value)}
          options={options.map((o) => ({ value: String(o.store_id), label: `${o.store_name} — can spare ${qty(o.transferable_qty)}` }))}
        />
        <Select label="Send from location" value={loc} onChange={(e) => setLoc(e.target.value)} options={opt.source_locations.map((l) => ({ value: String(l.id), label: `${l.name} (${l.code})` }))} />
        <Input
          label={`Quantity (up to ${qty(opt.transferable_qty)})`}
          type="number"
          min="1"
          step="1"
          inputMode="numeric"
          value={amount}
          onChange={(e) => setAmount(e.target.value)}
          required
        />
        <p className="text-xs text-slate-500" data-testid="transfer-remaining">
          Then buy {qty(Math.max(0, Number(rec.recommended_qty) - (Number(amount) || 0)))} of the {qty(rec.recommended_qty)} recommended. Arrives about {day(opt.arrival_date)} (assumed).
        </p>
        <Input label="Note (optional)" value={notes} onChange={(e) => setNotes(e.target.value)} maxLength={200} />
        {err && <Alert>{err}</Alert>}
        <div className="flex justify-end">
          <Button onClick={submit} loading={busy}>
            Create draft transfer
          </Button>
        </div>
      </div>
    </Modal>
  )
}

// ---------------------------------------------------------------- indicators

function IndicatorTab({ plan, loading, error, generate, generating, kind }) {
  if (loading) return <TableSkeleton head={['SKU', 'Product', { label: 'Evidence', className: 'hidden md:table-cell' }, 'Status']} label="Loading plan…" />
  const s = plan?.summary
  const recs = Object.fromEntries((plan?.recommendations ?? []).map((r) => [r.variant_id, r]))
  return (
    <div className="space-y-4">
      <PlanToolbar plan={plan} generate={generate} generating={generating} />
      {error && <Alert>{error}</Alert>}
      {!plan ? (
        <Card>
          <EmptyState>Generate a plan first.</EmptyState>
        </Card>
      ) : (
        <>
          <DataBanner data={s.data} />
          {kind === 'falling' ? (
            <Card title="Falling demand">
              <p className="mb-3 text-sm text-slate-500">
                Recent 28-day sales rate compared with the 28 days before it, using in-stock days only. Independent of stock levels: a falling item may still need a small order.
              </p>
              <Table head={['Item', { label: 'Trend (recent ÷ previous)', right: true }, { label: 'Threshold', right: true, className: 'hidden sm:table-cell' }, 'Evidence', 'Suggested action']} empty={!s.falling_demand.length && <EmptyState>No variants show falling demand.</EmptyState>}>
                {s.falling_demand.map((x) => (
                  <tr key={x.variant_id}>
                    <Td>
                      <div className="font-medium">{x.label}</div>
                      <div className="font-mono text-xs text-slate-500">{x.sku}</div>
                    </Td>
                    <Td right>{dec(x.t_raw)}</Td>
                    <Td right className="hidden sm:table-cell">{dec(x.threshold, 2)}</Td>
                    <Td className="text-xs">
                      {x.evidence?.recent && `Recent ${qty(x.evidence.recent.units)} units / ${qty(x.evidence.recent.days_in_stock)} days`}
                      {x.evidence?.previous && ` · previous ${qty(x.evidence.previous.units)} units / ${qty(x.evidence.previous.days_in_stock)} days`}
                    </Td>
                    <Td className="text-xs">{x.recommendation}</Td>
                  </tr>
                ))}
              </Table>
            </Card>
          ) : (
            <>
              <Card title="Excess stock">
                <p className="mb-3 text-sm text-slate-500">Stock position above the look-ahead demand plus safety stock. Independent of the demand trend.</p>
                <Table head={['Item', { label: 'Position', right: true, className: 'hidden md:table-cell' }, { label: 'Look-ahead demand', right: true, className: 'hidden md:table-cell' }, { label: 'Excess units', right: true }, { label: 'Days of cover', right: true, className: 'hidden md:table-cell' }, { label: 'Value at cost', right: true }, 'Suggested action']} empty={!s.excess_stock.length && <EmptyState>No excess stock.</EmptyState>}>
                  {s.excess_stock.map((x) => (
                    <tr key={x.variant_id}>
                      <Td>
                        <div className="font-medium">{x.label}</div>
                        <div className="font-mono text-xs text-slate-500">{x.sku}</div>
                      </Td>
                      <Td right className="hidden md:table-cell">{qty(x.stock_position)}</Td>
                      <Td right className="hidden md:table-cell">{qty(x.lookahead_demand)}</Td>
                      <Td right>{qty(x.excess_units)}</Td>
                      <Td right className="hidden md:table-cell">{x.days_of_cover ? qty(x.days_of_cover) : '—'}</Td>
                      <Td right>{formatINR(x.value)}</Td>
                      <Td className="text-xs">
                        {x.recommendation}
                        {recs[x.variant_id] && <div className="text-amber-700">Also has an open reorder suggestion</div>}
                      </Td>
                    </tr>
                  ))}
                </Table>
              </Card>
              <Card title="Dead stock">
                <Table head={['Item', 'Last sale', { label: 'Stock', right: true }, { label: 'Value at cost', right: true }, 'Suggested action']} empty={!s.dead_stock.length && <EmptyState>No dead stock.</EmptyState>}>
                  {s.dead_stock.map((x) => (
                    <tr key={x.variant_id}>
                      <Td>
                        <div className="font-medium">{x.label}</div>
                        <div className="font-mono text-xs text-slate-500">{x.sku}</div>
                      </Td>
                      <Td>{x.last_sale ? day(x.last_sale) : 'Never sold'}</Td>
                      <Td right>{qty(x.stock)}</Td>
                      <Td right>{formatINR(x.value)}</Td>
                      <Td className="text-xs">{x.recommendation}</Td>
                    </tr>
                  ))}
                </Table>
              </Card>
            </>
          )}
        </>
      )}
    </div>
  )
}

// ---------------------------------------------------------------- festival calendar

const EMPTY_FEST = { name: '', type: 'festival', start_date: '', end_date: '', states: [], category_ids: [], expected_change_pct: '', prep_days: '0', notes: '', is_active: true }
const listOf = (d) => (Array.isArray(d) ? d : d?.items ?? [])

// Plan tab while the latest plan loads: summary figures, then the recommendations table.
function PlanSkeleton() {
  return (
    <SkeletonRegion label="Loading replenishment plan…">
      <div className="space-y-4">
        <div className="flex flex-wrap gap-2"><Bone className="h-9 w-36" /><Bone className="h-9 w-28" /></div>
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {Array.from({ length: 4 }, (_, i) => <SkeletonStatCard key={i} />)}
        </div>
        <SkeletonCard lines={0}><SkeletonTable head={['SKU', 'Product', 'Priority', { label: 'Order qty', right: true }, { label: 'Supplier', className: 'hidden md:table-cell' }, 'Status']} rows={6} /></SkeletonCard>
      </div>
    </SkeletonRegion>
  )
}

const FESTIVAL_HEAD = ['Name', { label: 'Dates', className: 'hidden sm:table-cell' }, { label: 'Regions', className: 'hidden md:table-cell' }, { label: 'Categories', className: 'hidden md:table-cell' }, { label: 'Expected change', right: true, className: 'hidden sm:table-cell' }, { label: 'Prep days', right: true, className: 'hidden md:table-cell' }, 'Status', '']

function CalendarTab() {
  const [showInactive, setShowInactive] = useState(false)
  const { data, error, loading, reload } = useApi(`/festivals?page_size=200${showInactive ? '' : '&active=true'}`)
  const states = useApi('/replenishment/states')
  const cats = useApi('/categories')
  const [edit, setEdit] = useState(null)
  const [history, setHistory] = useState(null)
  const stateName = Object.fromEntries(listOf(states.data).map((s) => [s.code, s.name]))
  const catName = Object.fromEntries(listOf(cats.data).map((c) => [c.id, c.name]))

  const regions = (f) => (f.states.length ? f.states.map((c) => stateName[c] ?? c).join(', ') : 'All states')
  const categories = (f) => (f.category_ids.length ? f.category_ids.map((c) => catName[c] ?? `#${c}`).join(', ') : 'All categories')
  const pct = (v) => (v === null ? '—' : `${Number(v) > 0 ? '+' : ''}${Number(v)}%`)
  const showHistory = async (f) => setHistory({ f, rows: await api(`/festivals/${f.lineage_id}/history`) })

  return (
    <Card
      title="Festival calendar"
      action={
        <Button onClick={() => setEdit(EMPTY_FEST)}>
          <CalendarDays className="size-4" aria-hidden /> Add entry
        </Button>
      }
    >
      <p className="mb-3 text-sm text-slate-500">
        Expected changes here are <SourceBadge kind="configured" /> — used only until enough past festival sales exist (then <SourceBadge kind="actual" /> evidence is used). Every edit saves a new version; forecasts only use what was recorded before their date.
      </p>
      <label className="mb-3 flex items-center gap-2 text-sm">
        <input type="checkbox" checked={showInactive} onChange={(e) => setShowInactive(e.target.checked)} /> Show inactive entries
      </label>
      {error && <Alert>{error}</Alert>}
      {loading ? (
        <TableSkeleton head={FESTIVAL_HEAD} label="Loading festival calendar…" />
      ) : (
        <Table head={FESTIVAL_HEAD} empty={!data?.items?.length && <EmptyState>No calendar entries.</EmptyState>}>
          {data?.items?.map((f) => (
            <tr key={f.id}>
              <Td>
                <div className="font-medium">{f.name}</div>
                <div className="text-xs capitalize text-slate-500">{f.type}</div>
                <div className="text-xs text-slate-500 md:hidden">
                  <span className="sm:hidden">{day(f.start_date)} – {day(f.end_date)} · {pct(f.expected_change_pct)} · </span>
                  {regions(f)} · {categories(f)} · prep {f.prep_days} days
                </div>
              </Td>
              <Td className="hidden whitespace-nowrap sm:table-cell">
                {day(f.start_date)} – {day(f.end_date)}
              </Td>
              <Td className="hidden text-xs md:table-cell">{regions(f)}</Td>
              <Td className="hidden text-xs md:table-cell">{categories(f)}</Td>
              <Td right className="hidden sm:table-cell">{pct(f.expected_change_pct)}</Td>
              <Td right className="hidden md:table-cell">{f.prep_days}</Td>
              <Td>
                <div className="flex flex-wrap gap-1">
                  {f.is_simulated && <SourceBadge kind="simulated" />}
                  <Badge color={f.is_active ? 'green' : 'slate'}>{f.is_active ? 'Active' : 'Inactive'}</Badge>
                </div>
              </Td>
              <Td className="whitespace-nowrap text-right">
                {!f.is_simulated && (
                  <Button variant="ghost" className="px-2 py-1" onClick={() => setEdit(f)}>
                    Edit
                  </Button>
                )}
                <Button variant="ghost" className="px-2 py-1" onClick={() => showHistory(f)}>
                  History
                </Button>
              </Td>
            </tr>
          ))}
        </Table>
      )}
      {edit && (
        <FestivalForm
          initial={edit}
          states={listOf(states.data)}
          cats={listOf(cats.data)}
          onClose={() => setEdit(null)}
          onSaved={() => {
            setEdit(null)
            reload()
          }}
        />
      )}
      <Modal open={!!history} title={`History — ${history?.f.name ?? ''}`} onClose={() => setHistory(null)}>
        <ul className="space-y-2 text-sm">
          {history?.rows.map((v) => (
            <li key={v.id} className="rounded-lg bg-slate-50 p-2">
              <div className="font-medium">
                Recorded {formatDateTime(v.recorded_at)}
                {v.superseded_at ? ` · replaced ${formatDateTime(v.superseded_at)}` : ' · current'}
              </div>
              <div className="text-xs text-slate-600">
                {day(v.start_date)} – {day(v.end_date)} · {v.expected_change_pct === null ? 'no expected change' : `${Number(v.expected_change_pct)}%`} · {v.is_active ? 'active' : 'inactive'}
              </div>
            </li>
          ))}
        </ul>
      </Modal>
    </Card>
  )
}

function FestivalForm({ initial, states, cats, onClose, onSaved }) {
  const [f, setF] = useState({
    ...EMPTY_FEST,
    ...initial,
    expected_change_pct: initial.expected_change_pct === null || initial.expected_change_pct === undefined || initial.expected_change_pct === '' ? '' : String(Number(initial.expected_change_pct)),
    prep_days: String(initial.prep_days ?? 0),
  })
  const [errors, setErrors] = useState({})
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value })
  const toggle = (k, v) => setF({ ...f, [k]: f[k].includes(v) ? f[k].filter((x) => x !== v) : [...f[k], v] })

  const save = async (e) => {
    e.preventDefault()
    const v = validateFestival(f)
    setErrors(v)
    if (Object.keys(v).length) return
    setBusy(true)
    setErr('')
    const body = {
      name: f.name.trim(),
      type: f.type,
      start_date: f.start_date,
      end_date: f.end_date,
      states: f.states,
      category_ids: f.category_ids,
      expected_change_pct: f.expected_change_pct === '' ? null : f.expected_change_pct,
      prep_days: Number(f.prep_days),
      notes: f.notes,
      is_active: f.is_active,
    }
    try {
      await api(initial.id ? `/festivals/${initial.id}` : '/festivals', { method: initial.id ? 'PUT' : 'POST', body })
      onSaved()
    } catch (x) {
      setErr(x.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal open title={initial.id ? `Edit ${initial.name}` : 'Add calendar entry'} onClose={onClose}>
      <form className="space-y-4" onSubmit={save} noValidate>
        <Input label="Name" value={f.name} onChange={set('name')} error={errors.name} maxLength={100} />
        <Select label="Type" value={f.type} onChange={set('type')} options={['festival', 'season', 'promotion', 'other'].map((t) => ({ value: t, label: t[0].toUpperCase() + t.slice(1) }))} />
        <div className="grid grid-cols-2 gap-3">
          <Input label="Start date" type="date" value={f.start_date} onChange={set('start_date')} error={errors.start_date} />
          <Input label="End date" type="date" value={f.end_date} onChange={set('end_date')} error={errors.end_date} />
        </div>
        <div className="grid grid-cols-2 gap-3">
          <Input label="Expected demand change (%)" type="number" step="any" value={f.expected_change_pct} onChange={set('expected_change_pct')} error={errors.expected_change_pct} hint="Your assumption; blank = none" />
          <Input label="Preparation lead time (days)" type="number" min="0" value={f.prep_days} onChange={set('prep_days')} error={errors.prep_days} />
        </div>
        <fieldset>
          <legend className="text-sm font-medium text-slate-700">Regions (none = all states)</legend>
          <div className="mt-1 grid max-h-32 grid-cols-2 gap-1 overflow-y-auto rounded-lg p-2 text-sm ring-1 ring-slate-200">
            {states.map((s) => (
              <label key={s.code} className="flex items-center gap-2">
                <input type="checkbox" checked={f.states.includes(s.code)} onChange={() => toggle('states', s.code)} /> {s.name}
              </label>
            ))}
          </div>
        </fieldset>
        <fieldset>
          <legend className="text-sm font-medium text-slate-700">Categories (none = all)</legend>
          <div className="mt-1 grid max-h-32 grid-cols-2 gap-1 overflow-y-auto rounded-lg p-2 text-sm ring-1 ring-slate-200">
            {cats.map((c) => (
              <label key={c.id} className="flex items-center gap-2">
                <input type="checkbox" checked={f.category_ids.includes(c.id)} onChange={() => toggle('category_ids', c.id)} /> {c.name}
              </label>
            ))}
          </div>
        </fieldset>
        <Input label="Notes" value={f.notes} onChange={set('notes')} maxLength={300} />
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={f.is_active} onChange={(e) => setF({ ...f, is_active: e.target.checked })} /> Active
        </label>
        {err && <Alert>{err}</Alert>}
        <div className="flex justify-end">
          <Button type="submit" loading={busy}>
            Save
          </Button>
        </div>
      </form>
    </Modal>
  )
}

// ---------------------------------------------------------------- planning settings

function SettingsTab() {
  const { data, error, loading, reload } = useApi('/replenishment/settings')
  const [f, setF] = useState(null)
  const [errors, setErrors] = useState({})
  const [msg, setMsg] = useState('')
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    if (data) setF(Object.fromEntries(Object.entries(data.config).map(([k, v]) => [k, String(v)])))
  }, [data])
  if (loading || !f) return error ? <Alert>{error}</Alert> : <FormSkeleton title="Planning settings" fields={8} label="Loading planning settings…" />
  const custom = new Set(data.customised ?? [])

  const save = async (values) => {
    const v = validateSettings(values)
    setErrors(v)
    if (Object.keys(v).length) return
    setBusy(true)
    setErr('')
    setMsg('')
    try {
      await api('/replenishment/settings', { method: 'PUT', body: Object.fromEntries(Object.entries(values).map(([k, x]) => [k, x])) })
      setMsg('Planning settings saved. They apply to the next plan you generate.')
      reload()
    } catch (x) {
      setErr(x.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Card
      title="Planning settings"
      action={
        <Button variant="secondary" onClick={() => save(Object.fromEntries(Object.entries(data.defaults).map(([k, v]) => [k, String(v)])))} disabled={busy}>
          <Settings2 className="size-4" aria-hidden /> Reset to defaults
        </Button>
      }
    >
      <p className="mb-4 text-sm text-slate-500">
        These are <SourceBadge kind="configured" /> values used by the calculation. Changed values are marked; each plan keeps a copy of the settings it used.
      </p>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          save(f)
        }}
        noValidate
        className="space-y-6"
      >
        {SETTING_GROUPS.map(([title, fields]) => (
          <fieldset key={title}>
            <legend className="mb-2 text-sm font-semibold text-slate-800">{title}</legend>
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {fields.map(([k, label, hint]) => (
                <Input
                  key={k}
                  label={custom.has(k) ? `${label} •` : label}
                  type="number"
                  step="any"
                  value={f[k]}
                  onChange={(e) => setF({ ...f, [k]: e.target.value })}
                  error={errors[k]}
                  hint={[hint, custom.has(k) && `Default ${String(data.defaults[k])}`].filter(Boolean).join(' · ') || undefined}
                />
              ))}
            </div>
          </fieldset>
        ))}
        {err && <Alert>{err}</Alert>}
        {msg && (
          <Alert type="success" onClose={() => setMsg('')}>
            {msg}
          </Alert>
        )}
        <div className="flex justify-end">
          <Button type="submit" loading={busy}>
            Save settings
          </Button>
        </div>
      </form>
    </Card>
  )
}

// ---------------------------------------------------------------- forecast check

function Metrics({ m }) {
  if (!m || !m.n) return <span className="text-slate-500">no samples</span>
  return (
    <span className="tabular-nums">
      n={m.n} · MAE {dec(m.mae, 2)} · WAPE {m.wape === null ? '—' : `${(Number(m.wape) * 100).toFixed(1)}%`} · bias {dec(m.bias, 2)}
    </span>
  )
}

function ForecastCheck() {
  const [run, setRun] = useState(false)
  return (
    <div className="space-y-4">
      <Card title="Forecast check (point-in-time backtest)">
        <p className="mb-3 text-sm text-slate-500">
          Re-runs the forecast at past dates using only what was known then, and compares it with what actually sold. Results describe past accuracy on this store's data; passing tests or good results on demo data are not proof of future accuracy.
        </p>
        {!run && <Button onClick={() => setRun(true)}>Run forecast check</Button>}
        {run && <BacktestResult />}
      </Card>
    </div>
  )
}

function GroupTable({ groups }) {
  return (
    <Table head={['Group', 'This method', 'Simple baseline (last 28 days)']}>
      {[
        ['all', 'All variants'],
        ['sufficient', 'Enough history'],
        ['insufficient', 'Limited history'],
      ].map(([k, label]) =>
        groups?.[k] ? (
          <tr key={k}>
            <Td>{label}</Td>
            <Td>
              <Metrics m={groups[k].model} />
            </Td>
            <Td>
              <Metrics m={groups[k].baseline_last_28_days} />
            </Td>
          </tr>
        ) : null,
      )}
    </Table>
  )
}

function BacktestResult() {
  const { data, error, loading } = useApi('/replenishment/backtest')
  if (loading) return <TableSkeleton head={['Data', { label: 'Forecasts', right: true }, { label: 'MAE', right: true }, { label: 'Bias', right: true }]} rows={3} label="Checking past forecasts…" />
  if (error) return <Alert>{error}</Alert>
  const pit = data.point_in_time
  const retro = data.retrospective
  return (
    <div className="space-y-4" data-testid="backtest">
      <DataBanner data={data.data} />
      <p className="text-sm">
        <strong>Status:</strong> {data.status}
      </p>
      {data.data_note && <p className="text-sm text-slate-600">{data.data_note}</p>}
      <p className="text-xs text-slate-500">
        Horizon {data.horizon_days} days · {data.origins?.length ?? 0} forecast dates · {data.supplier_settings_note}
      </p>
      {pit && (
        <section>
          <h3 className="mb-2 text-sm font-semibold text-slate-800">Point-in-time results (the only accuracy measure)</h3>
          <GroupTable groups={pit.groups} />
          <p className="mt-1 text-xs text-slate-500">{pit.no_forecast_samples} cases had no forecast (not enough history) and are not scored.</p>
        </section>
      )}
      <p className="text-xs text-slate-500">MAE = average units off per forecast; WAPE = total error ÷ total sold; bias above 0 = over-forecasting.</p>
      {retro && (
        <section className="rounded-lg bg-amber-50 p-3 text-sm text-amber-900">
          <h3 className="font-semibold">Retrospective analysis — not a measure of live accuracy</h3>
          <p className="mb-2">{retro.label}</p>
          <GroupTable groups={retro.groups} />
        </section>
      )}
    </div>
  )
}
