# Fashion Retail Inventory & POS with AI Assistant — Architecture

Status: **Revision 3 (basic scope) — current** · Branch `claude/great-cori-utczv2`
Supersedes revisions 1 (generic inventory) and 2 (enterprise retail platform).

A basic, practical, fully working system for **one fashion store**: products with size/colour
variants, inventory, suppliers and purchases, GST POS billing, sales and returns, customers,
reports, and a three-agent AI assistant that answers questions using backend figures only.

## 1. Scope and decisions

### 1.1 In scope

| Module | What it does |
|---|---|
| Dashboard | Today's sales (net of refunds), bills issued and items sold (counts before returns), stock value, low-stock count; 30-day net-sales chart; top products by net units with net revenue (returns and refunds deducted on their processing date, the same basis as net sales); payment-method mix |
| Products | Brands, categories; products (style) with size × colour variants; SKU + barcode per variant; MRP, selling price, cost, GST rate; barcode label printing |
| Inventory | Single store; stock per variant; stock-in, stock-out (with reason), manual adjustment (set counted quantity); movement history; low-stock list (low stock = stock strictly below the reorder level; equal is not low) |
| Suppliers & purchases | Supplier records; purchase entries (supplier, invoice no., items, cost) that add stock and update average cost |
| POS | Barcode scan / search, size-colour pick, cart, line and bill discounts, GST, payment recording (cash, UPI, card, split), invoice print |
| Sales | Sales history, invoice view/reprint, basic returns (refund to cash/UPI/card, restock) |
| Customers | Name, phone (unique), email; purchase history |
| Reports | Daily sales, inventory valuation, low stock; CSV export |
| AI assistant | Supervisor + Inventory Intelligence + Sales Intelligence agents (LangGraph), read-only, structured answers |
| Platform | Login, 3 roles, validation, transactions, audit log, store settings |

### 1.2 Out of scope

Multiple stores/warehouses, transfers, demand forecasting, loyalty points, promotion engine,
FIFO ageing, approval workflows, payment gateways, e-invoicing, integrations, scheduled AI jobs,
offline POS, Docker/CI infrastructure beyond a simple GitHub Actions test workflow.

### 1.3 Business rules (decided)

| # | Rule |
|---|---|
| B1 | Currency **INR** (₹), en-IN formatting. Time zone Asia/Kolkata. |
| B2 | **One store.** Stock is held on the variant itself. |
| B3 | **Weighted-average cost** per variant, updated on purchases/stock-in with cost. |
| B4 | **Negative stock prohibited** (DB `CHECK` + service validation). |
| B5 | **Decimal quantities** allowed only for units that allow them (`m`); `pcs`, `pair`, `set` are whole numbers. |
| B6 | **Prices include GST.** Selling price ≤ MRP. GST rate per product; if empty, the store's **slab rule** applies (default: 5% when unit price ≤ ₹2,500, else 18% — editable in Settings; verify with your tax advisor). Tax split CGST/SGST 50/50 (intra-state retail). |
| B7 | Discounts: line discount and bill discount (₹ or %). Cashiers are limited to **10%** total discount (setting); managers/admins unlimited up to the price. |
| B8 | Payments: cash (with change), UPI and card (optional reference); split tender allowed; payments must equal the bill total. A UPI QR (from the store UPI ID) is display-only: a UPI payment is recorded only when the cashier confirms receipt. Exchange credit is recorded as method `exchange`. |
| B9 | Invoice number `INV/<FY>/<6 digits>` (e.g. `INV/2627/000123`), sequential per financial year (April–March); total rounded to the rupee with a round-off amount. |
| B10 | Returns: by invoice, quantity ≤ sold − already returned, refund = amount actually paid for those units (incl. bill-discount share); returned items restocked; manager/admin only; within 30 days (setting). |
| B11 | Roles: **admin** (everything), **manager** (everything except users and settings), **cashier** (POS, sales lookup, customers, product lookup). |
| B12 | AI is available to admin and manager; **disabled-cost by default**: `LLM_PROVIDER=none` runs a deterministic mode with no external calls. |

## 2. Architecture

```
React SPA (Vite, Tailwind, Recharts, lucide-react)
   │  JSON over /api/v1  (Bearer token)
FastAPI ── routers → services (rules + transactions) → SQLAlchemy models → SQLite
   └── ai/  LangGraph: supervisor → inventory_agent | sales_agent → final answer
            tools = read-only query functions (same as reports/dashboard)
            LLM provider: none (default) | ollama (local only; no paid cloud providers)
```

* **Dev:** Vite (`:5173`) proxies `/api` to Uvicorn (`:8000`). **Prod/simple run:** FastAPI serves the
  built SPA from `frontend/dist`, so one process runs everything.
* **SQLite** with `foreign_keys=ON`, WAL. SQLAlchemy 2 + Alembic migrations; no SQLite-specific SQL,
  so PostgreSQL remains possible later by changing `DATABASE_URL`.

### 2.1 Stack

| Area | Choice |
|---|---|
| Backend | Python **3.13.5** (uv), FastAPI, SQLAlchemy 2, Pydantic v2 + pydantic-settings, Alembic, PyJWT, pwdlib[argon2] |
| AI | `langgraph`, `langchain-core`, `langchain-ollama` (local Ollama only) |
| Frontend | React, JavaScript, Vite, Tailwind CSS v4, React Router, Recharts, lucide-react, JsBarcode |
| Tests | Pytest (+ fake LLM), Playwright (Chromium) |
| Tooling | Ruff; GitHub Actions workflow running pytest |

### 2.2 Layout

