# AI-Powered Fashion Retail Management System — Development Roadmap

Status: **Revision 2 — draft for review**. Implementation begins with Phase 0 after approval of
[ARCHITECTURE.md](ARCHITECTURE.md) and its proposed defaults R1–R24.

## Working rules (all phases)

* Work only on `claude/great-cori-utczv2`; never push to `main`; README.md and history preserved.
* Every phase ends with: all tests green, lint/type checks clean, a commit pushed, and
  [CHECKLIST.md](CHECKLIST.md) updated (test counts, coverage, known issues, screenshots checked).
* An item is **done** only when implemented, covered by automated tests, and verified in a running build.
* Backend features come with their API tests; frontend screens follow once their API is tested.
* The architecture document is updated in the same commit whenever a design decision changes.

---

## Phase overview and dependencies

```
P0 Foundation
 └─ P1 Core platform (auth, RBAC + location scope, audit, settings, sequences, approval engine)
     └─ P2 Organisation, tax & catalogue (backend)
         ├─ P3 Frontend foundation + admin & catalogue UI
         └─ P4 Inventory engine (+ UI)
             ├─ P5 Purchasing, suppliers & replenishment (+ UI)
             └─ P6 Customers, loyalty & promotions (+ UI)
                 └─ P7 POS backend (sessions, pricing/tax, checkout, returns, reconciliation)
                     └─ P8 POS frontend
                         └─ P9 Analytics (facts, reports, dashboards) + seed dataset
                             └─ P10 AI foundation (provider, tool gateway, deterministic models, tracing)
                                 └─ P11 Multi-agent orchestration + approval execution
                                     └─ P12 AI assistant & approvals UI
                                         └─ P13 Hardening, PostgreSQL proof, E2E, Docker, docs
```

| Phase | Depends on | Milestone |
|---|---|---|
| P0 Foundation | — | M1 |
| P1 Core platform | P0 | M1 |
| P2 Organisation, tax & catalogue | P1 | M1 |
| P3 Frontend foundation & catalogue UI | P1, P2 | M1 |
| P4 Inventory engine | P2 (P3 for UI) | M2 |
| P5 Purchasing & replenishment | P4 | M2 |
| P6 Customers, loyalty & promotions | P2, P4 | M2 |
| P7 POS backend | P4, P6, P2 (tax) | M3 |
| P8 POS frontend | P3, P7 | M3 |
| P9 Analytics & seed data | P5, P7 | M4 |
| P10 AI foundation | P9 (queries), P1 (approvals) | M5 |
| P11 Multi-agent orchestration | P10 | M5 |
| P12 AI assistant & approvals UI | P3, P11 | M5 |
| P13 Hardening & delivery | all | M6 |

---

## P0 — Foundation
**Deliverables:** `backend/` uv project pinned to Python 3.13.5 with FastAPI app factory, settings,
logging, health endpoint, Ruff, mypy, pytest; `frontend/` Vite + React + Tailwind v4 skeleton with
ESLint, Prettier, Vitest, Playwright config; root `.gitignore`, `.editorconfig`; GitHub Actions CI;
README "Development setup" section (appended).
**Completion criteria:** health test passes; frontend builds and its smoke test passes; CI workflow valid; `python --version` in the venv reports 3.13.5.

## P1 — Core platform
**Deliverables:** SQLAlchemy base, naming conventions, SQLite pragmas, Alembic (batch mode);
error model, request ID, security headers, rate limiting; users with six roles and location assignments;
Argon2 passwords and POS PIN; JWT access + rotating refresh tokens with reuse detection; lockout;
permission matrix + location-scope dependencies; audit service; app settings; document sequences
(per location/type/FY); **generic approval engine** (requests, rules, four-eyes, executor registry, expiry);
`create-admin` CLI.
**Completion criteria:** auth flows, role × endpoint matrix, location scoping, sequence gap-free allocation and approval lifecycle tested; migrations apply on empty SQLite DB.

