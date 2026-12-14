# Checklist & Progress (basic scope, revision 3)

Legend: `[x]` done and tested · `[~]` in progress · `[ ]` not started

## Handoff (update at the end of every session)

- **State:** P1–P4 complete. Next: P5 testing & delivery (awaiting go-ahead).
- **Next task:** P5 — full suites + coverage, GitHub Actions CI, README setup/usage (link `docs/OLLAMA_WINDOWS.md` for the optional local model), final report.
- **P4 entry points:** `backend/app/ai/` (`tools.py` read-only tools, `graph.py` LangGraph workflow, `llm.py` provider + budget, `service.py` limits + `ai_runs`), `api/ai.py`; frontend `pages/Assistant.jsx`.
- **P3 entry points:** `services/pos.py` (quote/checkout/returns/exchange), `api/pos.py`, `api/reports.py`; frontend `lib/pos.js`, `pages/POS.jsx`, `Sales.jsx`, `Invoice.jsx`, `Customers.jsx`, `Reports.jsx`.
- **Frontend:** `cd frontend && npm install && npm run dev` (proxies `/api` to :8000); tests `npm test`, `npm run e2e`.
- **Run:** `cd backend && uv run python -m app.seed --demo && uv run uvicorn app.main:app` (docs at `/api/docs`).
- **Tests:** `cd backend && uv run pytest`.
- **Key paths:** `CLAUDE.md`, `docs/`, `backend/`, `frontend/`.

## Progress log

| Date | Phase | Summary | Tests | Commit |
|---|---|---|---|---|
| 2026-12-14 | Setup | Repo access verified, README | n/a | `c6dab54` |
| 2026-12-14 | Planning | Revisions 1–2 (superseded) | n/a | `ce2cf0d`, `7a01e10` |
| 2026-12-14 | Planning | Revision 3: basic single-store scope, 3 agents, 5 phases | n/a | `8979a12` |
| 2026-12-14 | P1 backend | Core, models, migration, auth, users, settings, audit, dashboard, seed | 53 passed, 0 failed, 0 skipped; coverage 96%; ruff clean | `0d3e331` |
| 2026-12-14 | P1 frontend | React/Vite/Tailwind shell, login, protected + role routes, dashboard (Recharts), users, settings, profile | Vitest 26 passed; Playwright 8 passed (real API, desktop + mobile); build OK | `71d7156` |
| 2026-12-14 | P2 | Brands, categories, products, variants (SKU + EAN-13), search/barcode lookup, stock in/out/adjust, ledger, WAC, low stock, suppliers, purchases; 9 new pages | pytest 77 passed (97% cov); Vitest 40 passed; Playwright 10 passed | `fb06432` |
| 2026-12-14 | P3 | Server-side quote (GST slabs, line + bill discounts, cashier limit, rounding), idempotent atomic checkout, split cash/UPI/card, invoice numbering, customers, sales history, printable invoice, returns + exchanges, daily/inventory/low-stock reports + CSV; migration `b64eed23dfca` (UPI ID, exchange credit) | pytest 99 passed, 0 failed, 0 skipped (97% cov), ruff clean; Vitest 54 passed; Playwright 12 passed; build OK | `1a327ae` |
| 2026-12-14 | P4 | LangGraph supervisor → inventory/sales agents (parallel) → finalize; 12 read-only tools; Pydantic outputs; deterministic mode (default, no LLM, no cost) + per-step fallback; provider factory (none/anthropic/openai/ollama, optional packages); limits: daily requests/tokens, per-question tokens/LLM calls/tool calls/timeout; `ai_runs` records; AI Assistant page | pytest 122 passed, 0 failed, 0 skipped (97% cov), ruff clean; Vitest 59 passed; Playwright 14 passed; build OK | `4711eae` |
| 2026-12-14 | P4 update | Zero-cost AI: Anthropic/OpenAI removed, `LLM_API_KEY` dropped, Ollama (localhost only, JSON mode, never pulls models) as the only optional provider; `langchain-ollama` added; Windows setup guide | pytest 123 passed (AI 24), ruff clean; Playwright AI spec 2 passed; frontend code unchanged | see git log |