```
backend/
  pyproject.toml  .python-version  alembic.ini  alembic/
  app/
    main.py            app factory, routers, SPA serving
    core/              config, db, security (JWT, hashing), deps (auth/roles), errors
    models.py          all SQLAlchemy models
    schemas/           Pydantic schemas per module
    services/          products, inventory, purchases, pos (pricing/tax), returns, customers, reports, audit
    api/               one router per module
    ai/                state.py, graph.py, agents.py, tools.py, llm.py, fallback.py
    seed.py            demo data + admin user
  tests/
frontend/
  src/ api.js  auth.jsx  App.jsx  components/  pages/
  e2e/  (Playwright)
```

### 2.3 Layering rules

1. Routers validate and authorise, then call one service function.
2. Services own rules and the transaction (`with session.begin()`); they raise domain errors mapped to HTTP.
3. **Only `inventory_service.apply_movement()`** changes `stock_qty`, always writing a `stock_movements`
   row in the same transaction.
4. The AI package imports only read-only query functions (`services/reports.py`, `services/queries.py`).

## 3. Database

Common: integer `id` PK, `created_at` (UTC). Money `Numeric(12,2)`, cost `Numeric(12,4)`,
quantity `Numeric(12,3)`, `Decimal` in Python, ROUND_HALF_UP.

| Table | Columns and constraints |
|---|---|
| `users` | `username` UQ, `full_name`, `password_hash`, `role` CK(admin, manager, cashier), `is_active` |
| `store_settings` | single row (id=1): `store_name`, `address`, `phone`, `gstin`, `invoice_prefix`, `gst_slab_threshold` (2500), `gst_rate_low` (5), `gst_rate_high` (18), `cashier_max_discount_pct` (10), `return_window_days` (30), `default_reorder_level` (5) |
| `brands`, `categories` | `name` UQ, `is_active` |
| `suppliers` | `name` UQ, `phone`, `email`, `gstin`, `address`, `is_active` |
| `products` | `style_code` UQ, `name`, `brand_id` FK, `category_id` FK, `gender` CK, `unit` CK(pcs, pair, set, m), `description`, `mrp` ≥0, `selling_price` ≥0, CK(selling_price ≤ mrp), `cost_price` ≥0, `gst_rate` NULL CK(0–28), `is_active` |
| `product_variants` | `product_id` FK, `size`, `color`, `sku` UQ, `barcode` UQ, `price_override` NULL, `avg_cost` ≥0, `stock_qty` **CK ≥ 0**, `reorder_level` ≥0, `is_active`, `version` (optimistic lock); UQ(product_id, size, color) |
| `stock_movements` | `variant_id` FK, `type` CK(stock_in, purchase, sale, return, stock_out, adjustment), `quantity` (signed, ≠0), `balance_after` ≥0, `unit_cost`, `reason`, `ref_type`, `ref_id`, `user_id` FK — append-only |
| `purchases` | `number` UQ, `supplier_id` FK, `supplier_invoice_no`, `purchase_date`, `total`, `notes`, `user_id` |
| `purchase_items` | `purchase_id` FK CASCADE, `variant_id` FK, `quantity` >0, `unit_cost` ≥0, `line_total` |
| `customers` | `phone` UQ, `name`, `email` |
| `counters` | `name` PK (e.g. `invoice:2627`), `value` — gap-free numbering inside the transaction |
| `sales` | `invoice_no` UQ, `customer_id` NULL, `cashier_id`, `subtotal` (before discounts), `discount_total`, `taxable_total`, `cgst`, `sgst`, `round_off`, `total`, `status` CK(completed, partially_returned, returned), `idempotency_key` UQ |
| `sale_items` | `sale_id` FK CASCADE, `variant_id` FK, snapshot (`sku`, `name`, `size`, `color`), `quantity` >0, `unit_price`, `discount` ≥0, `net_amount`, `gst_rate`, `taxable_value`, `tax_amount`, `unit_cost`, `returned_qty` CK(0 ≤ returned_qty ≤ quantity) |
| `payments` | `sale_id` NULL, `return_id` NULL, CK(exactly one), `method` CK(cash, upi, card, exchange), `amount` >0, `reference`, `direction` CK(in, out) |
| `sales_returns` | `number` UQ, `sale_id` FK, `reason`, `refund_total`, `refund_method`, `user_id` |
| `return_items` | `return_id` FK CASCADE, `sale_item_id` FK, `quantity` >0, `refund_amount` ≥0, `tax_amount` |
| `audit_logs` | `user_id`, `action`, `entity`, `entity_id`, `details` JSON — append-only |
| `ai_runs` | `user_id`, `question`, `mode` (llm/deterministic), `agents` JSON, `status`, `response` JSON, `trace` JSON, `input_tokens`, `output_tokens`, `latency_ms`, `error` |

Indexes: all FKs, `products.name`, `sales.created_at`, `stock_movements(variant_id, created_at)`, `ai_runs(user_id, created_at)`.

## 4. Inventory lifecycle

| Action | Movement | Effect |
|---|---|---|
| Purchase saved | `purchase` +q at cost | stock += q; avg_cost = (stock×avg + q×cost)/(stock+q) |
| Stock-in (manual, optional cost) | `stock_in` +q | as above when cost given |
| Stock-out (damaged, lost, returned to supplier, other) | `stock_out` −q | rejected if q > stock |
| Adjustment (physical count) | `adjustment` ±(counted − current) | no-op if equal |
| POS sale | `sale` −q at avg cost | rejected if q > stock |
| Return | `return` +q at original cost | stock += q |

Invariant (tested): `Σ movements.quantity = stock_qty` for every variant.

## 5. POS lifecycle

1. Scan barcode / search → pick size × colour → add to cart (client).
2. `POST /pos/quote` (stateless) returns authoritative prices, discounts, GST per line, round-off, total,
   and validation errors (stock, discount limit).
