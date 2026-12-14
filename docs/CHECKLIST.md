# Development Checklist & Progress Report

Legend: `[x]` done and tested · `[~]` in progress · `[ ]` not started
Phase numbers match [ROADMAP.md](ROADMAP.md); requirement IDs refer to [ARCHITECTURE.md](ARCHITECTURE.md).

## Handoff (keep short; update at the end of every session)

- **State:** planning complete (revision 2); waiting for owner approval of ARCHITECTURE and defaults R1–R24.
- **Next task:** P0 Foundation (first unchecked item below).
- **Open questions:** R6 GST seed rates; R20 LLM provider (a paid API key is not used without permission — see CLAUDE.md).
- **Key paths:** `CLAUDE.md`, `docs/`; `backend/` and `frontend/` not created yet.

## Progress report

| Date | Phase | Summary | Tests |
|---|---|---|---|
| 2026-12-14 | Setup | Repository access verified; README committed and pushed (`c6dab54`) | n/a |
| 2026-12-14 | Planning r1 | Generic inventory architecture, roadmap, checklist (`ce2cf0d`) | n/a |
| 2026-12-14 | Planning r2 | Redesigned as AI-powered fashion retail platform with POS and multi-agent AI; awaiting review | n/a |

## Environment

- [x] Repository read/write and push to `claude/great-cori-utczv2` verified
- [x] Python 3.13.5 installable and installed via `uv` (system default 3.13.18)
- [x] Node.js v22.23.5 / npm 10.9.9
- [x] Chromium + Playwright pre-installed
- [ ] LLM provider key configured (needed only for real-provider evaluation; tests use fake models)

## Planning and approval

- [x] Fashion retail functional requirements (ARCHITECTURE §2)
- [x] System architecture (§4)
- [x] Database schema and relationships (§5)
- [x] Inventory lifecycle (§6) and POS lifecycle (§7)
- [x] Multi-agent architecture, agent tools and permissions (§8)
- [x] Human-in-the-loop approval architecture (§9)
- [x] API structure (§10) and frontend navigation (§11)
- [x] Security, integrity, testing, risks (§12–15)
- [x] Phased roadmap with dependencies and completion criteria
- [ ] Architecture approved by project owner
- [ ] Proposed defaults R1–R24 confirmed (especially GST seed rates R6, returns R11, loyalty R13, LLM provider R20)

## P0 — Foundation
- [ ] Backend uv project pinned to Python 3.13.5, FastAPI app factory, settings, logging, health endpoint
- [ ] Ruff, mypy, pytest configuration
- [ ] Frontend Vite + React + Tailwind v4 skeleton
- [ ] ESLint, Prettier, Vitest, Playwright configuration
- [ ] `.gitignore`, `.editorconfig`, GitHub Actions CI
- [ ] README development-setup section appended

## P1 — Core platform
- [ ] DB base, naming conventions, SQLite pragmas, Alembic batch mode
- [ ] Error model, request ID, security headers, rate limiting
- [ ] Users, six roles, user-location assignments
- [ ] Argon2 passwords, POS PIN, lockout
- [ ] JWT access + rotating refresh tokens with reuse detection
- [ ] Permission matrix + location-scope dependencies, role × endpoint tests
- [ ] Audit log service
- [ ] App settings (company, GST, return policy, loyalty, thresholds, AI)
- [ ] Document sequences per location / type / financial year
- [ ] Approval engine (requests, rules, four-eyes, executor registry, expiry)
- [ ] `create-admin` CLI

## P2 — Organisation, tax and catalogue (backend)
- [ ] Locations (store/warehouse, state code, GSTIN), registers
- [ ] Payment methods
- [ ] HSN codes, GST slabs with effective dates, tax preview
- [ ] Brands, category tree, collections
- [ ] Size scales and sizes, colours, units of measure
- [ ] Styles (MRP/price ≤ MRP, gender, HSN, clearance, returnable)
- [ ] Variant matrix generation, SKU generation, EAN-13 generation/validation, barcode lookup
- [ ] Style images with thumbnails
- [ ] Price changes (scheduled/applied) and markdown history
- [ ] Style/variant CSV import/export; label data endpoint

## P3 — Frontend foundation and catalogue UI
- [ ] Back-office layout, theme, navigation, location switcher
- [ ] UI kit (DataTable, Modal, forms, MoneyInput, SizeColourMatrix, Toasts…)
- [ ] API client with refresh, login, protected routes, role gating
- [ ] Admin: users, locations, registers, tax, payment methods, settings
- [ ] Catalogue: brands, categories, collections, attributes
- [ ] Styles: list, form, matrix editor, images, price history, stock by store
- [ ] Barcode label printing

## P4 — Inventory engine
- [ ] `InventoryService` single write path, stock levels, movement ledger
- [ ] Weighted-average cost
- [ ] FIFO age layers
- [ ] Opening-balance import
- [ ] Adjustments with reasons and approval threshold
- [ ] Stock counts (blind, scanner, snapshot + delta, review, post)
- [ ] Transfers (dispatch, in transit, receive, discrepancy approval)
- [ ] Min/max settings, low stock, broken size runs
- [ ] Inventory ageing and dead stock
- [ ] Reconciliation endpoint and nightly job
- [ ] Property-style invariant tests; concurrency tests
- [ ] Inventory UI (stock matrix, movements, adjustments, counts, transfers, ageing, low stock)

