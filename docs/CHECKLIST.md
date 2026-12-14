# Checklist & Progress (basic scope, revision 3)

Legend: `[x]` done and tested · `[~]` in progress · `[ ]` not started

## Handoff (update at the end of every session)

- **State:** P1 and P2 complete. Next: P3 POS & sales (awaiting go-ahead).
- **Next task:** P3 backend — pricing/discount/GST quote (`services/tax.py` helpers exist), checkout, returns.
- **Reuse in P3:** `services/inventory.apply_movement` (only stock write path), `GET /variants/barcode/{code}`, `VariantPicker` widget.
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
| 2026-12-14 | P2 | Brands, categories, products, variants (SKU + EAN-13), search/barcode lookup, stock in/out/adjust, ledger, WAC, low stock, suppliers, purchases; 9 new pages | pytest 77 passed (97% cov); Vitest 40 passed; Playwright 10 passed | see git log |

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
- [ ] Pricing/discount/GST engine, `/pos/quote`
- [ ] Checkout (idempotent, split payments, invoice numbering)
- [ ] Customers, sales history, invoice, returns
- [ ] Reports (daily sales, inventory, low stock, CSV)
- [ ] Frontend: POS, invoice print, sales, returns, customers, reports
- [ ] Tests: tax/rounding, discount limits, checkout, idempotency, returns, reports

## P4 — Multi-agent AI
- [ ] LLM provider factory + usage limits (paid providers off by default)
- [ ] Read-only tools (inventory, sales)
- [ ] LangGraph supervisor + Inventory + Sales agents, structured outputs
- [ ] Deterministic fallback, `ai_runs` trace, `/ai` API
- [ ] Frontend AI Assistant page
- [ ] Tests with fake LLM: routing, outputs, fallback, limits, read-only

## P5 — Testing & delivery
- [ ] Full pytest + coverage
- [ ] Playwright end-to-end suite
- [ ] GitHub Actions workflow
- [ ] README setup and usage
- [ ] Final report