3. Tender cash/UPI/card (split allowed); cash shows change.
4. `POST /pos/sales` with an idempotency key → server re-prices (client totals ignored), checks stock and
   payments, then in **one transaction**: invoice number, sale, items, payments, stock movements, audit.
   A retry with the same key returns the same sale.
5. Invoice page (A4/80 mm print CSS); reprint from Sales history.

**Tax (GST-inclusive):** line net = price × qty − line discount − share of bill discount (pro rata);
rate = product GST rate or slab by per-unit net value; taxable = net / (1 + rate); tax = net − taxable;
CGST = SGST = tax / 2; totals rounded to paise; grand total rounded to the rupee.

**Returns:** `POST /sales/{id}/returns` with items → refund computed from stored net amounts →
one transaction: return, items, refund payment (`out`), `return` movements, sale status, audit.

## 6. Multi-agent AI

```
question ─▶ supervisor ──(route: inventory | sales | both)──▶ inventory_agent ─┐
                                                       └────▶ sales_agent ─────┴─▶ supervisor_finalize ─▶ AIAnswer
```

* **LangGraph `StateGraph`** with state `{question, user, route, agent_results, answer, trace, usage}`.
* **Supervisor:** classifies the question into agents (LLM structured output `Route{agents, reason}`;
  keyword classifier in deterministic mode) and merges agent results into the final answer.
* **Inventory Intelligence Agent** tools: `stock_summary`, `low_stock_items`, `stock_by_category`,
  `variant_stock(query)`, `recent_movements(days)`, `dead_stock(days)` (no sales in N days).
* **Sales Intelligence Agent** tools: `sales_summary(period)`, `top_products(period, n)`,
  `sales_by_category(period)`, `sales_by_size_color(period)`, `payment_mix(period)`, `daily_trend(days)`.
* Tools are read-only Python functions over the same queries used by reports; each validates its
  inputs with Pydantic and limits periods (≤ 365 days) and rows (≤ 50).
* **Structured output (Pydantic):** `AgentResult{agent, summary, key_figures: dict, findings: list[str],
  recommendations: list[str]}` and `AIAnswer{answer, agents_used, key_figures, recommendations,
  reasoning_summary, mode, limitations}`. Recommendations are text only — **no tool can write data**.
* **Modes:** `LLM_PROVIDER=none` (default): deterministic routing + templated summaries from tool data
  (no cost). With a provider, the LLM chooses tools (max 4 calls per agent) and writes summaries; if the
  provider fails or times out, the run falls back to deterministic mode and says so.
* **Usage controls (env):** `LLM_PROVIDER` (`none` | `ollama`), `LLM_MODEL`, `LLM_BASE_URL` (loopback only, default `http://localhost:11434`),
  `LLM_MAX_OUTPUT_TOKENS` (default 600), `AI_MAX_TOOL_CALLS` (4), `AI_TIMEOUT_SECONDS` (30),
  `AI_DAILY_TOKEN_LIMIT` per user (default 20,000), `AI_DAILY_REQUEST_LIMIT` (default 30).
  Usage is recorded in `ai_runs` and shown on the AI page.
* **Trace:** each run stores routed agents, tool calls (name, args, duration) and errors in `ai_runs.trace`;
  the UI shows which agents ran and the figures they used.
* **Implemented as:** `app/ai/` — agents run in parallel, each with its own read-only session (flush raises);
  tools outside an agent's list are denied and traced; overview questions route to both agents; extra limits
  `AI_MAX_LLM_CALLS` (6) and `AI_MAX_RUN_TOKENS` (6,000) per question. Assistant is for managers/admins.
  Zero-cost AI: only a local Ollama model is supported (JSON mode, temperature 0); models are never
  downloaded by the app (`ollama pull` is a manual step, see `docs/OLLAMA_WINDOWS.md`); if Ollama is
  missing or not running, answers fall back to built-in analysis.
* **Tests** use a scripted fake chat model; no network or paid API in tests.

## 7. API (`/api/v1`)

| Area | Endpoints | Roles |
|---|---|---|
| Auth | `POST /auth/login`, `GET /auth/me`, `PATCH /auth/me` (own username + full name only; unique case-insensitively; role/status not accepted), `POST /auth/change-password` | all |
| Users | `GET/POST /users`, `PATCH /users/{id}` | admin |
| Settings | `GET /settings`, `PUT /settings` | read all / write admin |
| Dashboard | `GET /dashboard` | admin, manager |
| Brands, categories | `GET/POST /brands`, `PATCH /brands/{id}` (same for categories) | read all / write manager |
| Products | `GET/POST /products`, `GET/PATCH /products/{id}`, `POST /products/{id}/variants` (size×colour generate), `PATCH /variants/{id}`, `GET /variants/search?q=` (name/SKU/barcode), `GET /variants/barcode/{code}` | read all / write manager |
| Inventory | `GET /inventory` (stock list), `GET /inventory/movements`, `POST /inventory/stock-in`, `POST /inventory/stock-out`, `POST /inventory/adjust`, `GET /inventory/low-stock` | manager |
| Suppliers | `GET/POST /suppliers`, `PATCH /suppliers/{id}` | manager |
| Purchases | `GET/POST /purchases`, `GET /purchases/{id}` | manager |
| Customers | `GET/POST /customers`, `GET/PATCH /customers/{id}` (+ history) | all |
| POS | `POST /pos/quote`, `POST /pos/sales` | all |
| Sales | `GET /sales`, `GET /sales/{id}`, `POST /sales/{id}/returns` | read all / returns manager |
| Reports | `GET /reports/daily-sales`, `/reports/inventory`, `/reports/low-stock` (`?format=csv`) | manager |
| AI | `POST /ai/ask`, `GET /ai/runs`, `GET /ai/usage` | manager |
| Audit | `GET /audit-logs` | admin |

