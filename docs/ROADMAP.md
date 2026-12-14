# Inventory Management System — Development Roadmap

Status: **Draft for review**. Implementation starts after the architecture in
[ARCHITECTURE.md](ARCHITECTURE.md) is approved.

Working rules for every phase:

* All work on branch `claude/great-cori-utczv2`. Nothing is pushed to `main`.
* Each phase ends with: tests passing locally, lint clean, a commit pushed, and
  [CHECKLIST.md](CHECKLIST.md) updated with results (test counts, coverage, known issues).
* A feature is "done" only when it is implemented, covered by automated tests, and checked
  in a running build.
* `README.md` is kept and extended (setup and usage sections), never replaced.

---

## Phase 0 — Project foundation
**Goal:** reproducible tooling for both apps and CI.
* `backend/`: uv project pinned to Python 3.13.5, FastAPI app factory, settings, Ruff, mypy, pytest config.
* `frontend/`: Vite + React + Tailwind v4 skeleton, ESLint, Prettier, Vitest, Playwright config.
* Root: `.gitignore`, `.editorconfig`, GitHub Actions CI (backend + frontend jobs).
* **Exit criteria:** `GET /api/v1/health` test passes; frontend builds and a smoke test passes; CI green.

## Phase 1 — Backend core, auth and users
* Database setup (engine, session, SQLite pragmas, naming conventions), Alembic with batch mode.
* Error model and global handlers, request-ID middleware, structured logging, security headers.
* Users, roles, Argon2 hashing, JWT access + rotating refresh tokens, lockout, login rate limit.
* Permission dependencies; audit log service; settings; document number sequences.
* `create-admin` CLI script.
* **Exit criteria:** auth flows and the role matrix covered by tests; migrations apply on an empty DB.

## Phase 2 — Master data
* Categories (hierarchy, cycle prevention), warehouses (default handling), suppliers, customers.
* Products with search/filter/sort/pagination, archive/restore, CSV import (all-or-nothing) and export.
* Shared list/pagination/sort utilities with whitelisted fields.
* **Exit criteria:** CRUD + validation + permission tests for every entity; CSV import error report tested.

## Phase 3 — Inventory engine
* Stock levels and the append-only movement ledger; `InventoryService` as the single write path.
* Weighted-average costing, reservations, negative-stock prevention, optimistic locking.
* Stock adjustments (draft → posted/cancelled) and transfers (draft → completed/cancelled).
* Low-stock query and reconciliation endpoint.
* **Exit criteria:** ≥ 95% coverage on the engine; property-style test of random operation sequences
  keeps the ledger reconciled; rollback-on-failure tests.

## Phase 4 — Purchasing
* Purchase orders with lines, totals, state machine, partial receiving, cancellation rules.
* "Create purchase orders from low stock" (grouped by default supplier).
* **Exit criteria:** full PO lifecycle tests including partial receipts and cost updates.

## Phase 5 — Sales
* Sales orders with lines, confirmation with reservations, partial and full shipping, cancellation.
* **Exit criteria:** lifecycle tests; insufficient stock reported per line; reservations always released correctly.

## Phase 6 — Dashboard, reports and audit API
* Dashboard summary and chart data endpoints (date ranges).
* Reports: valuation, stock on hand, movements, low stock, purchases, sales; JSON and CSV (formula-escaped).
* Audit log listing with filters.
* Demo seed script (realistic categories, ~150 products, suppliers, customers, 3 warehouses, 90 days of history).
* **Exit criteria:** report figures verified against hand-computed fixtures; seed script runs on an empty DB.

## Phase 7 — Frontend foundation
* App shell (sidebar, top bar, breadcrumbs, responsive navigation, light/dark theme).
* UI component library, toasts, dialogs, error boundary, 404 page.
* API client with token refresh, AuthProvider, login page, protected routes, role gating.
* **Exit criteria:** component tests for the UI kit and auth flow; login works against the real backend.

## Phase 8 — Frontend business modules
* Products (list, detail with stock and movements, form, import/export), categories.
* Suppliers, customers, warehouses.
* Inventory: stock levels, movements, adjustments, transfers.
* Purchase orders (including receive goods dialog) and sales orders (confirm/ship).
* Users, settings, audit log, profile.
* **Exit criteria:** form validation and main flows tested with Vitest + MSW; each screen checked in a browser.

## Phase 9 — Dashboard and reports UI
* KPI cards and Recharts charts (stock value by category, movements over time, top movers, order status).
* Report pages with filters, tables, charts and CSV download.
* **Exit criteria:** charts render with seed data; numbers match the API; component tests pass.

## Phase 10 — Hardening and delivery
* Playwright end-to-end suite for critical flows and role restrictions.
* Backend test suite also run against PostgreSQL in CI (migration-portability proof).
* Security review (OWASP checklist, `pip-audit`, `npm audit`), performance check with 50k products.
* Accessibility pass (keyboard navigation, contrast, labels).
* Production Dockerfile (single container serving API + SPA), docker-compose with optional PostgreSQL.
* README: features, setup, configuration, development, testing and deployment.
* **Exit criteria:** all suites green in CI; final progress report.

---

## Milestones

| Milestone | Phases | Result |
|---|---|---|
| M1 — Backend MVP | 0–3 | Secure API with master data and a tested inventory engine |
| M2 — Full backend | 4–6 | Purchasing, sales, dashboard, reports, seed data |
| M3 — Usable application | 7–8 | Complete UI for all business modules |
| M4 — Release candidate | 9–10 | Analytics UI, E2E tests, PostgreSQL proof, Docker, docs |

## Risks and mitigations

| Risk | Mitigation |
|---|---|
| SQLite has no row locking and stores NUMERIC loosely | Serialized writes + optimistic locking; Decimal rounding in services; precision tests; PostgreSQL CI job |
| SQLite ALTER TABLE limits in migrations | Alembic batch mode from the first migration |
| Cost drift from rounding over many receipts | Store 4 dp, round only for display; fixtures compare against exact calculations |
| Frontend/backend permission mismatch | Single permission matrix documented here, tests on both sides |
| Scope growth | Out-of-scope list (ARCHITECTURE §1.4 D8) kept explicit; additions go into a "v2" backlog |
