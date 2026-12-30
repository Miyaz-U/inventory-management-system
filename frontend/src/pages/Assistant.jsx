import { Bot, Boxes, ChevronDown, Lightbulb, Loader2, PackagePlus, Send, ShieldCheck, TrendingUp, TriangleAlert } from 'lucide-react'
import { useState } from 'react'
import { Alert, Badge, Button, Card, PageHeader } from '../components/ui.jsx'
import { ListSkeleton } from '../components/Skeleton.jsx'
import { api } from '../lib/api.js'
import { formatDateTime, formatINR, formatNumber } from '../lib/format.js'
import { useApi } from '../lib/useApi.js'

export const AGENTS = {
  supervisor: { label: 'Retail Supervisor Agent', icon: Bot, color: 'slate' },
  inventory: { label: 'Inventory Intelligence Agent', icon: Boxes, color: 'blue' },
  sales: { label: 'Sales Intelligence Agent', icon: TrendingUp, color: 'brand' },
  replenishment: { label: 'Stock Replenishment Agent', icon: PackagePlus, color: 'green' },
  assistant: { label: 'Trendz AI Assistant', icon: Bot, color: 'brand' },
}
// Any agent name, including one this page does not know (an older or newer saved run), renders safely.
export const agentInfo = (a) => AGENTS[a] ?? { label: String(a || 'Unknown agent'), icon: Bot, color: 'slate' }
// The unified assistant groups its supporting data by capability.
const CAPABILITY = { inventory: 'Inventory', sales: 'Sales', replenishment: 'Stock replenishment' }
const LEGACY_AGENTS = ['supervisor', 'inventory', 'sales', 'replenishment']
const isUnified = (agents) => (agents ?? []).includes('assistant')
export const MODE = {
  deterministic: ['Built-in analysis', 'slate'],
  llm: ['AI model', 'green'],
  fallback: ['AI model + built-in fallback', 'amber'],
}
const SUGGESTIONS = [
  'Which items are low on stock?',
  'What should I reorder before the next festival?',
  'What were the best sellers this week?',
  'How is the store doing this month?',
  'Show dead stock with no sales in 60 days',
  'Sales by size and colour over the last 30 days',
  'What is the payment mix this week?',
]

export const humanize = (k) => k.replaceAll('_', ' ').replace(/^./, (c) => c.toUpperCase())

/** Any tool value as readable text: never "[object Object]", "null" or "undefined". */
export function formatValue(v) {
  if (v === null || v === undefined || v === '') return '—'
  if (typeof v === 'boolean') return v ? 'Yes' : 'No'
  if (Array.isArray(v)) return v.length ? v.map(formatValue).join('; ') : '—'
  if (typeof v === 'object') {
    const parts = Object.entries(v).filter(([, x]) => x !== null && x !== undefined && x !== '')
    return parts.length ? parts.map(([k, x]) => `${humanize(k)}: ${formatValue(x)}`).join(' · ') : '—'
  }
  return String(v)
}

const SUPPLIER_FACTS = [
  ['sku', 'SKU'], ['required_date', 'Required arrival'], ['stock_out_date', 'Projected stock-out'],
  ['order_needed', 'Order needed'], ['recommended_qty', 'Calculated quantity'], ['lowest_price', 'Lowest price'],
  ['lowest_current_quotation', 'Lowest current quotation'], ['lowest_feasible', 'Lowest that can meet the date'],
  ['recommended', 'Recommended supplier'],
]

/** Only a supplier backed by a current quotation is shown as recommended; a historical lowest price is labelled. */
function supplierFact(data, k) {
  if (k === 'recommended') {
    if (data.recommended) return `${data.recommended}${data.recommendation_basis ? ` (${data.recommendation_basis})` : ''}`
    return (data.suppliers || []).some((r) => r.eligible) ? 'None: no current quotation' : 'None'
  }
  if (k === 'lowest_current_quotation' && !data[k]) return 'None'
  if (k === 'lowest_price' && data[k]) {
    const row = (data.suppliers || []).find((r) => r.supplier === data[k])
    if (row && row.price_source && !row.price_source.startsWith('price_list')) return `${data[k]} (historical purchase price, reference only)`
  }
  return formatValue(data[k])
}

const priceRef = (p) => (p ? `${formatINR(p.unit_price)} (${p.source === 'purchase_history' ? 'historical purchase' : 'price list'}, ${p.date})` : null)