Lists support `?q&page&page_size`. Errors: `{"detail": {"code", "message"}}` with 400/401/403/404/409/422.

## 8. Frontend

Pages: Login · Dashboard · Products (list, form with variant generator, detail with barcodes) ·
Inventory (stock list, stock-in/out/adjust dialogs, movements, low stock) · Suppliers · Purchases (list, new) ·
**POS** (full-width: scan/search, size-colour picker, cart, discounts, customer, payment, invoice) ·
Sales (history, invoice, return) · Customers · Reports · AI Assistant (question box, answer with figures,
agents used, reasoning summary, usage) · Users · Settings · Audit log.
Sidebar items are filtered by role; the backend enforces permissions regardless.

## 9. Security and integrity

* Argon2 password hashing; JWT access token (8 h) held in `sessionStorage`; login rate limit (5/min per IP);
  `SECRET_KEY` from env (app refuses default in production).
* Role check on every endpoint; Pydantic validation with `extra="forbid"`; ORM-only queries.
* All stock/money changes in single transactions; DB `CHECK`/`UNIQUE`/FK constraints; optimistic lock on
  variants; server-side re-pricing; idempotent checkout; append-only movements and audit logs.
* AI: read-only tools only, role-gated, API key only from env, input length limit (500 chars),
  token/request limits, data passed to the LLM limited to aggregated figures (no customer phone/email).

## 10. Testing

* **Pytest:** services (tax/rounding, discounts, avg cost, negative stock, returns, idempotency,
  movement invariant), API (auth, role matrix, validation), AI graph with fake LLM (routing, structured
  output, fallback on provider error, token/request limits, no write access). Target ≥ 80% backend coverage.
* **Playwright:** login → create product with variants → purchase stock → POS sale with split payment →
  invoice → return → reports → AI question (deterministic mode).

## 11. Risks

| Risk | Mitigation |
|---|---|
| Wrong GST rates | Rates are settings/product data; tests cover slab boundary; owner verifies before use |
| Stock drift | Single write path, constraints, invariant test |
| LLM cost | Default `none` provider; per-user daily limits; max tokens; fake LLM in tests |
| LLM wrong figures | Figures only from tools, shown alongside the answer |
| SQLite concurrency | Single store, short transactions, WAL + busy timeout |

## 12. Stock replenishment extension (approved plan; phases R1–R5)

Adds a fourth, read-only **Stock Replenishment Agent** that anticipates demand (festivals, seasonality,
trend) rather than only reacting to low stock. All figures come from deterministic backend services; the
agent (deterministic text by default, optional local Ollama) only explains them. Managers and admins only.

### 12.1 Data (migration `c12437583bba`, R1)
| Table / field | Purpose |
|---|---|
| `store_settings.state_code` | ISO 3166-2:IN state (admin-only, Store settings) for regional festivals |
| `store_settings.replenishment_config` | Planning settings (JSON, validated by `ReplenishmentConfig`; unset = default) |
| `store_settings.demo_data_info` | Marks seeded demo data as simulated (used in R5) |
| `suppliers.lead_time_days`, `order_charge` | Optional; missing lead time ⇒ configured default (14 d), labelled an assumption |
| `supplier_prices` | Versioned price lists per variant or product (+MOQ, pack size, validity) |
| `festival_events` | Versioned calendar: dates, type, states, categories, expected % change, prep days, `is_simulated` |
| `purchase_orders`, `purchase_order_items`, `purchase_order_receipts` | PO lifecycle, ordered/received qty, per-delivery receipts |
| `purchases.purchase_order_id` | Links a receipt's stock-in purchase to its PO (direct purchases: NULL) |
| `spike_day_classifications` | Frozen per category-day spike classification (filled in R2) |
| `replenishment_plans`, `replenishment_recommendations` | Saved on-demand plans, unique per (day, input fingerprint) (R2) |

**Versioning (point-in-time).** Prices and calendar entries are append-only: an edit or deactivation
supersedes the current version (`superseded_at`) and inserts a new one with the same `lineage_id`. A version
is *known at T* iff `recorded_at < T` and (`superseded_at` IS NULL or `superseded_at ≥ T`). Nothing is deleted.

### 12.2 Purchase orders (R1)
`draft → pending → approved | rejected → partially_received → received | closed_short`; `cancelled` from
draft/pending/approved with nothing received. **Close short** (partially received only, reason required,
migration `71df9dd56d44`) writes the undelivered remainder off per line (`short_closed_qty`), keeps all received
goods, purchases and movements, audits the per-line quantities, and ends the order (no further receiving). The creator may approve their own PO (audit records creator, approver,
`self_approved`, time). Approval fixes the expected date: manual › supplier lead time › default (source stored).
Receiving needs a **delivery reference** (normalised; unique per PO). An identical repeat (same lines,
date, invoice no., notes) replays the existing receipt; any difference is 409. Each receipt creates one
purchase through the existing `create_purchase` → `apply_movement` path (WAC unchanged). Quantity can't exceed
the remaining amount (API check + DB check). Concurrency: the receipt row is inserted first (unique key) and
the PO row is version-checked, so simultaneous requests can't double-add stock. Direct purchase entry is unchanged.
**Incoming stock** = `quantity − received − short_closed` on approved / partially received POs only (query built in R2);
received, closed-short, rejected and cancelled orders contribute nothing.

### 12.3 Planning method (R2, summary)
* **Information rule:** every forecast for date T uses only data known before T (sales/returns by their own
  timestamps, stock movements, prices and calendar by `recorded_at`). Live plans and backtests share the code.
* **Returns** count on their processing date; history is never rewritten.
* **Rate:** net daily units over in-stock days (partial stock-out day weight 0.5); 28 d / 90 d blend 60/40;
  < 14 in-stock days ⇒ product, then category rate × the variant's share, flagged "weak support".