## P5 — Purchasing, suppliers, replenishment
- [ ] Suppliers and supplier items (MOQ, pack size, lead time)
- [ ] Purchase orders (matrix entry, GST, value-based approval, lifecycle)
- [ ] Goods receipts (partial, rejected, WAC update)
- [ ] Supplier performance metrics
- [ ] Replenishment suggestions and draft-PO creation
- [ ] Purchasing UI

## P6 — Customers, loyalty, promotions
- [ ] Customers (mobile identity), purchase/return history
- [ ] Loyalty ledger, tiers, expiry job
- [ ] Credit notes
- [ ] RFM segmentation job
- [ ] Promotion engine (percent, amount, fixed price, BxGy, bill threshold, coupon; scopes, stores, priority, stacking, limits)
- [ ] Customer and promotion UI

## P7 — POS backend
- [ ] Register sessions: open, cash movements, X/Z reports, close, variance approval
- [ ] Cart pricing endpoint (promotions, manual discounts + override, GST slabs, round-off)
- [ ] Checkout: idempotency, split payments, loyalty earn/redeem, credit notes
- [ ] Invoice numbering; receipt and A4 GST invoice data
- [ ] Park/recall; void with approval
- [ ] Returns (quote, policy, approval, refund allocation, restock/damaged)
- [ ] Exchanges
- [ ] Optional payment-gateway adapter interface (null implementation)
- [ ] Daily reconciliation
- [ ] Lifecycle, tax-fixture, idempotency and concurrency tests

## P8 — POS frontend
- [ ] POS layout, PIN login, register open/close with denomination counter
- [ ] Scanner-aware search; size × colour picker with store stock
- [ ] Cart, discounts, overrides, customer panel
- [ ] Payment screen (split tender, change, UPI QR)
- [ ] Receipt (80 mm) and invoice (A4) printing
- [ ] Park/recall; returns and exchanges screens
- [ ] X/Z reports; keyboard shortcuts
- [ ] Component tests and Playwright POS flow

## P9 — Analytics and seed data
- [ ] Sales daily facts (incremental + rebuild); inventory daily snapshots
- [ ] Revenue by period with comparison
- [ ] Sales by store / brand / category / collection / style
- [ ] Size-wise and colour-wise sales, sell-through
- [ ] Best sellers, slow movers, ABC
- [ ] Inventory turnover, days of cover, GMROI
- [ ] Gross margin and profitability
- [ ] Discount and promotion effectiveness
- [ ] Seasonal analysis
- [ ] Staff/cashier and supplier KPIs
- [ ] CSV export; dashboard; analytics UI (Recharts)
- [ ] Realistic seed dataset with planted anomalies

## P10 — AI foundation
- [ ] LLM provider factory (anthropic / openai / google / ollama / none), health check, fallback, circuit breaker
- [ ] Configuration via environment only; no keys in code, DB or logs
- [ ] ToolGateway: allowlists, RBAC ∩ location scope, read-only session, limits, timeouts, PII masking
- [ ] Read-only tools for all seven agents
- [ ] Proposal tools (in-state recommendations only)
- [ ] Forecasting (seasonal naive, Holt-Winters, Croston/TSB, backtest selection)
- [ ] Size curve, reorder, allocation calculators
- [ ] RFM, markdown candidates, anomaly scoring
- [ ] Trace persistence (runs, steps); recommendation storage; token budgets
- [ ] Import-linter rule: `app.ai` cannot import write services

## P11 — Multi-agent orchestration
- [ ] Shared `RetailState`
- [ ] Retail Supervisor (structured plan, delegation, review loop, clarification interrupt)
- [ ] Sales Intelligence Agent
- [ ] Inventory Intelligence Agent
- [ ] Demand Forecasting Agent
- [ ] Replenishment Agent
- [ ] Customer Intelligence Agent
- [ ] Pricing & Promotion Agent
- [ ] Retail Audit & Anomaly Detection Agent
- [ ] Parallel delegation and agent collaboration via shared context
- [ ] Synthesizer with reasoning summary, evidence, assumptions, confidence
- [ ] Checkpointer-backed conversations
- [ ] Timeouts, partial results, structured-output repair, deterministic mode
- [ ] SSE run-event stream
- [ ] Recommendation → approval request; action executors with re-validation
- [ ] Scheduled insight runs
- [ ] Graph, failure-mode and safety test suites (fake models)

## P12 — AI assistant and approvals UI
- [ ] Assistant page: conversations, chat, streaming agent timeline
- [ ] Answer panel: metrics, charts, per-agent tabs, "how this was reached"
- [ ] Recommendation cards and list
- [ ] Approvals inbox and detail (evidence, payload preview, approve/reject with edits)
- [ ] AI admin page (provider status, budgets, schedules) and trace viewer
- [ ] Dashboard AI-insights card; deterministic-mode banner
- [ ] Component tests and Playwright AI approval flow

## P13 — Hardening and delivery
- [ ] Full Playwright suite incl. role restrictions
- [ ] Backend suite on PostgreSQL in CI
- [ ] Security review (OWASP, AI threat model), `pip-audit`, `npm audit`
- [ ] Performance tests against N-03 targets
- [ ] Accessibility (axe) pass
- [ ] Dockerfile and docker-compose (app + PostgreSQL)
- [ ] README: features, setup, configuration, operations, testing
- [ ] Final progress report