## P1 — Foundation & dashboard
- [x] Backend project (uv, Python 3.13.5), config, DB session, error handling, security headers
- [x] All models + Alembic initial migration (verified: models = migration, clean upgrade, re-run no-op)
- [x] Auth (login, JWT, Argon2, login rate limit), role dependencies, users API, settings API, audit log API
- [x] Dashboard endpoint; seed script (`python -m app.seed [--demo]`, idempotent)
- [x] Shared helpers: GST-inclusive tax split, slab rate, rupee rounding, EAN-13/SKU, FY invoice numbering
- [x] Frontend: Vite + React + Tailwind, router, auth context, responsive layout, login, dashboard, users, settings, profile
- [x] Frontend tests: Vitest + RTL (26) and Playwright integration against real backend (8)
- [x] Tests: auth, role matrix, users, settings, audit, dashboard, migration/seed, helpers (53 passed)

## P2 — Products & inventory
- [x] Brands, categories, products (price ≤ MRP), variant generator, unique SKU + internal EAN-13 (skips used codes)
- [x] Variant search (name/style/SKU/barcode) and barcode/SKU lookup
- [x] Inventory service (single write path): stock-in/out/adjust, ledger, weighted-average cost, whole-unit rule, low stock
- [x] Negative stock blocked by service (409) and DB CHECK; optimistic-lock conflicts return 409
- [x] Suppliers, purchases (atomic: all items or nothing; PUR/FY numbering; updates stock + avg cost)
- [x] Frontend: products list/form/detail, size×colour generator, variant edit, barcode labels (own EAN-13 SVG), brands & categories, stock (in/out/adjust dialogs, low-stock filter), movements, suppliers, purchases (scan to add)
- [x] Tests: backend 24 new (validation, roles, WAC, negative stock, ledger invariant on 60 random ops, atomic purchases); Vitest 14 new; Playwright 2 new flows

## P3 — POS & sales
- [x] Pricing/discount/GST engine, `/pos/quote` — totals always recomputed server-side; client totals rejected (422)
- [x] Checkout: one transaction, idempotency key (replay returns the same bill, 409 for another user), split payments, cash change, `PREFIX/FY/000001` numbering
- [x] UPI: QR shown from store UPI ID is display-only; server refuses UPI payments not confirmed by the cashier
- [x] Customers (CRUD, phone lookup, quick-add at POS, purchase history), sales history + detail, printable GST invoice
- [x] Returns (manager/admin, window, proportional refunds that reconcile to the bill total, stock back at original cost) and exchanges (credit applied to the new bill; balance paid or refunded)
- [x] Reports (daily sales, payment mix, top products, inventory valuation, low stock; CSV)
- [x] Frontend: POS, invoice print, sales, returns/exchanges, customers, reports; cashier home is now POS
- [x] Tests: tax/rounding, discount limits, checkout atomicity, idempotency, payment rules, returns/exchanges, reports, roles; E2E incl. lost-response retry

## P4 — Multi-agent AI
- [x] LLM provider factory + usage limits (provider `none` by default; only local Ollama supported — paid cloud providers removed; no model downloads; loopback URL only)
- [x] Windows guide `docs/OLLAMA_WINDOWS.md` + `backend/.env.example`; fallback verified with Ollama configured but not running
- [x] Read-only tools (6 inventory, 6 sales), per-agent allow-lists, Pydantic-validated args, sessions that refuse any flush
- [x] LangGraph supervisor + Inventory + Sales agents (parallel fan-out), structured outputs, supervisor cross-check (best sellers low on stock)
- [x] Deterministic mode + per-step fallback (provider error, bad output, timeout, budget), `ai_runs` record + trace, `/ai/status|ask|runs`
- [x] Frontend AI Assistant page: handling agents, mode, key figures, findings, advice-only recommendations, notes, trace + supporting data, usage, history (managers/admins only)
- [x] Tests with a scripted fake LLM: routing, outputs, LLM mode, denied/invalid tools, write blocked, fallback, timeout, daily/per-question limits

## P5 — Testing & delivery
- [ ] Full pytest + coverage
- [ ] Playwright end-to-end suite
- [ ] GitHub Actions workflow
- [ ] README setup and usage
- [ ] Final report