* **Spikes:** trailing 56-day median/MAD per category; cap = max(median + 3.5·MAD·1.4826, 3×median, median+5),
  zero-MAD falls back to the multiple/units floor. Calendar view **A**: each day is classified with calendar
  data known at the end of that day and **frozen** (later edits never rewrite it). 3 exceedances in 7 days
  confirm a demand change, uncapped from the confirming day forward only.
* **Calendar view B:** demand-rate and seasonal calculations exclude festival days using calendar data known
  at T. A festival entered retrospectively can only affect later forecasts, never frozen rows or earlier
  forecasts; retrospective analysis is reported separately and labelled.
* **Seasonality:** monthly index from ≥ 12 months (≥ 10 valid months, ≥ 15 in-stock days each), clamped 0.5–2.0;
  otherwise neutral 1.0 with an "insufficient history" note; evidence (valid months, years, windows, clamping,
  missing months) shown with every factor. **Trend** clamped 0.7–1.3. Overlapping events use the largest change.
* **Quantity:** demand over (lead time + review 14 d) + safety 7 d − on hand − confirmed incoming, look-ahead 60 d;
  projected stock-out and order-by dates; priority by urgency (≤ 7 d high).
* **Suppliers:** valid price list › purchase history (≤ 180 days); variant price › product price; inactive or
  expired excluded; lowest price and lowest *feasible-by-stock-out-date* shown side by side; MOQ shortfall shows
  extra units/cost for the manager to decide; ties by lead time, on-time rate (≥ 3 completed POs, sample shown),
  price recency, name. Never "most recent supplier" by default. **Common quantity:** every eligible supplier is
  compared on the same required quantity, the largest need over the eligible suppliers' lead times (each lead
  time's own need is kept as evidence), rounded up to that supplier's pack size (`base_quantity`). When the
  supplier's minimum is higher, its row's `quantity`, goods and total cost are at the minimum, with the extra units
  shown; the plan line keeps the pre-minimum quantity and going up to the minimum needs the manager's decision at
  approval. Total cost = unit price × quantity + order charge; with every order charge recorded, suppliers are
  ranked by total cost, otherwise by unit price with a "not comparable" note.
  **Recommended = lowest-ranked current quotation** (valid price list), preferring one that meets the required date;
  purchase-history prices are reference only and never recommended. With historical prices only, the plan line has
  no supplier (`price_confirmation_required`) and the quantity uses the configured default lead time.
* **Price confirmation:** approving a plan line requires a supplier and a confirmed unit price (`unit_price`,
  validated by the backend: `supplier_required`, `price_confirmation_required`, `supplier_not_eligible`), audited
  with the planned supplier and the reference price/source. Draft POs use only the confirmed price; lines approved
  before this rule keep their stored supplier/price but must be re-confirmed before draft orders are created.
* **Separate indicators:** falling demand (28 d / previous 28 d < 0.8), excess stock (position > look-ahead demand
  + safety, with excess units and days of cover) and dead stock (no sale for 90 d), each with its own evidence.
* **Backtesting:** rolling origins, MAE, WAPE and bias against a 28-day naive baseline, split by sufficient/insufficient history; simulated data is
  never presented as proof of real accuracy.

### 12.3a R2 implementation notes
* Code: `services/point_in_time.py` (`History`: everything as known at T), `spike_detection.py` (frozen rows in
  `spike_day_classifications`, built incrementally, never recomputed), `supplier_pricing.py`, `replenishment.py`
  (forecast, quantity, indicators, plans, recommendation actions, backtest); API `api/replenishment_plans.py`
  (`/replenishment/plans`, `/recommendations/{id}/approve|dismiss`, `/plans/{id}/draft-orders`,
  `/variants/{id}/analysis|suppliers`, `/backtest`), managers/admins only.
* Incoming stock = ordered − received before T − written off (if closed short before T), approved POs only.
* Today's remaining demand = max(0, demand(today) − net units sold today before T); on hand already reflects them.
* Plans are on demand and idempotent per day + input fingerprint; recommendations stored only for quantity > 0;
  actions allowed on the latest plan only (409 `superseded_plan`). MOQ above the quantity needs an explicit
  accept/decline (declining leaves it open). Draft POs: one per supplier from approved recommendations, claimed
  atomically, linked via `purchase_order_items.recommendation_id`; they count as incoming only once approved.
* Rules chosen where the plan was silent: 28 d window with < 14 in-stock days ⇒ 90 d rate alone; product
  fallback share = 90 d units (equal split if none); a second seasonal window only if it also has ≥ 10 valid
  months; spike rows use the settings in force when frozen; selection is by total cost when every eligible
  supplier has a recorded order charge, else by unit price (changed from unit price only by the supplier
  comparison fix, 2026-12-21).
* **Order charges on purchases (migration `cb96353ea669`):** `purchase_orders.order_charge` and
  `purchases.order_charge` (₹, ≥ 0, existing rows 0, totals unchanged); order total = goods + charge; the charge is
  billed on the purchase record of the first delivery only and is not part of any unit cost or stock valuation.
  Draft orders from a plan take the supplier's recorded charge (none recorded ⇒ 0, editable on the draft).
* Simulated (fictional demo) festival entries: never historical festival evidence (in any data); visible to
  calendar exclusions, spike rows and future uplift only while the data known at T is purely simulated (data
  label evaluated at T), labelled "configured assumption (simulated demo entry)"; ignored for actual or mixed data.

### 12.4 Agents (R3, implemented)
* **Graph:** `supervisor → inventory + sales (parallel) → replenishment → finalize` for replenishment questions
  (restock, what/how much to order, forecast, demand, festival, supplier, lead time, MOQ, safety stock, stock-out);
  other questions keep `supervisor → inventory | sales | both → finalize`. A route containing `replenishment`
  always includes both specialists (`normalise_route`); the two join once at the replenishment node.
