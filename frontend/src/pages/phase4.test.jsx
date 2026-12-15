import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { mockApi, renderApp, USERS } from '../test/utils.jsx'
import { humanize } from './Assistant.jsx'

afterEach(() => {
  vi.restoreAllMocks()
  sessionStorage.clear()
})

const STATUS = {
  provider: 'none', model: null, mode: 'deterministic', note: '',
  agents: {}, tools: { inventory: ['low_stock_items'], sales: ['sales_summary'] },
  limits: { daily_requests: 30, daily_tokens: 20000, tokens_per_question: 6000, llm_calls_per_question: 6, tool_calls_per_agent: 4, timeout_seconds: 30, max_question_chars: 500 },
  usage_today: { requests: 2, tokens: 0 },
}
const RUN = {
  id: 9, question: 'Which items are low on stock?', mode: 'deterministic', agents: ['inventory'], status: 'ok',
  input_tokens: 0, output_tokens: 0, latency_ms: 12, created_at: '2026-12-14T06:00:00Z',
  trace: [
    { step: 'supervisor', mode: 'deterministic', agents: ['inventory'], ms: 0 },
    { step: 'inventory_agent', tool: 'low_stock_items', args: { limit: 10 }, status: 'ok', ms: 3 },
  ],
  answer: {
    answer: 'Stock is worth ₹5,15,670 at cost. 17 variants are at or below their reorder level.',
    agents_used: ['inventory'], route_reason: 'Stock question (mentions low)',
    key_figures: { 'Low-stock variants': '17' }, findings: ['TSH100-BLA-M: 5 left'],
    recommendations: ['Raise a purchase for the 17 low-stock variants.'],
    reasoning_summary: 'The supervisor sent this to the inventory agent(s).', mode: 'deterministic',
    limitations: [],
    agent_results: [{ agent: 'inventory', summary: 'Stock is worth…', key_figures: {}, findings: [], recommendations: [],
      data: { low_stock_items: { total_low: 17, items: [{ sku: 'TSH100-BLA-M', product: 'Classic Crew T-Shirt', stock: '5' }] } } }],
  },
}

// Assistant is lazy-loaded. Loading its code on first use can take over a second on a slower machine
// (e.g. Windows with antivirus scanning), longer than findBy's default wait, so load it up front.
beforeAll(() => import('./Assistant.jsx'), 30_000)

