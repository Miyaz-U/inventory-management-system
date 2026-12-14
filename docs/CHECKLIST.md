# Development Checklist & Progress Report

Legend: `[x]` done and tested · `[~]` in progress · `[ ]` not started

## Progress report

| Date | Phase | Summary | Tests |
|---|---|---|---|
| 2026-12-14 | Setup | Repository access verified; README committed and pushed (`c6dab54`) | n/a |
| 2026-12-14 | Planning | Architecture, roadmap and checklist drafted; awaiting review | n/a |

## Environment

- [x] Repository read/write access and push to `claude/great-cori-utczv2` verified
- [x] Python 3.13.5 available (installed with `uv`; system default is 3.13.18)
- [x] Node.js v22.23.5 / npm 10.9.9 available
- [x] Chromium + Playwright pre-installed for E2E tests

## Planning

- [x] Requirements analysis (ARCHITECTURE §1)
- [x] System architecture (§2)
- [x] Database schema (§3)
- [x] API structure (§4)
- [x] Frontend architecture and navigation (§5)
- [x] Modules and dependencies (§6)
- [x] Integrity, security and testing requirements (§7–9)
- [x] Phased roadmap (ROADMAP.md)
- [ ] Architecture approved by project owner
- [ ] Business decisions D1–D8 confirmed

## Phase 0 — Foundation
- [ ] Backend uv project, Python 3.13.5 pin, FastAPI app factory, health endpoint
- [ ] Ruff, mypy, pytest configuration
- [ ] Frontend Vite + React + Tailwind skeleton
- [ ] ESLint, Prettier, Vitest, Playwright configuration
- [ ] `.gitignore`, `.editorconfig`, GitHub Actions CI

## Phase 1 — Backend core, auth, users
- [ ] Database session, SQLite pragmas, naming conventions, Alembic batch mode
- [ ] Error model, request ID, logging, security headers
- [ ] Users and roles, Argon2, JWT access + rotating refresh tokens
- [ ] Lockout and login rate limit
- [ ] Permission dependencies and role matrix tests
- [ ] Audit log service, settings, document sequences
- [ ] `create-admin` CLI

## Phase 2 — Master data
- [ ] Categories (hierarchy, cycle prevention)
- [ ] Warehouses (default handling)
- [ ] Suppliers
- [ ] Customers
- [ ] Products CRUD, search/filter/sort/pagination, archive/restore
- [ ] Product CSV import/export

## Phase 3 — Inventory engine
- [ ] Stock levels + movement ledger via `InventoryService`
- [ ] Weighted-average cost, reservations, negative-stock prevention
- [ ] Optimistic locking
- [ ] Adjustments
- [ ] Transfers
- [ ] Low-stock query, reconciliation endpoint
- [ ] Property-style reconciliation test

## Phase 4 — Purchasing
- [ ] Purchase orders + lines + totals
- [ ] State machine, partial receiving, cancellation
- [ ] POs from low stock

## Phase 5 — Sales
- [ ] Sales orders + lines + totals
- [ ] Confirm (reserve), ship (partial/full), cancel (release)

## Phase 6 — Dashboard, reports, audit API
- [ ] Dashboard summary and chart endpoints
- [ ] Six reports (JSON + CSV)
- [ ] Audit log listing
- [ ] Demo seed script

## Phase 7 — Frontend foundation
- [ ] App shell, theme, responsive navigation
- [ ] UI component library
- [ ] API client with refresh, AuthProvider, login, protected routes, role gating

## Phase 8 — Frontend modules
- [ ] Products & categories
- [ ] Suppliers, customers, warehouses
- [ ] Stock levels, movements, adjustments, transfers
- [ ] Purchase orders (receive dialog)
- [ ] Sales orders (confirm/ship)
- [ ] Users, settings, audit log, profile

## Phase 9 — Dashboard & reports UI
- [ ] KPI cards and Recharts charts
- [ ] Report pages with filters and CSV export

## Phase 10 — Hardening & delivery
- [ ] Playwright E2E suite
- [ ] Backend tests on PostgreSQL in CI
- [ ] Security review, dependency audits
- [ ] Performance check (50k products)
- [ ] Accessibility pass
- [ ] Dockerfile and docker-compose
- [ ] README setup/usage documentation