* **Responsibilities:** Supervisor classifies, routes and combines. Sales Intelligence: `demand_signals` (rate,
  28/90-day rates, trend, falling demand, seasonality status, spike days, support). Inventory Intelligence:
  `inventory_position` (on hand, approved incoming, position, stock-out, excess/dead). Stock Replenishment:
  `replenishment_recommendations`, `supplier_options`, `festival_outlook`, `latest_saved_plan`, `forecast_accuracy`,
  `transfer_evaluation`; it reads the specialists' results from the shared state (`_cross_check`) and explains the
  calculation.
* **Transfer recommendations (read-only):** every replenishment answer states each purchase line's calculated
  `transfer_options` (donor, transferable, suggested, quantity still to buy, assumed arrival, on time or late) or why
  there are none (`transfer_status`: no eligible donor, single store). `transfer_evaluation(sku, store)` evaluates
  one SKU at the selected store or another store named in the question, with or without a purchase line, using
  `analyse_variant` and `transfer_options` unchanged. The program finds the stores (`store_scope`: exact code or name,
  bracketed text ignored; "from X"/"X can transfer" = donor, "to X"/"for X"/"X needs" = receiving, "to us" = the
  selected store; only a donor named → ask for the receiving store (never assumed); unclear direction → ask;
  a store-like name that is no store, or an inactive receiving store → said, never replaced); access is checked for
  the signed-in user (`can_access`) before anything is calculated; managers never get another store's figures,
  admins get `details`. Transfer questions run `replenishment_recommendations`, `transfer_evaluation` and (selected
  store only) `supplier_options` within the 4-call limit. A named store is never replaced by the selected one: when
  it is not evaluated the answer says why, and the selected store's figures are labelled. Model text may state a
  transfer only as one calculated option: that SKU, that donor, that donor's own quantity and its timing
  (`evidence._check_transfers`). Each quantity, donor and on-time/late claim is tied to one SKU by its place in the
  sentence ("7 units of <SKU>", "<SKU>: …", or the SKU named last in the answer), so quantities of different SKUs are
  never pooled; one quantity for a list of SKUs, or none while several SKUs have options, is rejected. A negation
  ("cannot", "not", "no", "nor", "neither") covers only its own clause (clauses end at punctuation and at
  conjunctions such as and, or, but, while, yet, so, unless, because): that clause is ignored and the sentence's
  other claims are still checked.
* **SKUs in questions:** a SKU-shaped word in the question filters the plan or reaches `supplier_options` only if
  it is an active variant's SKU (read-only lookup, `resolve_sku`); durations ("14-day") and ordinary hyphenated
  words ("low-stock") are ignored, so general questions use the all-variant workflow.
* **Supplier comparisons:** `supplier_options` labels each price (`price_type`: current price list, or historical
  purchase price – not a current quotation), the lead time (recorded, or the configured default – an assumption),
  arrival vs required date, MOQ source and exclusions. The built-in statement (`supplier_comparison_statement`) leads
  the replenishment findings and the answer; model text that says no supplier data exists, calls a historical price
  current, or contradicts a supplier's feasibility is rejected.
  Supplier questions always include the Stock Replenishment Agent; a missing or unknown SKU (or a failed lookup)
  is stated instead of a comparison. Incomplete information is listed (no current quotation, prices not
  like-for-like, lead time or MOQ not recorded); a "cheapest" claim must name the calculated lowest-price supplier,
  and an excluded supplier is never called eligible or cheapest. The Assistant shows `supplier_options` as a labelled
  table; every other tool value is formatted (no raw objects or `null`), and table columns cover every row's fields.
  In the assistant, eligibility is not recommendation: `supplier_options.recommended` names only the lowest current
  quotation (price list), preferring one that can meet the required date (same order as the engine, `rank_key`);
  with historical prices only it is empty and the answer says no supplier can be recommended based on current
  pricing (the lowest historical price is shown for reference). Only that supplier may be called recommended, and
  the supervisor re-checks the inventory and sales agents' text against the supplier comparison. The R2 engine and
  saved plans now follow the same rule (see Price confirmation). Supplier rows show order charge and total cost
  only when recorded, and a price-list minimum of 1 is reported as "no minimum".
* **Source of truth:** one snapshot per question (`app/ai/replenishment_tools.py`): the R2 engine at one instant T
  with `persist=False` — missing spike rows computed in memory (`read_rows`), nothing saved. All three agents see
  the same T. Quantities, dates, suppliers and key figures always come from it.
* **LLM (optional Ollama):** on the replenishment route tool plans are fixed; the LLM only writes explanations
  (≤ 5 calls per question). An explanation containing a number absent from the calculated data, the specialists'
  results and the question is rejected (`unsupported_figures`) and the built-in explanation is used. Provider
  errors, timeouts and budgets fall back per step as before.
* **Safety:** tools are per agent (`agent_tools`), read-only sessions block any flush, a failing tool is reported
  (`status: error`) and its figures omitted, never invented. No tool creates, approves or orders anything;
  `ai_runs` keeps the route, trace and answer. Assistant access stays managers/admins only.

### 12.4a Frontend (R4, implemented)
* **Inventory → Replenishment** (`pages/Replenishment.jsx`, managers/admins): tabs Replenishment plan (generate on
  demand, latest plan, per-item "Why this quantity", demand rate, seasonal evidence, festivals, timing, uncertainty,
  supplier comparison with lowest-price / lowest-feasible markers, MOQ extra units + cost, approve / dismiss with
  reason, create draft POs), Falling demand, Excess & dead stock (separate indicators), Festival calendar
  (versioned add/edit/deactivate/history; simulated entries read-only), Planning settings (all 32 values,
  customised marked, reset), Forecast check (point-in-time results; retrospective shown separately).
  Every figure carries a source label (calculated / actual / configured / simulated / assumed default).