describe('AI assistant page', () => {
  it('asks a question and shows the handling agents, figures, advice and supporting data', async () => {
    const user = userEvent.setup()
    const calls = mockApi({
      'GET /auth/me': [200, USERS.manager], 'GET /ai/status': [200, STATUS], 'GET /ai/runs': [200, []],
      'POST /ai/ask': [200, RUN],
    })
    renderApp('/assistant', { as: 'manager' })
    expect(await screen.findByText('Built-in analysis (no AI model)')).toBeInTheDocument()
    expect(screen.getByTestId('ai-usage')).toHaveTextContent('Questions today: 2 / 30')
    await user.type(screen.getByLabelText('Your question'), 'Which items are low on stock?')
    await user.click(screen.getByRole('button', { name: 'Ask' }))
    expect(await screen.findByTestId('ai-answer')).toHaveTextContent('17 variants are at or below')
    const handled = screen.getByTestId('ai-handled-by')
    expect(within(handled).getByText('Retail Supervisor Agent')).toBeInTheDocument()
    expect(within(handled).getByText('Inventory Intelligence Agent')).toBeInTheDocument()
    expect(within(handled).queryByText('Sales Intelligence Agent')).not.toBeInTheDocument()
    expect(screen.getByTestId('ai-figure-Low-stock variants')).toHaveTextContent('17')
    expect(screen.getByText(/Advice only/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /how this answer was produced/i }))
    expect(screen.getByRole('list', { name: 'Execution trace' })).toHaveTextContent('low_stock_items(limit=10)')
    expect(screen.getByRole('table')).toHaveTextContent('TSH100-BLA-M')
    expect(calls.find((c) => c.method === 'POST').body).toEqual({ question: 'Which items are low on stock?' })
  })

  it('shows an answer from the Stock Replenishment Agent (R3) without breaking the page', async () => {
    const user = userEvent.setup()
    const agents = ['inventory', 'sales', 'replenishment']
    const repl = {
      ...RUN, agents, question: 'What should I restock?',
      answer: {
        ...RUN.answer, agents_used: agents, answer: '27 of 73 variants need ordering.',
        key_figures: { 'Items to order': '27' },
        agent_results: [...RUN.answer.agent_results,
          { agent: 'replenishment', summary: '27 of 73 variants need ordering.', key_figures: { 'Items to order': '27' },
            findings: [], recommendations: [], data: {} }],
      },
    }
    mockApi({
      'GET /auth/me': [200, USERS.manager], 'GET /ai/status': [200, STATUS], 'GET /ai/runs': [200, []],
      'POST /ai/ask': [200, repl],
    })
    renderApp('/assistant', { as: 'manager' })
    await user.type(await screen.findByLabelText('Your question'), 'What should I restock?')
    await user.click(screen.getByRole('button', { name: 'Ask' }))
    expect(await screen.findByTestId('ai-answer')).toHaveTextContent('27 of 73 variants need ordering')
    expect(within(screen.getByTestId('ai-handled-by')).getByText('Stock Replenishment Agent')).toBeInTheDocument()
    expect(screen.getByTestId('ai-figure-Items to order')).toHaveTextContent('27')
  })

  it('shows usage-limit errors and fallback notes', async () => {
    const user = userEvent.setup()
    let n = 0
    mockApi({
      'GET /auth/me': [200, USERS.manager], 'GET /ai/status': [200, STATUS], 'GET /ai/runs': [200, []],
      'POST /ai/ask': () => (++n === 1
        ? [429, { detail: { code: 'ai_limit', message: 'Daily limit of 30 AI questions reached; try again tomorrow' } }]
        : [200, { ...RUN, mode: 'fallback', answer: { ...RUN.answer, mode: 'fallback', limitations: ['The AI provider timed out; built-in analysis used.'] } }]),
    })
    renderApp('/assistant', { as: 'manager' })
    await user.click(await screen.findByRole('button', { name: 'What were the best sellers this week?' }))
    expect(await screen.findByText(/Daily limit of 30/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'What were the best sellers this week?' }))
    expect(await screen.findByText('AI model + built-in fallback')).toBeInTheDocument()
    expect(screen.getByRole('note')).toHaveTextContent('timed out')
  })

  it('opens a past run from history', async () => {
    const user = userEvent.setup()
    mockApi({
      'GET /auth/me': [200, USERS.admin], 'GET /ai/status': [200, STATUS],
      'GET /ai/runs': [200, [{ ...RUN, question: 'Stock check for Diwali', answer: undefined, trace: undefined }]],
      'GET /ai/runs/9': [200, { ...RUN, question: 'Stock check for Diwali' }],
    })
    renderApp('/assistant', { as: 'admin' })
    await user.click(await screen.findByRole('button', { name: 'Stock check for Diwali' }))
    await waitFor(() => expect(screen.getByTestId('ai-question')).toHaveTextContent('Stock check for Diwali'))
  })

  it('is hidden from cashiers', async () => {
    mockApi({ 'GET /auth/me': [200, USERS.cashier], 'GET /pos/store': [200, { store_name: 'S', upi_id: '', cashier_max_discount_pct: '10.00' }] })
    renderApp('/assistant', { as: 'cashier' })
    expect(await screen.findByRole('heading', { name: 'POS billing' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'AI assistant' })).not.toBeInTheDocument()
  })

  it('humanizes keys', () => {
    expect(humanize('total_low')).toBe('Total low')
  })
})