function moqText(r) {
  if (r.moq) return `Min ${r.moq.min_order_qty}: order ${r.moq.adjusted_qty} (+${r.moq.extra_units} units, +${formatINR(r.moq.extra_cost)})`
  if (r.moq_source?.startsWith('no minimum')) return 'No minimum (price list minimum 1)'
  if (r.min_order_qty && r.moq_source === 'price list') return `Min ${r.min_order_qty} (price list)`
  return r.moq_source ? 'Not recorded' : '—'
}

/** supplier_options: one row per supplier with clearly labelled price type, lead time, feasibility and exclusions. */
export function SupplierOptions({ data }) {
  const rows = data.suppliers || []
  const notes = [data.no_supplier_reason, ...(data.tie_notes || []), data.total_cost_note, data.data_note].filter(Boolean)
  return (
    <div className="space-y-2">
      <p className="font-mono text-xs font-semibold text-slate-700">supplier_options</p>
      <dl className="grid grid-cols-1 gap-x-4 gap-y-0.5 text-xs sm:grid-cols-2">
        {SUPPLIER_FACTS.map(([k, label]) => (
          <div key={k} className="flex justify-between gap-2"><dt className="text-slate-500">{label}</dt><dd className="font-medium">{supplierFact(data, k)}</dd></div>
        ))}
      </dl>
      {rows.length === 0 ? (
        <p className="text-xs text-slate-600">No supplier has price information for this SKU.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="min-w-full text-xs" aria-label="Supplier comparison">
            <thead>
              <tr>{['Supplier', 'Eligible', 'Unit price', 'Price type', 'Price date', 'Other price', 'MOQ', 'Order charge', 'Total cost', 'Lead time', 'Arrival', 'Feasibility', 'On-time record', 'Exclusion reasons'].map((c) => (
                <th key={c} scope="col" className="whitespace-nowrap pr-3 text-left font-medium text-slate-500">{c}</th>
              ))}</tr>
            </thead>
            <tbody>
              {rows.map((r) => {
                const listed = r.price_source?.startsWith('price_list')
                const other = listed ? r.purchase_history_price : r.price_list_price
                return (
                  <tr key={r.supplier} className="border-t border-slate-100 align-top">
                    <th scope="row" className="pr-3 py-0.5 text-left font-medium">{r.supplier}</th>
                    <td className="pr-3">{r.eligible ? 'Yes' : 'No'}</td>
                    <td className="pr-3 whitespace-nowrap">{r.eligible ? formatINR(r.unit_price) : '—'}</td>
                    <td className="pr-3">{r.eligible ? (listed ? 'Current price list' : 'Historical purchase price (not a quotation)') : '—'}</td>
                    <td className="pr-3 whitespace-nowrap">{formatValue(r.price_date)}</td>
                    <td className="pr-3">{formatValue(priceRef(other))}</td>
                    <td className="pr-3">{r.eligible ? moqText(r) : '—'}</td>
                    <td className="pr-3 whitespace-nowrap">{r.order_charge != null ? formatINR(r.order_charge) : r.eligible ? 'Not recorded' : '—'}</td>
                    <td className="pr-3 whitespace-nowrap">{r.total_cost != null ? `${formatINR(r.total_cost)}${listed ? '' : ' (historical)'}` : '—'}</td>
                    <td className="pr-3">{r.eligible ? `${r.lead_time_days} days (${r.lead_time_source === 'default' ? 'assumed default' : 'recorded'})` : '—'}</td>
                    <td className="pr-3 whitespace-nowrap">{formatValue(r.arrival_date)}</td>
                    <td className="pr-3">{r.eligible ? (r.feasibility === 'can meet date' ? 'Can meet date' : "Can't meet date") : '—'}</td>
                    <td className="pr-3">{formatValue(r.on_time)}</td>
                    <td className="pr-3">{formatValue(r.exclusion_reasons)}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
      {notes.length > 0 && <ul className="list-disc pl-5 text-xs text-slate-600">{notes.map((n) => <li key={n}>{n}</li>)}</ul>}
    </div>
  )
}

/** Generic renderer for a tool's read-only output: scalars as a list, arrays of rows as small tables. */
export function ToolData({ name, data }) {
  if (name === 'supplier_options' && data && Array.isArray(data.suppliers)) return <SupplierOptions data={data} />
  const entries = Object.entries(data || {})
  const scalars = entries.filter(([, v]) => v === null || typeof v !== 'object')
  const isRows = (v) => v.every((x) => x && typeof x === 'object' && !Array.isArray(x))
  const tables = entries.filter(([, v]) => Array.isArray(v) && v.length && isRows(v))
  const lists = entries.filter(([, v]) => Array.isArray(v) && v.length && !isRows(v))
  const maps = entries.filter(([, v]) => v && typeof v === 'object' && !Array.isArray(v))
  return (
    <div className="space-y-2">
      <p className="font-mono text-xs font-semibold text-slate-700">{name}</p>
      {scalars.length > 0 && (
        <dl className="grid grid-cols-2 gap-x-4 gap-y-0.5 text-xs sm:grid-cols-3">
          {scalars.map(([k, v]) => (
            <div key={k} className="flex justify-between gap-2"><dt className="text-slate-500">{humanize(k)}</dt><dd className="font-medium">{formatValue(v)}</dd></div>
          ))}
        </dl>
      )}
      {maps.map(([k, v]) => (
        <p key={k} className="text-xs text-slate-600">{humanize(k)}: {formatValue(v)}</p>
      ))}
      {lists.map(([k, v]) => (
        <p key={k} className="text-xs text-slate-600">{humanize(k)}: {formatValue(v)}</p>
      ))}
      {tables.map(([k, rows]) => {
        // Columns are every key in any row (rows may differ); each cell is looked up by its column.
        const cols = [...new Set(rows.flatMap((r) => Object.keys(r)))]
        return (
          <div key={k} className="overflow-x-auto">
            <table className="min-w-full text-xs">
              <caption className="text-left text-slate-500">{humanize(k)}{rows.length > 15 ? ` (first 15 of ${rows.length})` : ''}</caption>
              <thead><tr>{cols.map((c) => <th key={c} scope="col" className="pr-3 text-left font-medium text-slate-500">{humanize(c)}</th>)}</tr></thead>
              <tbody>{rows.slice(0, 15).map((r, i) => <tr key={i} className="border-t border-slate-100">{cols.map((c) => <td key={c} className="pr-3 py-0.5">{formatValue(r[c])}</td>)}</tr>)}</tbody>
            </table>
          </div>
        )
      })}
    </div>
  )
}

function AgentBadges({ agents }) {
  return (
    <span className="flex flex-wrap gap-1">
      {agents.map((a) => {
        const A = agentInfo(a)
        return <Badge key={a} color={A.color}><A.icon className="mr-1 size-3" aria-hidden />{A.label}</Badge>
      })}
    </span>
  )
}

export function AnswerCard({ run }) {
  const a = run.answer
  const [open, setOpen] = useState(false)
  const [mode, modeColor] = MODE[a.mode] ?? [a.mode, 'slate']
  const unified = isUnified(a.agents_used)
  return (
    <Card>
      <div className="mb-3 flex flex-wrap items-start justify-between gap-2">
        <p className="font-medium text-slate-900" data-testid="ai-question">“{run.question}”</p>
        <span className="text-xs text-slate-500">{formatDateTime(run.created_at)}</span>
      </div>
      <div className="mb-3 flex flex-wrap items-center gap-2 text-xs text-slate-600" data-testid="ai-handled-by">
        <span>Handled by</span>
        <AgentBadges agents={unified ? ['assistant'] : ['supervisor', ...a.agents_used]} />
        <Badge color={modeColor}>{mode}</Badge>
      </div>
      <p className="whitespace-pre-line text-sm leading-relaxed text-slate-800" data-testid="ai-answer">{a.answer}</p>

      {Object.keys(a.key_figures).length > 0 && (
        <dl className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
          {Object.entries(a.key_figures).map(([k, v]) => (
            <div key={k} className="rounded-lg bg-slate-50 px-3 py-2">
              <dt className="text-xs text-slate-500">{k}</dt>
              <dd className="text-base font-semibold text-slate-900" data-testid={`ai-figure-${k}`}>{v}</dd>
            </div>
          ))}
        </dl>
      )}
      {a.findings.length > 0 && (
        <div className="mt-4">
          <h3 className="text-sm font-semibold text-slate-900">Findings</h3>
          <ul className="mt-1 list-disc space-y-0.5 pl-5 text-sm text-slate-700">{a.findings.map((f, i) => <li key={i}>{f}</li>)}</ul>
        </div>
      )}
      {a.recommendations.length > 0 && (
        <div className="mt-4 rounded-lg bg-brand-50 p-3">
          <h3 className="flex items-center gap-1 text-sm font-semibold text-brand-800"><Lightbulb className="size-4" aria-hidden /> Recommendations</h3>
          <ul className="mt-1 list-disc space-y-0.5 pl-5 text-sm text-slate-800">{a.recommendations.map((r, i) => <li key={i}>{r}</li>)}</ul>
          <p className="mt-2 flex items-center gap-1 text-xs text-slate-600"><ShieldCheck className="size-3.5" aria-hidden /> Advice only — the assistant has read-only access and cannot change stock, prices or sales.</p>
        </div>
      )}
      {a.limitations.length > 0 && (
        <div className="mt-4 rounded-lg bg-amber-50 p-3 text-xs text-amber-800" role="note">
          <p className="flex items-center gap-1 font-semibold"><TriangleAlert className="size-3.5" aria-hidden /> Notes</p>
          <ul className="mt-1 list-disc pl-5">{a.limitations.map((l, i) => <li key={i}>{l}</li>)}</ul>
        </div>
      )}
      <button onClick={() => setOpen(!open)} className="mt-4 flex items-center gap-1 text-sm font-medium text-brand-700 hover:underline" aria-expanded={open}>
        <ChevronDown className={`size-4 transition ${open ? 'rotate-180' : ''}`} aria-hidden /> How this answer was produced
      </button>
      {open && (
        <div className="mt-3 space-y-4 border-t border-slate-100 pt-3 text-sm">
          <p className="text-slate-700"><span className="font-medium">Reasoning:</span> {a.reasoning_summary}</p>
          <p className="text-slate-700"><span className="font-medium">{unified ? 'Plan:' : 'Supervisor routing:'}</span> {a.route_reason}</p>
          <ol className="space-y-1 text-xs" aria-label="Execution trace">
            {run.trace.map((t, i) => (
              <li key={i} className="flex flex-wrap gap-2">
                <span className="font-mono text-slate-500">{t.step}</span>
                {t.tool && <span className="font-mono">{t.tool}({Object.entries(t.args || {}).map(([k, v]) => `${k}=${v}`).join(', ')})</span>}
                {t.status && <Badge color={t.status === 'ok' ? 'green' : 'red'}>{t.status}</Badge>}
                {t.mode && <span className="text-slate-500">{t.mode}</span>}
                {t.agents && <span className="text-slate-500">→ {t.agents.join(', ')}</span>}
                {t.ms !== undefined && <span className="text-slate-500">{t.ms} ms</span>}
              </li>
            ))}
          </ol>
          {a.agent_results.map((r) => (
            <div key={r.agent} className="space-y-3 rounded-lg p-3 ring-1 ring-slate-200">
              <p className="font-medium">{unified ? `${CAPABILITY[r.agent] ?? r.agent} data` : agentInfo(r.agent).label}</p>
              <p className="text-slate-700">{r.summary}</p>
              <p className="text-xs font-medium text-slate-500">Supporting data (read-only queries)</p>
              {Object.entries(r.data).map(([name, d]) => <ToolData key={name} name={name} data={d} />)}
            </div>
          ))}
          <p className="text-xs text-slate-500">Tokens: {formatNumber(run.input_tokens)} in / {formatNumber(run.output_tokens)} out · {run.latency_ms} ms</p>
        </div>
      )}
    </Card>
  )
}

export default function Assistant() {
  const status = useApi('/ai/status')
  const history = useApi('/ai/runs')
  const [question, setQuestion] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [runs, setRuns] = useState([])
  const max = status.data?.limits.max_question_chars ?? 500

  async function ask(q) {
    const text = (q ?? question).trim()
    if (!text) return
    setBusy(true)
    setError('')
    try {
      const run = await api('/ai/ask', { method: 'POST', body: { question: text } })
      setRuns((r) => [run, ...r])
      setQuestion('')
      status.reload()
      history.reload()
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }
  async function open(id) {
    try {
      const run = await api(`/ai/runs/${id}`)
      setRuns((r) => [run, ...r.filter((x) => x.id !== id)])
    } catch (e) {
      setError(e.message)
    }
  }

  const s = status.data
  const unifiedEngine = s?.engine === 'unified'
  return (
    <>
      <PageHeader title="AI assistant" subtitle={unifiedEngine
        ? 'Ask about stock, sales and what to reorder. The Trendz AI Assistant answers from live store data (read-only).'
        : 'Ask about stock, sales and what to reorder. Four agents answer from live store data (read-only): a supervisor routes your question to the Inventory, Sales and Stock Replenishment agents.'} />
      <div className="grid gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-2">
          <Card>
            <form onSubmit={(e) => { e.preventDefault(); ask() }} className="space-y-3">
              <label htmlFor="ai-q" className="block text-sm font-medium text-slate-700">Your question</label>
              <textarea
                id="ai-q"
                rows={3}
                maxLength={max}
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); ask() } }}
                placeholder="e.g. Which best sellers are running low on stock?"
                className="block w-full rounded-lg border-0 px-3 py-2 text-sm ring-1 ring-field placeholder:text-slate-500 focus:ring-2 focus:ring-brand-500"
              />
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-xs text-slate-500">{question.length}/{max}</span>
                <Button type="submit" loading={busy} disabled={!question.trim()}><Send className="size-4" aria-hidden /> Ask</Button>
              </div>
              <div className="flex flex-wrap gap-2">
                {SUGGESTIONS.map((q) => (
                  <button key={q} type="button" disabled={busy} onClick={() => ask(q)} className="rounded-full bg-slate-100 px-3 py-1 text-xs text-slate-700 hover:bg-slate-200 disabled:opacity-50">{q}</button>
                ))}
              </div>
            </form>
          </Card>
          {busy && (
            <Card>
              <div role="status" className="flex flex-wrap items-center gap-3 text-sm text-slate-600">
                <Loader2 className="size-5 animate-spin text-brand-600" aria-hidden />
                <span>{unifiedEngine ? 'Trendz AI Assistant is analysing your question…' : 'Retail Supervisor is routing your question to the Inventory, Sales and/or Stock Replenishment agents…'}</span>
              </div>
            </Card>
          )}
          {error && <Alert onClose={() => setError('')}>{error}</Alert>}
          {runs.map((r) => <AnswerCard key={`${r.id}-${r.created_at}`} run={r} />)}
          {!runs.length && !busy && (
            <p className="rounded-xl border border-dashed border-slate-300 p-8 text-center text-sm text-slate-500">
              Answers appear here with the agents that handled them, key figures, findings and the data behind them.
            </p>
          )}
        </div>
        <div className="space-y-6">
          <Card title="Assistant status">
            {status.error ? <Alert>{status.error}</Alert> : !s ? <ListSkeleton items={4} label="Loading agent status…" /> : (
              <div className="space-y-3 text-sm">
                <p className="flex items-center justify-between">
                  <span>Mode</span>
                  <Badge color={s.mode === 'llm' ? 'green' : 'slate'}>{s.mode === 'llm' ? `AI model (${s.provider})` : 'Built-in analysis (no AI model)'}</Badge>
                </p>
                {s.mode !== 'llm' && <p className="text-xs text-slate-500">{s.note || 'No AI provider is configured, so answers use built-in analysis — no paid API calls.'}</p>}
                <p className="text-xs font-medium text-slate-600">{unifiedEngine ? 'One assistant' : '4 agents'}</p>
                <ul className="space-y-1" aria-label="Agents">
                  {(unifiedEngine ? ['assistant'] : LEGACY_AGENTS).map((k) => { const A = agentInfo(k); return <li key={k} className="flex items-center gap-2"><A.icon className="size-4 text-slate-500" aria-hidden />{A.label}</li> })}
                </ul>
                <div className="rounded-lg bg-slate-50 p-3 text-xs text-slate-600" data-testid="ai-usage">
                  <p>Questions today: <strong>{s.usage_today.requests}</strong> / {s.limits.daily_requests}</p>
                  <p>AI tokens today: <strong>{formatNumber(s.usage_today.tokens)}</strong> / {formatNumber(s.limits.daily_tokens)}</p>
                  <p>Per question: ≤ {s.limits.llm_calls_per_question} model calls, ≤ {formatNumber(s.limits.tokens_per_question)} tokens, {s.limits.timeout_seconds}s</p>
                  {s.mode === 'llm' && s.usage_today.tokens >= s.limits.daily_tokens && <p className="mt-1 font-medium text-amber-700" data-testid="ai-token-budget-used">Today's AI token budget is used up, so answers use built-in analysis until tomorrow.</p>}
                </div>
              </div>
            )}
          </Card>
          <Card title="Recent questions">
            {history.data?.length ? (
              <ul className="space-y-2 text-sm">
                {history.data.map((h) => (
                  <li key={h.id}>
                    <button onClick={() => open(h.id)} className="text-left text-brand-700 hover:underline">{h.question}</button>
                    <p className="text-xs text-slate-500">{formatDateTime(h.created_at)} · {isUnified(h.agents) ? agentInfo('assistant').label : h.agents.map((a) => agentInfo(a).label.split(' ')[0]).join(' + ')} · {(MODE[h.mode] ?? [h.mode])[0]}</p>
                  </li>
                ))}
              </ul>
            ) : <p className="text-sm text-slate-500">No questions yet.</p>}
          </Card>
        </div>
      </div>
    </>
  )
}