* **Purchases → Purchase orders** tab (`pages/PurchaseOrders.jsx`): list by status, draft form, detail with
  submit / approve / reject / cancel / receive (unique delivery reference) / close short. Direct purchases unchanged.
* **Suppliers:** lead time and order charge (blank = unknown), versioned price list per variant or whole product.
  `SupplierPriceOut.target_label` (display-only, read-only relationships; no migration) names the item.
* **Store settings:** store state (admins only). **Assistant:** lists all four agents.

### 12.4b Demo data (R5, implemented)
* `app.seed --demo` sets `store_settings.demo_data_info` = `{simulated: true, kind: default|extended, days,
  seeded_at, rng_seed, sales, label, note}`. Sales created at or after `seeded_at` are real; the store label
  is `actual` (no marker), `simulated` (no real sale) or `mixed`. `services/demo_data.py` computes it;
  `GET /api/v1/demo-data` (any signed-in user) feeds a banner on every page. Point-in-time labels at T are
  unchanged (`History.data_label`), so simulated festivals never become evidence for actual or mixed data.
* `check_demo_allowed` runs before any write: refuses real sales, an unmarked catalogue, or
  `--extended-history` over a default demo; a repeated `--demo` is a no-op.
* `--extended-history` (requires `--demo`): 400 days, category/month seasonality, weekly restocks,
  three fictional calendar entries (`is_simulated`, read-only, names end "(simulated)").
* Demo timestamps are now stored as true UTC (previously IST wall-clock labelled UTC, ~5.5 h late).

### 12.5 Known limitations
Daily stock-out detection is approximate (closing balances); supplier lead time and order charge are current
values only (historical feasibility labels say so); first 2 days of a real demand jump stay capped; < 24 months
mixes growth into seasonality; accuracy unproven until real data; plans are per store (see §13); untested on PostgreSQL.
Re-categorising a product changes rebuilt (not stored) category history; seasonality is per category only.
AI: the numeric check cannot catch a wrong statement that reuses a correct figure; LLM explanations may exceed
the default token budget on large stores (then the built-in explanation is shown).
Demo databases seeded before R5 carry no marker and therefore count as actual data (re-seed a fresh database).
Phone layouts: Replenishment uses cards below 768 px; other wide tables hide secondary columns on phones.

## 13. Multiple stores and stock locations (Phase 1, Option A)
Approved decisions: replenishment per store; returns go back to the original sale's location (returns at
another store are Phase 2); one weighted-average cost per variant across stores; one reorder level per variant,
applied to each store's total; store details per store, business rules stay business-wide; admins use every
store, managers one or more assigned stores, cashiers exactly one. Stock transfers are Phase 2.

* **Data (migration `ab176ee48d06`).** `stores` (code, name, address, phone, GSTIN, UPI ID, state, invoice
  prefix, active), `stock_locations` (code unique per store, type, active, one sales and one receiving location
  per store), `inventory_balances` (variant × location, quantity ≥ 0, optimistic version), `user_store_access`.
  `location_id` on stock movements, purchases, sales and purchase orders; `store_id` on replenishment plans and
  frozen spike rows. `product_variants.stock_qty` stays as the business-wide total, written only by
  `inventory.apply_movement` together with the location balance; `balance_after` is the location balance.
  The migration creates store `MAIN` (details copied from store settings) and location `MAIN-STOCK`, moves every
  variant's stock into a balance, backfills the new columns, checks that balances equal stock and no movement
  was lost, and refuses to downgrade once there is a second store or location.
* **Active store.** Requests carry `X-Store-Id`; with no header a user with exactly one active store gets it,
  otherwise `400 store_required`; a store the user may not use is `403 store_forbidden`. `?all_stores=true`
  gives admins the combined view on dashboard, reports and stock lists.
* **Locations in workflows.** POS sells from (and returns to) the store's sales location; purchases and purchase
  orders receive into the receiving location or a chosen location of the same store; manual stock changes need a
  location when the store has more than one. No workflow picks a location arbitrarily.
* **APIs.** `GET/POST /stores`, `PATCH /stores/{id}` (admin; deactivation refused with stock or for the last
  store), `GET/POST /stores/{id}/locations`, `PATCH /locations/{id}` (admin or a manager of that store),
  `GET /inventory/balances` (per location), `GET /inventory/balances/consolidated` (per store and total).
  `PUT /settings` still edits store details, on the main store.
* **Frontend.** Store switcher (only with more than one store; saved per browser as `trendz.store`); pages wait
  for the store and reload when it changes. Stores & locations page; Stock page location filter and location
  choice in stock dialogs; "Receive into" on purchases and purchase orders; POS shows store and sales location;
  Users page assigns stores.
* **Phase 1 limits.** Suppliers, price history, customers and the festival calendar are business-wide; the
  receiving step does not re-check that a purchase order's location is still active. Transfers came in Phase 2
  (§14).

## 14. Stock transfers (multi-store Phase 2)
Approved decisions: goods in transit are held in a hidden system location of the destination store; moves
between locations of one store are immediate; transfers between stores need approval by an admin or a manager
of the sending store (self-approval allowed and audited); partial receipts allowed, the rest is received later
or closed short as a loss; no returns at another store and no transfer suggestions in replenishment.

* **Data (migration `fd2544035816`).** Location type `transit` (exactly one per store, code `TRANSIT`, or
  `TRANSIT-SYS` if taken, name "In transit"; not editable, not usable by any workflow); movement types
  `transfer_out`, `transfer_in`, `transit_loss`; `stock_transfers` (number `TRF/…`, from, to and transit
  locations, status, who and when for each step, reason, optimistic version), `stock_transfer_items`
  (requested, dispatched, received, lost; received ≤ dispatched ≤ requested), `stock_transfer_receipts`
  (unique delivery reference per transfer with a request fingerprint). The migration checks one transit
  location per store and an unchanged movement count; downgrade is refused once transfers have been used.
