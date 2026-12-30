import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { mockApi, renderApp, USERS } from '../test/utils.jsx'
import { agentInfo } from './Assistant.jsx'

afterEach(() => {
  vi.restoreAllMocks()
  sessionStorage.clear()
})

const LIMITS = { daily_requests: 30, daily_tokens: 20000, tokens_per_question: 6000, llm_calls_per_question: 6, tool_calls_per_agent: 4, timeout_seconds: 30, max_question_chars: 500 }
const status = (engine) => ({
  provider: 'none', model: null, mode: 'deterministic', note: '', engine,
  agents: engine === 'unified' ? { assistant: 'Trendz AI Assistant' } : {},
  tools: {}, limits: LIMITS, usage_today: { requests: 0, tokens: 0 },
})
const run = (agents, results, extra = {}) => ({
  id: 21, question: 'What should I reorder?', mode: 'deterministic', agents, status: 'ok',
  input_tokens: 0, output_tokens: 0, latency_ms: 9, created_at: '2026-12-30T06:00:00Z',
  trace: [{ step: 'assistant_plan', mode: 'deterministic', agents: ['inventory', 'sales', 'replenishment'], ms: 1 },
    { step: 'assistant', capability: 'inventory', tool: 'stock_summary', args: {}, status: 'ok', ms: 2 }],
  answer: {
    answer: '2 of 8 variants need ordering.', agents_used: agents, route_reason: 'Replenishment question',
    key_figures: {}, findings: [], recommendations: [], reasoning_summary: 'Calculated.', mode: 'deterministic',
    limitations: [], agent_results: results, ...extra,
  },
})
const RESULTS = ['inventory', 'sales', 'replenishment'].map((agent) => ({
  agent, summary: `${agent} summary`, key_figures: {}, findings: [], recommendations: [], data: {},
}))

beforeAll(() => import('./Assistant.jsx'), 30_000)

describe('AI assistant page with the unified engine', () => {
  it('shows one Trendz AI Assistant badge, its plan and its data grouped by capability', async () => {
    const user = userEvent.setup()
    mockApi({
      'GET /auth/me': [200, USERS.manager], 'GET /ai/status': [200, status('unified')], 'GET /ai/runs': [200, []],
      'POST /ai/ask': [200, run(['assistant'], RESULTS)],
    })
    renderApp('/assistant', { as: 'manager' })
    expect(await screen.findByText('One assistant')).toBeInTheDocument()
    expect(within(screen.getByRole('list', { name: 'Agents' })).getAllByRole('listitem').map((li) => li.textContent))
      .toEqual(['Trendz AI Assistant'])
    expect(screen.getByText(/The Trendz AI Assistant answers from live store data/)).toBeInTheDocument()
    await user.type(screen.getByLabelText('Your question'), 'What should I reorder?')
    await user.click(screen.getByRole('button', { name: 'Ask' }))
    const handled = await screen.findByTestId('ai-handled-by')
    expect(within(handled).getByText('Trendz AI Assistant')).toBeInTheDocument()
    for (const old of ['Retail Supervisor Agent', 'Inventory Intelligence Agent', 'Stock Replenishment Agent']) {
      expect(within(handled).queryByText(old)).not.toBeInTheDocument()
    }
    await user.click(screen.getByRole('button', { name: /how this answer was produced/i }))
    expect(screen.getByText('Plan:')).toBeInTheDocument()
    expect(screen.queryByText('Supervisor routing:')).not.toBeInTheDocument()
    for (const label of ['Inventory data', 'Sales data', 'Stock replenishment data']) {
      expect(screen.getByText(label)).toBeInTheDocument()
    }
  })

  it('keeps the four-agent display for the legacy engine and for older saved runs', async () => {
    const user = userEvent.setup()
    mockApi({
      'GET /auth/me': [200, USERS.manager], 'GET /ai/status': [200, status('legacy')],
      'GET /ai/runs': [200, [{ id: 21, question: 'Old question', mode: 'deterministic', agents: ['inventory', 'sales'], status: 'ok', created_at: '2026-12-30T06:00:00Z' }]],
      'GET /ai/runs/21': [200, run(['inventory', 'sales'], RESULTS.slice(0, 2), { route_reason: 'Overview' })],
    })
    renderApp('/assistant', { as: 'manager' })
    expect(await screen.findByText('4 agents')).toBeInTheDocument()
    expect(screen.getByText(/Inventory \+ Sales/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Old question' }))
    const handled = await screen.findByTestId('ai-handled-by')
    expect(within(handled).getByText('Retail Supervisor Agent')).toBeInTheDocument()
    expect(within(handled).getByText('Sales Intelligence Agent')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /how this answer was produced/i }))
    expect(screen.getByText('Supervisor routing:')).toBeInTheDocument()
    expect(screen.getByText('Inventory Intelligence Agent', { selector: 'p' })).toBeInTheDocument()
  })

  it('never crashes on an unknown or historical agent name', async () => {
    expect(agentInfo('forecasting')).toMatchObject({ label: 'forecasting', color: 'slate' })
    expect(agentInfo(undefined).label).toBe('Unknown agent')
    const user = userEvent.setup()
    const odd = [{ agent: 'forecasting', summary: 'Old agent output', key_figures: {}, findings: [], recommendations: [], data: {} }]
    mockApi({
      'GET /auth/me': [200, USERS.manager], 'GET /ai/status': [200, status(undefined)],
      'GET /ai/runs': [200, [{ id: 21, question: 'Very old question', mode: 'llm', agents: ['forecasting'], status: 'ok', created_at: '2026-12-30T06:00:00Z' }]],
      'GET /ai/runs/21': [200, run(['forecasting'], odd)],
    })
    renderApp('/assistant', { as: 'manager' })
    await user.click(await screen.findByRole('button', { name: 'Very old question' }))
    const handled = await screen.findByTestId('ai-handled-by')
    expect(within(handled).getByText('forecasting')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /how this answer was produced/i }))
    expect(screen.getByText('Old agent output')).toBeInTheDocument()
  })
  it('says when the daily AI token budget is used up, so the model badge is not misleading', async () => {
    const llm = { ...status('unified'), provider: 'ollama', model: 'llama3.2:3b', mode: 'llm' }
    mockApi({ 'GET /auth/me': [200, USERS.manager], 'GET /ai/runs': [200, []],
      'GET /ai/status': [200, { ...llm, usage_today: { requests: 3, tokens: 20000 } }] })
    renderApp('/assistant', { as: 'manager' })
    expect(await screen.findByTestId('ai-token-budget-used')).toHaveTextContent("Today's AI token budget is used up")
  })

  it('shows no budget notice while tokens remain', async () => {
    const llm = { ...status('unified'), provider: 'ollama', model: 'llama3.2:3b', mode: 'llm' }
    mockApi({ 'GET /auth/me': [200, USERS.manager], 'GET /ai/runs': [200, []],
      'GET /ai/status': [200, { ...llm, usage_today: { requests: 3, tokens: 19999 } }] })
    renderApp('/assistant', { as: 'manager' })
    expect(await screen.findByTestId('ai-usage')).toBeInTheDocument()
    expect(screen.queryByTestId('ai-token-budget-used')).toBeNull()
  })
})