## P2 — Organisation, tax and catalogue (backend)
**Deliverables:** locations (stores/warehouses), registers, payment methods; HSN codes and GST slabs with
effective dates and `tax/preview`; brands, category tree, collections, size scales/sizes, colours, UoM;
styles with MRP/price rules; variant matrix generation; SKU and EAN-13 generation/validation; barcode lookup;
image upload with thumbnails; price changes (scheduled/applied); CSV import/export; label data endpoint.
**Completion criteria:** CRUD/validation/permission tests for all entities; tax slab boundary tests;
matrix generation idempotent; SKU/barcode uniqueness and check digits tested; price ≤ MRP enforced.

## P3 — Frontend foundation and catalogue UI
**Deliverables:** back-office layout, theme, navigation, location switcher; UI kit incl. DataTable,
SizeColourMatrix, MoneyInput; API client with refresh; login, protected routes, role gating; admin screens
(users, locations, registers, tax, payment methods, settings); catalogue screens (brands, categories,
collections, attributes, styles with matrix editor and images, price changes, barcode labels).
**Completion criteria:** component tests for UI kit, auth, forms and matrix editor; screens verified
against the running backend (screenshots checked).

## P4 — Inventory engine
**Deliverables:** `InventoryService` single write path; stock levels; movement ledger; weighted-average
cost; FIFO age layers; opening-balance import; adjustments with approval threshold; stock counts (blind,
scanner entry, snapshot + delta, review, post); transfers (dispatch/in-transit/receive/discrepancy);
min/max settings; low stock, ageing, dead stock, broken size runs; reconciliation endpoint + nightly job;
inventory UI (stock matrix by store, movements, adjustments, counts, transfers, ageing, low stock).
**Completion criteria:** engine coverage ≥ 95%; negative-stock prevention, rollback and concurrency tests;
property-style randomised sequences keep all inventory invariants; UI flows component-tested and checked.

## P5 — Purchasing, suppliers and replenishment
**Deliverables:** suppliers and supplier items; purchase orders (matrix entry, GST, approval by value,
lifecycle); goods receipts (partial, rejected quantities, WAC update); supplier performance metrics;
deterministic replenishment suggestions (R17) and "create draft POs"; UI for all of the above.
**Completion criteria:** PO/GRN lifecycle tests incl. partial and over-receipt rules; WAC verified against
hand-computed fixtures; performance metrics tested; UI checked.

## P6 — Customers, loyalty and promotions
**Deliverables:** customers (mobile identity), history endpoints; loyalty ledger (earn/redeem/reverse/expire/adjust),
tiers, expiry job; credit notes; RFM segmentation job; promotion engine (all R10 types, scopes, locations,
priority, stacking rules, coupons, usage limits); promotion management UI; customer UI.
**Completion criteria:** promotion engine coverage ≥ 95% with table-driven cases; loyalty ledger
reconciliation tests; segmentation on fixed dataset matches expected segments.

## P7 — POS backend
**Deliverables:** register sessions (open/float, cash movements, X/Z reports, close with denominations,
variance approval); stateless cart pricing (`/pos/cart/price`); checkout with idempotency, split payments,
loyalty and credit notes; GST-inclusive tax engine with round-off; invoice numbering; receipt and A4
invoice data; park/recall; void with approval; returns quote/complete; exchanges; refunds; optional
payment-gateway adapter interface (null implementation); daily reconciliation.
**Completion criteria:** end-to-end service tests for sale → return → exchange → close → reconcile;
tax totals match hand-calculated invoices; duplicate submission creates one sale; concurrency test for the
last unit; payments = totals invariant.

## P8 — POS frontend
**Deliverables:** POS layout; PIN login; register open/close with denomination counter; scanner-aware
search; style size × colour picker with store stock; cart, discounts and overrides; customer panel; payment
screen with split tender, change and UPI QR; receipt/invoice printing; park/recall; returns and exchanges;
X/Z reports; keyboard shortcuts.
**Completion criteria:** component tests for cart, payment and returns; Playwright flow: open register →
scan → promotion → split payment → print → return → close; usable at 1024×768.

