# Roadmap — basic scope (revision 3)

Five phases, executed in order without stopping for approval between phases. Each phase ends with
targeted tests green, CHECKLIST.md updated with real results, and a commit pushed to
`claude/great-cori-utczv2` (never `main`).

| Phase | Depends on | Deliverables | Done when |
|---|---|---|---|
| **P1 Foundation & dashboard** | — | Backend project (Python 3.13.5, FastAPI, SQLAlchemy, Alembic), config, DB, all models + initial migration, auth (login, roles), users, settings, audit service, dashboard endpoint, seed script; frontend (Vite, React, Tailwind, router, auth, layout, login, dashboard, users, settings) | Auth/role/dashboard tests pass; app runs and dashboard renders with seed data |
| **P2 Products & inventory** | P1 | Brands, categories, products, variant generator, SKU/EAN-13 barcodes, variant search/barcode lookup, inventory service (stock-in/out/adjust, movements, low stock, avg cost), suppliers, purchases; frontend pages for all + barcode labels | Inventory invariant, avg-cost, negative-stock and validation tests pass; pages work against API |
| **P3 POS & sales** | P2 | Pricing/GST/discount engine, quote, idempotent checkout with split payments, invoice numbering, customers, sales history, invoice print, returns, reports (daily sales, inventory, low stock, CSV); POS and related pages | Tax/rounding, checkout, idempotency, returns and report tests pass; POS sale + return work in browser |
| **P4 Multi-agent AI** | P3 | LLM provider factory (none/local Ollama; no paid providers), read-only tools, supervisor + inventory + sales agents in LangGraph, structured outputs, deterministic fallback, usage limits, `ai_runs` trace; AI Assistant page | Fake-LLM graph tests (routing, outputs, fallback, limits, read-only) pass; deterministic answers work in UI |
| **P5 Testing & delivery** | P4 | Full pytest run with coverage, Playwright end-to-end suite, GitHub Actions workflow, README setup/usage section, final checklist report | All suites green; README lets a new user install, seed and run the app |

## Stock replenishment extension (approved 2026-12-15; each phase needs owner approval)

| Phase | Depends on | Deliverables | Done when |
|---|---|---|---|
| **R1 Foundation & purchasing** | P5 | Migration `c12437583bba`; versioned supplier prices + festival calendar; supplier lead time + order charge; store state; planning settings; PO lifecycle with self-approval audit, partial receiving, delivery-reference idempotency | Backend tests for all of these + migration round trip pass; existing suites unchanged and green |
| **R2 Calculations** ✅ | R1 | Point-in-time queries, frozen spike classification, rates, seasonality, trend, supplier comparison, saved plans, backtesting | Hand-calculated fixtures and leakage tests pass |
| **R3 Fourth agent** ✅ | R2 | Stock Replenishment Agent in LangGraph, read-only tools, structured output, deterministic fallback | Fake-LLM orchestration tests pass |
| **R4 Frontend** ✅ | R3 | Inventory → Replenishment page (plans, calendar, settings, supplier comparison), Purchase Orders tab, supplier prices, store state | Vitest + Playwright pass |
| **R5 Delivery** ✅ | R4 | Optional 400-day simulated demo, docs, full regression, CI | All suites green in CI |
