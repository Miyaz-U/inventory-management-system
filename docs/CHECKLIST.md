# Checklist & Progress (basic scope, revision 3)

Legend: `[x]` done and tested · `[~]` in progress · `[ ]` not started

## Handoff (update at the end of every session)

- **State:** planning revision 3 complete; starting P1.
- **Next task:** first unchecked item below.
- **Key paths:** `CLAUDE.md`, `docs/`, `backend/`, `frontend/`.

## Progress log

| Date | Phase | Summary | Tests | Commit |
|---|---|---|---|---|
| 2026-12-14 | Setup | Repo access verified, README | n/a | `c6dab54` |
| 2026-12-14 | Planning | Revisions 1–2 (superseded) | n/a | `ce2cf0d`, `7a01e10` |
| 2026-12-14 | Planning | Revision 3: basic single-store scope, 3 agents, 5 phases | n/a | (this commit) |

## P1 — Foundation & dashboard
- [ ] Backend project (uv, Python 3.13.5), config, DB session, error handling
- [ ] All models + Alembic initial migration
- [ ] Auth (login, JWT, Argon2), role dependencies, users API, settings API, audit service
- [ ] Dashboard endpoint; seed script (admin + demo data)
- [ ] Frontend: Vite + React + Tailwind, router, auth context, layout, login, dashboard, users, settings
- [ ] Tests: auth, roles, dashboard

## P2 — Products & inventory
- [ ] Brands, categories, products, variant generator, SKU + EAN-13 barcode
- [ ] Variant search and barcode lookup
- [ ] Inventory service: stock-in/out/adjust, movements, avg cost, low stock
- [ ] Suppliers, purchases (add stock)
- [ ] Frontend: products, variants, barcode labels, inventory, suppliers, purchases
- [ ] Tests: validation, invariant, avg cost, negative stock, purchases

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