## P9 — Analytics and seed dataset
**Deliverables:** `sales_daily_facts` maintenance and rebuild; nightly inventory snapshots; analytics
endpoints (AN-01…AN-10) with CSV; dashboard summary and charts; analytics UI with Recharts; realistic demo
seed (3 stores + 1 warehouse, ~10 brands, ~300 styles / ~4,000 variants, 12 months of seasonal sales,
customers, promotions, returns, a few planted anomalies for the audit agent).
**Completion criteria:** report figures equal hand-computed fixtures and raw-data recomputation; facts
rebuild equals incremental facts; dashboard renders with seed data within performance targets.

## P10 — AI foundation
**Deliverables:** LLM provider factory (anthropic/openai/google/ollama/none), health check, fallback and
circuit breaker; `ToolGateway` with allowlists, RBAC ∩ location scope, read-only session, limits, PII masking;
tool registry and all read-only tools; deterministic analytics (forecasting with backtest selection, size curve,
reorder, allocation, RFM, markdown candidates, anomaly scoring); trace persistence (`agent_runs/steps`);
recommendation storage; token budgets.
**Completion criteria:** each tool tested for permissions and output schema; read-only session rejects
writes; import-linter forbids write-service imports from `app.ai`; forecasting/anomaly functions validated
on synthetic data with known patterns.

## P11 — Multi-agent orchestration and approval execution
**Deliverables:** shared state; supervisor planning with structured output; seven specialist agents
(prompts, tool sets, output schemas); parallel delegation (Send) and review loop; clarification interrupts;
checkpointer-backed conversations; synthesis; timeouts and partial results; deterministic mode;
SSE event stream; recommendation → approval request; action executors for every proposed action type
(draft PO, draft transfer, price change, promotion, stock count, min/max, investigation) with re-validation;
scheduled insight runs.
**Completion criteria:** graph tests with scripted fake models for all agents and collaboration paths;
failure-mode tests (timeout, invalid output, provider down, budget); safety tests (no mutation before
approval, unauthorised data refused, injection fixtures); approved recommendations execute through services
with audit, stale ones fail safely.

## P12 — AI assistant and approvals UI
**Deliverables:** AI assistant page (conversations, chat, streaming agent timeline, answer panel with
metrics/charts, reasoning summary, per-agent tabs), recommendation cards and list, approvals inbox and detail
(evidence, payload preview/diff, approve/reject with edits), AI admin page (provider status, budgets,
schedules), AI trace viewer, AI insights dashboard card.
**Completion criteria:** component tests with SSE fixtures; Playwright flow with fake LLM: ask → see agents
run → request approval → approve → draft PO created; deterministic-mode banner verified.

## P13 — Hardening and delivery
**Deliverables:** full Playwright suite incl. role restrictions; backend suite on PostgreSQL in CI;
security review (OWASP checklist, AI threat model, `pip-audit`, `npm audit`); performance tests on seed
data; accessibility (axe) fixes; Dockerfile and docker-compose (app + PostgreSQL); README with features,
setup, configuration (incl. LLM provider), operations, testing; final progress report.
**Completion criteria:** all CI jobs green on SQLite and PostgreSQL; no high-severity audit findings;
performance targets (ARCHITECTURE N-03) met; documentation complete.

---

## Milestones

| Milestone | Phases | Outcome |
|---|---|---|
| **M1 — Platform & catalogue** | P0–P3 | Secure platform, approval engine, GST setup, full fashion catalogue with size × colour matrix in the UI |
| **M2 — Retail operations** | P4–P6 | Multi-location inventory, counts, transfers, purchasing, replenishment, customers, loyalty, promotions |
| **M3 — POS live** | P7–P8 | Working GST billing POS with returns, exchanges, cash management and reconciliation |
| **M4 — Analytics** | P9 | Retail analytics and dashboards on a realistic dataset |
| **M5 — AI platform** | P10–P12 | Supervisor + 7 agents, approvals, assistant UI |
| **M6 — Release candidate** | P13 | Hardened, PostgreSQL-proven, containerised, documented |

## Risks to the schedule

The risk register is in ARCHITECTURE §15. Schedule-specific mitigations: POS and tax engines are built
test-first; AI work starts only after analytics queries exist so agents use proven figures; real-LLM
evaluation is optional and outside CI (network/key dependent); out-of-scope items (R24) go to a v2 backlog.