* **Lifecycle.** Draft → submitted → approved or rejected → dispatched → partially received → received;
  draft, submitted or approved can be cancelled; dispatched or partially received can be closed short with a
  reason. Dispatch moves stock from the source location to the destination's transit location; receiving moves
  it from transit to a chosen location of the destination store; close short writes the remainder off as
  `transit_loss`. The business total and average cost do not change on dispatch or receipt. A repeated delivery
  reference with the same request returns the first receipt; a different request is `409`.
* **Permissions.** Viewing needs either store; edit, submit and cancel either side; approve, reject and dispatch
  the sending side; receive and close short the receiving side. Every step is audited (`stock_transfer`).
* **Same-store move.** `POST /inventory/move` moves stock between two usable locations of the active store at
  once (a linked `transfer_out` / `transfer_in` pair, audited).
* **APIs.** `GET /transfers` (direction, status, search), `GET /transfers/directory`, `GET/POST /transfers`,
  `PUT /transfers/{id}`, `POST /transfers/{id}/{submit|approve|reject|cancel|dispatch|close-short|receive}`.
* **Figures.** Per-store on hand, stock value and low stock exclude transit; stock lists, the consolidated view
  and the AI stock summary show in-transit stock separately; the business total includes it. Replenishment
  counts in-transit stock as incoming (with approved purchase orders), not as days in stock.
* **Frontend.** Inventory → Stock transfers (list, form, detail with the allowed actions and dialogs); a Move
  button on the Stock page when the store has more than one location; "+N in transit" on stock rows; the
  transit location appears on the Stores page with a System badge.
* **Limits.** Returns still go back to the original sale's location; no cost or freight on transfers.
  Transfer suggestions were added in Phase 3 (§15).

## 15. Transfer suggestions in replenishment (multi-store Phase 3)
Approved decisions: (A) managers see what another store can spare, its assumed arrival and the locations to send
from, not that store's full stock figures; admins see everything · (B) the purchase quantity never changes; the
manager decides whether to transfer and buy the rest · (C) approved, not yet dispatched transfers are incoming for
the receiving store and reserved at the sending store · (D) arrival uses `transfer_days` (default 2), always
labelled as an assumption · (E) at most one transfer per recommendation.

* **Data (migration `9b3e1d7c4a52`).** Nullable `stock_transfer_items.recommendation_id` (FK to the
  recommendation) with a partial unique index (`uq_transfer_item_recommendation`, only where set). Existing lines
  get NULL. Downgrade is refused once a transfer has been created from a recommendation. New planning setting
  `transfer_days` (0–60, default 2), stored like the other settings (no schema change).
* **Position (decision C).** `History.approved_transfers(T)`: transfers approved before T and not dispatched or
  cancelled before T, by store. Store B (receiving): `transfer_in` is added to incoming and to the stock-out
  projection from today + `transfer_days`. Store A (sending): `reserved_out` is taken off on hand, giving
  `available`. Once dispatched, the stock is in transit (B) or already gone (A), as in Phase 2. Dead stock still
  uses the physical on hand.
* **Spare quantity of another store A** (only stores with a forecast; read-only, nothing saved):
  `spare = floor(max(0, min(available_A, available_A + incoming_A − look-ahead demand_A − safety_A)))`, with
  look-ahead = `lookahead_days` of A's forecast from today and safety = `safety_days × r × t × SI`. The full
  day's demand is counted for today, so the figure is slightly conservative during the day.
* **Options for a purchase line of quantity Q** (every other active store): suggested = min(Q, spare), buy the
  remaining Q − suggested, arrival = today + `transfer_days` against the line's required arrival date, the store's
  usable locations (never transit) with the one holding the most of the variant preselected. Ranked: covers Q
  first, then most spare, then store name. Stored with the line in the plan (`data.transfers`); `details` (A's on
  hand, reserved, incoming, look-ahead demand, safety, location balances) are removed by the API for non-admins.
* **Create draft transfer.** `POST /replenishment/recommendations/{id}/transfer` `{from_location_id, quantity?,
  notes?}` (manager or admin of the plan's store; latest plan; line open or approved). The store must be one of
  the line's options, the location one of its offered locations and the quantity ≤ the spare quantity. It creates
  a normal draft transfer (Phase 2 rules: the sending store approves and dispatches) into B's receiving location,
  links the line, and is audited (`create_transfer`, `replenishment_recommendation`). A second request answers
  `409 transfer_exists`; the unique index also settles concurrent requests. The recommendation's status and
  quantity do not change.
* **Out of date.** Saved plans are also flagged after transfers to or from the store are approved, dispatched or
  cancelled, and after stock movements in other stores (which can change the options).
* **AI.** `replenishment_recommendations` lists up to three transfer options per line (store, transferable,
  suggested, remaining to buy, arrival, in time, assumption note): read-only, no other store's figures. The
  remaining-to-buy quantity is an allowed order quantity for that SKU in the evidence check.
* **Frontend.** Plan rows show "Transfer option(s)" or the created transfer; the line details show a "Transfer from
  another store" table (admins also see the other store's figures) and a Create draft transfer dialog (store,
  location, quantity, note; it shows what remains to buy). The calculation box shows reserved stock, in-transit
  stock and approved transfers separately from approved purchase orders. Planning settings has "Transfer time
  between stores (days)".
* **Limits.** Suggestions cover the variant only (no cheaper substitutes); one transfer per line; transfer time is
  one assumed figure for every pair of stores; the plan is a snapshot, so options change only when a new plan is
  generated.
