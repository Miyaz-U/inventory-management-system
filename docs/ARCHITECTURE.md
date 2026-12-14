# AI-Powered Fashion Retail Management System — Architecture

Status: **Revision 2 — draft for review** · Branch `claude/great-cori-utczv2`
Supersedes revision 1 (generic inventory system).

This document defines the requirements, architecture, data model, transaction lifecycles,
multi-agent AI design, API, frontend, security, integrity and testing approach for the platform.
The phased delivery plan is in [ROADMAP.md](ROADMAP.md); live progress is in [CHECKLIST.md](CHECKLIST.md).

Contents
1. Scope and business decisions
2. Functional requirements
3. Non-functional requirements
4. System architecture
5. Database design
6. Inventory and stock-movement lifecycle
7. POS transaction lifecycle
8. Multi-agent AI architecture
9. Human-in-the-loop approval architecture
10. API structure
11. Frontend modules and navigation
12. Security requirements
13. Data integrity requirements
14. Testing strategy
15. Risks and mitigations

---

## 1. Scope and business decisions

### 1.1 Product vision

A complete retail platform for a fashion business (clothing, footwear, accessories) operating
several retail stores and warehouses in India. It covers the catalogue with size/colour
variants, store-level inventory, purchasing, an integrated POS with GST billing, returns and
exchanges, customer loyalty, promotions, retail analytics, and a supervisor-led team of AI
agents that analyse the business and **propose** actions that people approve and that
deterministic backend services carry out.

### 1.2 Approved decisions (retained)

| # | Decision |
|---|---|
| A1 | Default currency **INR** (₹), Indian number formatting (lakh/crore grouping) |
| A2 | **Multiple stores and warehouses** |
| A3 | **Weighted-average cost** per variant |
| A4 | **Negative stock prohibited** at every location |
| A5 | **Decimal quantities supported** (enabled per unit of measure; pieces are whole numbers) |
| A6 | **Configurable tax rates** (GST, see R5–R7) |
| A7 | **AI agents never modify business data directly** (see §8.9 and §9) |

### 1.3 Proposed defaults for fashion and POS decisions — **for your review**

| # | Area | Proposed default |
|---|---|---|
| R1 | Product structure | **Style** (parent product) → **Variants** (one per size × colour). A variant is the sellable, stock-tracked unit with its own SKU and barcode. |
| R2 | SKU format | Auto-generated `{STYLE_CODE}-{COLOUR_CODE}-{SIZE_CODE}` (e.g. `TSH1024-NVY-M`), editable before first stock movement, unique. |
| R3 | Barcodes | Supplier EAN/UPC is used if provided; otherwise an internal EAN-13 is generated (prefix `200`–`299` in-store range, valid check digit). Barcode labels printable from the app. |
| R4 | Size scales | Configurable size scales with ordered sizes. Seeded: Apparel (XS, S, M, L, XL, XXL, 3XL), Bottoms waist (28–40), Footwear UK (3–12), Kids age (2–3Y … 13–14Y), Free Size. A style uses one size scale. |
| R5 | Prices and MRP | MRP is set per style with optional per-variant override. **Selling price may never exceed MRP** (Legal Metrology rule). Prices are **GST-inclusive** at the POS; tax is extracted from the price. |
| R6 | GST model | GST rate is chosen by **HSN code + price slab** (per-piece taxable value after discounts) with effective dates. Intra-state sale → CGST + SGST (half each); inter-state B2B → IGST. Each store has its own GSTIN and state code. Seeded slabs: apparel and footwear 5% up to ₹2,500 per piece and 18% above (rates notified from 22 Sep 2025). **These seed values must be verified by your tax advisor before go-live**; every rate is editable. |
| R7 | Invoice numbering | Per store, per document type, per financial year (April–March), max 16 characters as required for GST invoices: e.g. `BL1/2627/000123`. Invoice total rounded to the nearest rupee, with a round-off line. |
| R8 | Payment methods | Cash, UPI, Card, Store credit (credit note), Other. **Split payments** allowed. UPI and card are recorded with a reference (UTR / last 4 digits + approval code). No gateway required; an optional gateway adapter interface exists. Optional static UPI QR (store VPA + amount) shown at checkout without any gateway. |
| R9 | Discounts | Line and bill-level discounts. Cashier may give up to **10%** manual discount; more needs a store-manager override (PIN/approval, recorded). A discount can never take a line below ₹0. |
| R10 | Promotions | Types: percentage off, flat amount off, fixed price, buy X get Y, bill-value threshold, coupon code. Scope by brand / category / collection / style / variant and by store, with date range and priority. **Not stackable by default**: best single line promotion per line + one bill-level promotion. |
| R11 | Returns and exchanges | Within **30 days** with the invoice (lookup by invoice number or receipt barcode). Refund to the original payment method, or as a store-credit note (valid 12 months). Clearance items are **final sale** (configurable). Exchange = return + new sale in one transaction; difference paid or refunded. Returns over ₹10,000 or without an invoice need manager approval. |
| R12 | Register / cash | Each register has one open session at a time. Opening float counted at open; closing count by denomination; **variance above ₹100 needs manager approval**. Cash paid-in / paid-out / safe-drop are recorded. Cash refunds are limited to cash in drawer. |
| R13 | Loyalty | Customer identified by mobile number. Earn **1 point per ₹100** of net paid amount; **1 point = ₹1** on redemption; minimum 100 points to redeem; maximum 20% of a bill; points expire after 12 months; points reversed proportionally on returns. Tiers by 12-month spend: Silver (default), Gold ≥ ₹25,000, Platinum ≥ ₹75,000. |
| R14 | Stock counts | Cycle and full counts per location; **blind count** (system quantity hidden); variances posted as adjustments; variance value above ₹5,000 requires approval. |
| R15 | Transfers | Draft → Dispatched (stock leaves source, shown as in-transit) → Received (stock enters destination; short/excess receipts create a discrepancy record that needs approval). |
| R16 | Inventory ageing | Buckets 0–30, 31–60, 61–90, 91–180, 180+ days since receipt (FIFO age layers). **Dead stock** = on hand > 0 with no sale in 90 days (configurable). |
| R17 | Replenishment | Per variant per location: min/max levels; suggestion = forecast demand over lead time + safety stock − (on hand + on order + in transit), rounded to supplier pack size/MOQ. |
| R18 | Roles | Admin, Store Manager, Inventory Manager, Purchase Manager, Cashier, Analyst (read-only). Users are assigned to one or more locations; non-admin access is limited to their locations. |
| R19 | Business calendar | Time zone Asia/Kolkata; financial year April–March; seasons Spring/Summer (Feb–Jul) and Autumn/Winter (Aug–Jan), plus event collections (e.g. Diwali, wedding season). |
| R20 | LLM provider | Configurable through environment variables (`LLM_PROVIDER`, `LLM_MODEL`, provider API key). Suggested default **Anthropic Claude**; OpenAI, Google and a local **Ollama** model are supported through the same interface. A **deterministic "no-LLM" mode** keeps all analytics working if no provider is configured or reachable. |
| R21 | Data sent to the LLM | Aggregated business figures only. Customer names, phone numbers and emails are masked before reaching the LLM provider (configurable). |
| R22 | Product images | Stored on local disk behind a storage interface (S3-compatible storage can be added later). JPG/PNG/WebP, max 5 MB, thumbnails generated. |
| R23 | Production database | SQLite for development and single-server pilots. **PostgreSQL recommended for production** once more than one store bills concurrently (SQLite allows only one writer at a time). |
| R24 | Out of scope for v1 | Offline POS mode, GST e-invoicing (IRN) and e-way bills, e-commerce / marketplace integration, batch/serial/expiry tracking, accounting ledger and supplier payments, SMS/WhatsApp messaging, cash-drawer hardware control, multi-company tenancy. Designs avoid blocking these later. |

---

## 2. Functional requirements

### 2.1 Fashion product management (FP)

| ID | Requirement |
|---|---|
| FP-01 | Brands (name, code, logo, active). |
| FP-02 | Category tree: department → category → subcategory (e.g. Men → Topwear → T-Shirts); unlimited depth, cycle prevention. |
| FP-03 | Collections with season (SS/AW/event), year, start/end dates. |
| FP-04 | Size scales with ordered sizes (R4); colours with name, short code and hex swatch. |
| FP-05 | Styles: style code, name, brand, category, collection, gender (men/women/unisex/boys/girls/infant), size scale, HSN code, unit of measure, material/fabric, fit, care instructions, description, tags, MRP, selling price, status (draft/active/discontinued), clearance flag. |
| FP-06 | **Size × colour matrix editor:** pick colours and sizes → generate all variants in one step; enable/disable individual cells; matrix view of SKU, barcode, price and stock per store. |
| FP-07 | Variants: unique SKU and barcode (R2, R3), optional MRP/price override, weighted-average cost, active flag. |
| FP-08 | Multiple images per style, optionally linked to a colour; primary image; drag-to-reorder. |
| FP-09 | Pricing: MRP, purchase cost (latest and weighted-average), selling price; selling price ≤ MRP; scheduled price changes and markdowns with history; clearance marking. |
| FP-10 | Search by name, style code, SKU, barcode, brand, category, collection, colour, size; filters and sorting; CSV import/export of styles and variants; barcode label printing. |

### 2.2 Multi-store inventory (IN)

| ID | Requirement |
|---|---|
| IN-01 | Locations of type **store** or **warehouse**, each with address, state code, GSTIN (stores), and active flag. |
| IN-02 | Stock per variant per location: on hand, reserved, in transit (inbound), available. |
| IN-03 | Store-wise stock visibility: matrix (size × colour) per style per store; "find in other stores" at the POS. |
| IN-04 | Immutable stock-movement ledger for every change (receipt, sale, return, transfer out/in, adjustment, count variance, write-off). |
| IN-05 | Stock transfers between any locations (R15), with dispatch, in-transit and receiving. |
| IN-06 | Stock adjustments with reason codes (damaged, lost, theft, found, correction, write-off) and approval above threshold. |
| IN-07 | Physical stock counts (R14): full or filtered (brand/category/zone), blind entry, scanner support, variance review, posting. |
| IN-08 | Inventory ageing (R16) and dead-stock reports by location, brand, category, collection. |
| IN-09 | Low-stock alerts against min levels; replenishment suggestions (R17); broken-size-run detection (key sizes missing in a store). |
| IN-10 | Reconciliation check: ledger totals equal stock levels for every variant/location. |

### 2.3 Point of sale (POS)

| ID | Requirement |
|---|---|
| PS-01 | Full-screen POS for touch and keyboard; barcode scanner works as keyboard input (scan → add to cart). |
| PS-02 | Product search by name/style/SKU; style picker shows size × colour grid with live store stock. |
| PS-03 | Cart: quantity, line discount, salesperson tag, remove, hold/park and recall bills. |
| PS-04 | Customer lookup/quick-create by mobile; shows tier, points balance, store credit. |
| PS-05 | Automatic promotions and coupon codes (R10); manual discounts with limits and override (R9). |
| PS-06 | GST calculated per line from HSN + slab (R6); tax-inclusive pricing; round-off (R7). |
| PS-07 | Payments: cash (with change), UPI, card, store credit, loyalty points, other; split tender (R8). |
| PS-08 | Receipt (80 mm thermal layout) and A4 GST tax invoice (with customer GSTIN for B2B); reprint; receipt barcode for returns. |
| PS-09 | Returns, refunds and exchanges (R11), with restock to sellable stock or damaged write-off. |
| PS-10 | Register sessions: open with float, paid-in/out, safe drop, X-report (mid-shift), close with denomination count, Z-report (R12). |
| PS-11 | Cashier management: cashier role, store assignment, POS PIN for fast login/override. |
| PS-12 | Daily store reconciliation: totals per payment method vs counted cash and card/UPI settlement figures; variance sign-off. |
| PS-13 | Idempotent checkout (no duplicate bills on network retry). |
| PS-14 | Optional payment-gateway adapter (disabled by default). |

### 2.4 Customers and loyalty (CU)

| ID | Requirement |
|---|---|
| CU-01 | Customer profile: mobile (unique), name, email, gender, birthday, anniversary, city, GSTIN, marketing consent, notes. |
| CU-02 | Purchase history with items, sizes, stores; returns and exchange history. |
| CU-03 | Loyalty account (R13): earn, redeem, reverse, expire, manual adjustment (manager), tier. |
| CU-04 | Segmentation: RFM segments (Champions, Loyal, Potential, New, At risk, Lost), tier, preferred brand/category/size. |
| CU-05 | Store-credit notes with balance and expiry. |

### 2.5 Purchasing and suppliers (PU)

| ID | Requirement |
|---|---|
| PU-01 | Suppliers: code, name, contacts, GSTIN, state, address, payment terms, lead time, active. |
| PU-02 | Supplier items: supplier style/SKU code, cost, MOQ, pack size, lead time. |
| PU-03 | Purchase orders at variant level entered through a size × colour matrix; delivery location; expected date; GST on purchase; states Draft → Approved → Sent → Partially received → Received / Closed / Cancelled. |
| PU-04 | Goods receipts (GRN) against a PO or standalone: received, rejected, damaged quantities; supplier invoice number; updates weighted-average cost. |
| PU-05 | Purchase history per supplier/style. |
| PU-06 | Supplier performance: on-time delivery %, fill rate, rejection rate, average lead time, cost trend. |
| PU-07 | Automatic replenishment suggestions (R17) → draft PO(s) grouped by supplier, after review. |

### 2.6 Retail analytics (AN)

| ID | Requirement |
|---|---|
| AN-01 | Revenue (gross, discounts, net, tax) by day / week / month / custom range, with period comparison. |
| AN-02 | Sales by store, brand, category, collection, style, variant. |
| AN-03 | Size-wise and colour-wise sales (size curve), sell-through %. |
| AN-04 | Best sellers and slow movers; ABC classification. |
| AN-05 | Inventory turnover, days of cover, GMROI. |
| AN-06 | Gross margin and profitability by product/brand/category/store. |
| AN-07 | Discount and promotion effectiveness (uplift vs baseline, margin impact). |
| AN-08 | Seasonal analysis (season/collection performance, year-on-year). |
| AN-09 | Cashier/store KPIs: bills, average bill value, units per transaction, conversion of returns. |
| AN-10 | CSV export of every report; charts with Recharts. |

### 2.7 AI capabilities (AI)

| ID | Requirement |
|---|---|
| AI-01 | AI assistant page: natural-language questions about sales, stock, demand, customers, pricing, anomalies. |
| AI-02 | Supervisor agent plans, delegates to seven specialist agents, coordinates hand-offs and consolidates the answer. |
| AI-03 | Answers include findings, evidence (figures and the tools used), assumptions, confidence and limitations. |
| AI-04 | Actionable recommendations (e.g. draft PO, transfer, markdown, stock count) become approval requests; nothing is executed by an agent. |
| AI-05 | Live execution status per agent, and a stored trace of every run. |
| AI-06 | Works with any configured LLM provider; degrades to deterministic analysis if unavailable. |
| AI-07 | Scheduled insight runs (e.g. daily anomaly scan, weekly replenishment review) producing recommendations for managers. |

### 2.8 Platform (PL)

| ID | Requirement |
|---|---|
| PL-01 | Login, logout, token refresh, password change, POS PIN; admin-managed users, roles and location assignments. |
| PL-02 | Settings: company profile, GST settings, invoice prefixes, loyalty rules, return policy, approval thresholds, AI settings. |
| PL-03 | Audit log of all business changes, logins and approvals. |
| PL-04 | Approvals inbox for both human-originated overrides and AI recommendations. |
| PL-05 | Light/dark theme; responsive back office; POS optimised for 1024×768 and above. |

---

## 3. Non-functional requirements

| ID | Requirement |
|---|---|
| N-01 | **Integrity:** stock, money and loyalty changes only through deterministic services, in one transaction, with ledger/audit entries (§13). |
| N-02 | **Portability:** identical Alembic migrations on SQLite and PostgreSQL; no database-specific SQL in business code; CI runs the suite on both. |
| N-03 | **Performance:** POS scan-to-cart < 150 ms, checkout < 500 ms (p95, local network); list endpoints paginated; analytics over 1 year × 20 stores < 2 s using pre-aggregated daily facts. |
| N-04 | **Scale target (v1):** 20 locations, 100k variants, 1M sale lines/year, 50 concurrent users. |
| N-05 | **Security:** OWASP Top 10 mitigations; RBAC + location scope on every endpoint and every agent tool (§12). |
| N-06 | **AI reliability:** per-tool, per-agent and per-run timeouts; graceful degradation; no unvalidated LLM output reaches the database. |
| N-07 | **Quality:** backend coverage ≥ 85% (services ≥ 95%), frontend ≥ 70%; E2E for critical flows; CI on every push. |
| N-08 | **Accessibility:** WCAG 2.1 AA for back office; large touch targets on POS. |
| N-09 | **Observability:** structured JSON logs with request ID, health endpoint, agent traces, slow-query logging. |
| N-10 | **Localisation-ready:** English UI, en-IN number/date formats; strings centralised for future languages. |

---

## 4. System architecture

### 4.1 Overview

```
┌──────────────────────────── React SPA (Vite, Tailwind, Recharts, lucide-react) ───────────────────────────┐
│  Back office modules     │   POS (full-screen)     │   AI Assistant + Approvals inbox                       │
└──────────────┬───────────┴────────────┬────────────┴─────────────────┬────────────────────────────────────┘
               │ REST /api/v1 (JSON)     │                              │ REST + Server-Sent Events (run status)
┌──────────────▼────────────────────────▼──────────────────────────────▼────────────────────────────────────┐
│ FastAPI                                                                                                     │
│  Routers → (auth, RBAC + location scope, validation)                                                       │
│  ┌──────────────────────── Domain services (deterministic, transactional) ───────────────────────────┐     │
│  │ Catalog · Pricing · Tax · Inventory engine · Transfers/Counts · Purchasing · POS · Returns ·      │     │
│  │ Payments · Loyalty · Promotions · Customers · Approvals · Audit · Settings                         │     │
│  └────────────────────────────────────────────▲───────────────────────────────────────────────────────┘     │
│  ┌──────────── Read models / analytics ───────┴─────┐   ┌──────────── AI layer (LangGraph) ──────────────┐  │
│  │ Query services, daily sales facts, ageing,       │◀──│ Supervisor graph · 7 specialist agents ·        │  │
│  │ forecasting, RFM, anomaly scoring (pure Python)  │   │ Tool gateway (read-only + proposal tools) ·     │  │
│  └──────────────────────────────────────────────────┘   │ Trace logger · LLM provider adapter            │  │
│                                                         └────────────────┬────────────────────────────────┘  │
└────────────────────────────────┬─────────────────────────────────────────┼──────────────────────────────────┘
                                 │ SQLAlchemy 2.x                          │ HTTPS (optional)
                      ┌──────────▼────────────┐                 ┌──────────▼─────────────┐
                      │ SQLite → PostgreSQL   │                 │ LLM provider (config)  │
                      │ Alembic migrations    │                 │ Anthropic/OpenAI/…/    │
                      │ + LangGraph checkpoints│                │ Ollama or none         │
                      └───────────────────────┘                 └────────────────────────┘
```

* **Development:** Vite dev server (`:5173`) proxies `/api` to Uvicorn (`:8000`).
* **Production:** one container; FastAPI serves `/api` and the built SPA; same origin (no CORS,
  `SameSite=Strict` refresh cookie). PostgreSQL as a separate service (docker-compose).
* **Background jobs:** in-process scheduler (APScheduler) for loyalty expiry, scheduled price changes,
  promotion activation, nightly fact rebuild check, scheduled AI insight runs. Jobs call services, never raw SQL.

### 4.2 Technology stack

| Layer | Choice |
|---|---|
| Python | **3.13.5** via `uv` (verified installable; system default 3.13.18), pinned in `backend/.python-version` |
| API | FastAPI, Uvicorn, Pydantic v2, pydantic-settings |
| ORM / migrations | SQLAlchemy 2.x (typed, sync sessions), Alembic (batch mode for SQLite) |
| Auth | PyJWT, pwdlib[argon2] |
| Analytics / ML | numpy, pandas (read models), statsmodels (Holt-Winters / exponential smoothing), own Croston/TSB for intermittent demand, robust z-score/MAD rules for anomalies |
| AI | LangGraph (supervisor graph, checkpointer, interrupts, streaming), langchain-core chat model interface, provider packages as optional extras (`langchain-anthropic`, `langchain-openai`, `langchain-google-genai`, `langchain-ollama`) |
| Media | Pillow (thumbnails), local storage adapter |
| Scheduler | APScheduler (in-process; replaceable by a worker later) |
| Backend quality | pytest, pytest-cov, httpx TestClient, Ruff, mypy |
| Frontend | React 19, JavaScript, Vite, Tailwind CSS v4, React Router, TanStack Query, axios, react-hook-form + zod, Recharts, lucide-react, JsBarcode (labels/receipts), date-fns |
| Frontend quality | Vitest, React Testing Library, MSW, Playwright (Chromium), ESLint, Prettier |
| CI | GitHub Actions: lint, type-check, tests (SQLite + PostgreSQL), build, E2E, dependency audits |

### 4.3 Repository layout

```
├── README.md                       (preserved, extended with setup docs)
├── docs/                           ARCHITECTURE · ROADMAP · CHECKLIST
├── backend/
│   ├── pyproject.toml uv.lock .python-version alembic.ini
│   ├── alembic/versions/
│   ├── app/
│   │   ├── main.py                 app factory, middleware, routers, SPA static serving
│   │   ├── core/                   config, database, security, permissions, errors, logging, money/tax math
│   │   ├── models/                 SQLAlchemy models by domain
│   │   ├── schemas/                Pydantic request/response schemas
│   │   ├── services/               domain services (the only write path)
│   │   ├── queries/                read models, analytics, forecasting, RFM, anomaly scoring
│   │   ├── api/v1/                 routers + dependencies
│   │   ├── ai/
│   │   │   ├── graph.py            supervisor StateGraph
│   │   │   ├── state.py            shared workflow state
│   │   │   ├── agents/             one module per specialist (prompt, tools, output schema)
│   │   │   ├── tools/              tool gateway, registry, read-only & proposal tools
│   │   │   ├── providers.py        LLM provider factory, fallback, circuit breaker
│   │   │   ├── tracing.py          run/step persistence, SSE event bus
│   │   │   └── fallback.py         deterministic no-LLM mode
│   │   ├── jobs/                   scheduled jobs
│   │   └── scripts/                seed demo data, create-admin
│   └── tests/                      unit · api · integration · ai · migrations
├── frontend/
│   ├── src/
│   │   ├── api/ auth/ components/ui/ components/layout/ lib/ hooks/
│   │   ├── features/               catalog, inventory, purchasing, customers, promotions,
│   │   │                           pos, analytics, ai, approvals, admin
│   │   └── routes.jsx
│   ├── tests/ (Vitest)  e2e/ (Playwright)
├── Dockerfile  docker-compose.yml
└── .github/workflows/ci.yml
```

### 4.4 Layering rules

1. **Routers** parse/validate input, check permissions, call one service or query method, map the response.
2. **Services** own business rules and the transaction boundary; they raise domain errors
   (`NotFound`, `Conflict`, `Validation`, `InsufficientStock`, `PermissionDenied`, `ApprovalRequired`)
   mapped to HTTP by a global handler.
3. **Only `InventoryService`** changes `stock_levels`, `stock_movements` and `stock_age_layers`.
   **Only `PaymentService`** writes payments; **only `LoyaltyService`** writes loyalty transactions.
   Other services call them inside their own transaction.
4. **Queries** are read-only and used by the API, reports, jobs and AI tools alike.
5. **The AI layer** may call queries and the `RecommendationService` only. It has no reference to
   write services or to a writable session (§8.9).

---

## 5. Database design

### 5.1 Conventions (SQLite ↔ PostgreSQL)

* Integer surrogate keys; natural unique keys for codes, SKUs, barcodes, document numbers.
* UTC `timestamptz` columns (`created_at`, `updated_at`); business dates (`business_date`) in IST.
* Money: `Numeric(14, 2)`; unit costs and weighted averages `Numeric(14, 4)`; quantities `Numeric(14, 3)`;
  rates `Numeric(5, 2)`. Python `Decimal` everywhere, rounded **ROUND_HALF_UP** (not banker's rounding) in one helper module.
* Enums as `VARCHAR` + `CHECK` (no native enum types → no PostgreSQL enum migrations).
* Constraint naming convention (`pk_`, `fk_`, `uq_`, `ck_`, `ix_`) for stable Alembic diffs.
* SQLite: `foreign_keys=ON`, WAL, `busy_timeout=5000`; writes use `BEGIN IMMEDIATE`.
  PostgreSQL: `SELECT … FOR UPDATE` on stock rows, register sessions and sequences.
* Optimistic locking (`version` column) on stock levels and editable documents.
* Master data with history is **archived**, never deleted; document/ledger FKs are `ON DELETE RESTRICT`.
* Ledger-type tables (`stock_movements`, `payments`, `loyalty_transactions`, `audit_logs`,
  `agent_steps`) are append-only; corrections are new rows.
* Common columns omitted below: `id`, `created_at`, `updated_at`; documents also have `created_by_id`.

### 5.2 Entity-relationship overview

```mermaid
erDiagram
    LOCATIONS ||--o{ REGISTERS : has
    LOCATIONS ||--o{ STOCK_LEVELS : holds
    USERS }o--o{ LOCATIONS : assigned_via_USER_LOCATIONS
    BRANDS ||--o{ STYLES : brands
    CATEGORIES ||--o{ CATEGORIES : parent_of
    CATEGORIES ||--o{ STYLES : classifies
    COLLECTIONS ||--o{ STYLES : groups
    SIZE_SCALES ||--|{ SIZES : contains
    SIZE_SCALES ||--o{ STYLES : sizes_with
    HSN_CODES ||--o{ STYLES : taxed_by
    HSN_CODES ||--|{ GST_SLABS : rates
    STYLES ||--|{ PRODUCT_VARIANTS : has
    SIZES ||--o{ PRODUCT_VARIANTS : size
    COLORS ||--o{ PRODUCT_VARIANTS : colour
    STYLES ||--o{ STYLE_IMAGES : shows
    PRODUCT_VARIANTS ||--o{ STOCK_LEVELS : stocked
    PRODUCT_VARIANTS ||--o{ STOCK_MOVEMENTS : moved
    PRODUCT_VARIANTS ||--o{ STOCK_AGE_LAYERS : aged
    SUPPLIERS ||--o{ SUPPLIER_ITEMS : supplies
    SUPPLIERS ||--o{ PURCHASE_ORDERS : receives
    PURCHASE_ORDERS ||--|{ PURCHASE_ORDER_LINES : contains
    PURCHASE_ORDERS ||--o{ GOODS_RECEIPTS : fulfilled_by
    GOODS_RECEIPTS ||--|{ GOODS_RECEIPT_LINES : contains
    STOCK_TRANSFERS ||--|{ STOCK_TRANSFER_LINES : contains
    STOCK_ADJUSTMENTS ||--|{ STOCK_ADJUSTMENT_LINES : contains
    STOCK_COUNTS ||--|{ STOCK_COUNT_LINES : contains
    REGISTERS ||--o{ REGISTER_SESSIONS : opens
    REGISTER_SESSIONS ||--o{ SALES : records
    REGISTER_SESSIONS ||--o{ CASH_MOVEMENTS : records
    CUSTOMERS ||--o{ SALES : buys
    SALES ||--|{ SALE_LINES : contains
    SALES ||--o{ SALE_DISCOUNTS : applies
    SALES ||--o{ PAYMENTS : paid_by
    PAYMENT_METHODS ||--o{ PAYMENTS : method
    SALES ||--o{ SALES_RETURNS : returned_in
    SALES_RETURNS ||--|{ RETURN_LINES : contains
    SALES_RETURNS ||--o{ PAYMENTS : refunded_by
    CUSTOMERS ||--o{ LOYALTY_TRANSACTIONS : earns
    CUSTOMERS ||--o{ CREDIT_NOTES : holds
    PROMOTIONS ||--o{ PROMOTION_SCOPES : targets
    PROMOTIONS ||--o{ SALE_DISCOUNTS : used_in
    AGENT_CONVERSATIONS ||--o{ AGENT_RUNS : contains
    AGENT_RUNS ||--o{ AGENT_STEPS : traces
    AGENT_RUNS ||--o{ AI_RECOMMENDATIONS : produces
    AI_RECOMMENDATIONS ||--o| APPROVAL_REQUESTS : requests
    USERS ||--o{ APPROVAL_REQUESTS : decides
    USERS ||--o{ AUDIT_LOGS : performs
```

### 5.3 Tables by domain

#### Organisation, users and settings

| Table | Key columns and constraints |
|---|---|
| `locations` | `code UQ`, `name`, `type CK(store, warehouse)`, address, `state_code` (2-digit GST state), `gstin` (NULL for warehouses without one; format-validated), `phone`, `is_active`. |
| `registers` | `location_id FK`, `code`, `name`, `is_active`; `UQ(location_id, code)`; only on store locations (service rule). |
| `users` | `email UQ` (lower-case), `full_name`, `hashed_password`, `pos_pin_hash` NULL, `role CK(admin, store_manager, inventory_manager, purchase_manager, cashier, analyst)`, `is_active`, `last_login_at`, `failed_login_count`, `locked_until`. |
| `user_locations` | `user_id FK CASCADE`, `location_id FK RESTRICT`, PK(user_id, location_id). Admin implicitly has all. |
| `refresh_tokens` | `user_id FK CASCADE`, `token_hash UQ` (SHA-256), `family_id`, `expires_at`, `revoked_at`. |
| `app_settings` | `key PK`, `value JSON` (company profile, return policy, loyalty rules, thresholds, AI settings). |
| `document_sequences` | PK(`location_id` NULLable→0 for global, `doc_type`, `fiscal_year`), `prefix`, `next_value`. Incremented under lock inside the document's transaction. |
| `audit_logs` | `user_id FK SET NULL`, `actor_type CK(user, system, agent)`, `action`, `entity_type`, `entity_id`, `changes JSON`, `location_id`, `ip_address`, `request_id`; IX(entity_type, entity_id), IX(created_at). Append-only. |

#### Tax

| Table | Key columns and constraints |
|---|---|
| `hsn_codes` | `code UQ` (4–8 digits), `description`, `is_active`. |
| `gst_slabs` | `hsn_code_id FK`, `min_unit_value` (inclusive), `max_unit_value` NULL (open-ended), `rate CK(0–28)`, `cess_rate` default 0, `effective_from`, `effective_to` NULL; CK(min < max); no overlapping ranges for the same HSN and date (service rule + test). |

#### Catalogue

| Table | Key columns and constraints |
|---|---|
| `brands` | `code UQ`, `name UQ`, `logo_path`, `is_active`. |
| `categories` | `name`, `code UQ`, `parent_id FK self RESTRICT NULL`, `path` (materialised, e.g. `/1/4/9/`, IX), `level`; `UQ(parent_id, name)`; cycle prevention in service. |
| `collections` | `code UQ`, `name`, `season CK(SS, AW, event, core)`, `year`, `start_date`, `end_date`, `is_active`. |
| `size_scales` | `code UQ`, `name`. |
| `sizes` | `size_scale_id FK CASCADE`, `code`, `label`, `sort_order`; `UQ(size_scale_id, code)`. |
| `colors` | `code UQ` (3–6 chars), `name UQ`, `hex CK(#RRGGBB)`, `color_family` (for analytics: blue, black…). |
| `units_of_measure` | `code UQ` (pcs, pair, set, m), `allows_decimal bool`. |
| `styles` | `style_code UQ`, `name` (IX), `brand_id FK`, `category_id FK`, `collection_id FK NULL`, `size_scale_id FK`, `hsn_code_id FK`, `uom_id FK`, `gender CK`, `material`, `fit`, `care`, `description`, `tags JSON`, `mrp`, `selling_price`, `status CK(draft, active, discontinued)`, `is_clearance`, `is_returnable`; CK(selling_price ≤ mrp), CK(prices ≥ 0). |
| `product_variants` | `style_id FK RESTRICT`, `size_id FK`, `color_id FK`, `sku UQ`, `barcode UQ`, `mrp_override` NULL, `price_override` NULL, `avg_cost Numeric(14,4) ≥ 0`, `last_cost`, `is_active`; `UQ(style_id, size_id, color_id)`; CK(price_override ≤ effective MRP) enforced in service (needs style MRP). IX(style_id). |
| `style_images` | `style_id FK CASCADE`, `color_id FK NULL`, `path`, `thumb_path`, `alt_text`, `sort_order`, `is_primary`. |
| `price_changes` | `style_id` or `variant_id` (one required, CK), `old_mrp/new_mrp`, `old_price/new_price`, `reason CK(markdown, correction, clearance, revision)`, `effective_from`, `status CK(scheduled, applied, cancelled)`, `approval_request_id FK NULL`, `applied_at`. |

#### Inventory

| Table | Key columns and constraints |
|---|---|
| `stock_levels` | `variant_id FK`, `location_id FK`, `on_hand ≥ 0`, `reserved ≥ 0`, CK(reserved ≤ on_hand), `in_transit_in ≥ 0`, `version`; **UQ(variant_id, location_id)**; IX(location_id). Available = on_hand − reserved. |
| `variant_location_settings` | `variant_id`, `location_id`, `min_qty`, `max_qty`, CK(min ≤ max); UQ(variant_id, location_id). |
| `stock_movements` | `variant_id FK`, `location_id FK`, `movement_type CK(opening, receipt, sale, return, transfer_out, transfer_in, adjustment, count_variance, write_off)`, `quantity` (signed, CK ≠ 0), `on_hand_after ≥ 0`, `unit_cost`, `reference_type`, `reference_id`, `reason`, `created_by_id`, `created_at`; IX(variant_id, location_id, created_at), IX(reference_type, reference_id). Append-only. |
| `stock_age_layers` | `variant_id`, `location_id`, `received_at`, `quantity_remaining ≥ 0`, `source_movement_id FK`; consumed FIFO by outbound movements; drives ageing (costing remains weighted-average). |
| `stock_adjustments` / `_lines` | Header: `number UQ`, `location_id`, `reason CK`, `status CK(draft, pending_approval, posted, cancelled)`, `notes`, `posted_at`, `approval_request_id`. Lines: `variant_id`, `quantity_change ≠ 0`, `unit_cost`; UQ(adjustment_id, variant_id). |
| `stock_counts` / `_lines` | Header: `number UQ`, `location_id`, `scope JSON` (brand/category filter), `status CK(draft, counting, review, posted, cancelled)`, `snapshot_at`. Lines: `variant_id`, `system_qty` (hidden in blind mode), `counted_qty NULL`, `variance` (computed at review); UQ(count_id, variant_id). |
| `stock_transfers` / `_lines` | Header: `number UQ`, `from_location_id`, `to_location_id`, CK(from ≠ to), `status CK(draft, dispatched, received, cancelled)`, `dispatched_at`, `received_at`, `source CK(manual, replenishment, ai_recommendation)`. Lines: `variant_id`, `qty_sent > 0`, `qty_received ≥ 0 NULL`, `discrepancy_reason`; UQ(transfer_id, variant_id). |

#### Purchasing

| Table | Key columns and constraints |
|---|---|
| `suppliers` | `code UQ`, `name`, `gstin`, `state_code`, contacts, `payment_terms_days ≥ 0`, `default_lead_time_days ≥ 0`, `is_active`. |
| `supplier_items` | `supplier_id`, `style_id`, `supplier_style_code`, `unit_cost`, `moq ≥ 0`, `pack_size ≥ 1`, `lead_time_days`, `is_preferred`; UQ(supplier_id, style_id). |
| `purchase_orders` | `number UQ`, `supplier_id`, `location_id` (delivery), `status CK(draft, pending_approval, approved, sent, partially_received, received, closed, cancelled)`, `order_date`, `expected_date`, `tax_mode CK(intra, inter)`, `subtotal`, `tax_total`, `total`, `source CK(manual, replenishment, ai_recommendation)`, `approval_request_id`. |
| `purchase_order_lines` | `purchase_order_id CASCADE`, `variant_id`, `qty_ordered > 0`, `qty_received ≥ 0`, CK(qty_received ≤ qty_ordered + tolerance via service), `unit_cost ≥ 0`, `gst_rate`, `line_total`; UQ(po_id, variant_id). |
| `goods_receipts` | `number UQ`, `purchase_order_id NULL`, `supplier_id`, `location_id`, `supplier_invoice_no`, `supplier_invoice_date`, `status CK(draft, posted, cancelled)`, `posted_at`. |
| `goods_receipt_lines` | `goods_receipt_id CASCADE`, `po_line_id NULL`, `variant_id`, `qty_received ≥ 0`, `qty_rejected ≥ 0`, `unit_cost`, `rejection_reason`. |

#### POS, payments, returns

| Table | Key columns and constraints |
|---|---|
| `register_sessions` | `register_id`, `opened_by_id`, `opened_at`, `opening_float ≥ 0`, `closed_by_id`, `closed_at`, `expected_cash`, `counted_cash`, `variance`, `denominations JSON`, `status CK(open, closed, approved)`, `approval_request_id`; **partial unique index: one `open` session per register** (PostgreSQL partial index; SQLite partial index supported too). |
| `cash_movements` | `session_id`, `type CK(paid_in, paid_out, safe_drop)`, `amount > 0`, `reason`, `created_by_id`. |
| `payment_methods` | `code UQ`, `name`, `kind CK(cash, upi, card, store_credit, loyalty, other)`, `requires_reference`, `is_active`, `sort_order`. |
| `sales` | `number UQ` (R7), `location_id`, `register_id`, `session_id`, `cashier_id`, `salesperson_id NULL`, `customer_id NULL`, `business_date`, `status CK(parked, completed, voided)`, `customer_gstin`, `place_of_supply`, `subtotal_mrp`, `discount_total`, `taxable_total`, `cgst_total`, `sgst_total`, `igst_total`, `round_off`, `grand_total`, `points_earned`, `points_redeemed`, `idempotency_key UQ`, `voided_by_id`, `void_reason`, `approval_request_id`; IX(location_id, business_date), IX(customer_id). |
| `sale_lines` | `sale_id CASCADE`, `line_no`, `variant_id`, `quantity > 0`, `mrp`, `unit_price` (incl. tax, before discounts), `discount_amount ≥ 0`, `net_amount` (incl. tax), `taxable_value`, `gst_rate`, `cgst`, `sgst`, `igst`, `hsn_code`, `unit_cost_at_sale` (for margin), `qty_returned ≥ 0`, CK(qty_returned ≤ quantity). |
| `sale_discounts` | `sale_id`, `sale_line_id NULL` (NULL = bill level), `promotion_id NULL`, `kind CK(promotion, coupon, manual, loyalty, employee)`, `amount > 0`, `approved_by_id NULL`. |
| `payments` | `sale_id NULL`, `return_id NULL` (CK exactly one), `method_id`, `direction CK(in, out)`, `amount > 0`, `tendered` (cash), `change_given`, `reference`, `status CK(captured, voided)`, `gateway_name`, `gateway_txn_id`, `session_id`, `created_at`. Append-only (void = status change + audit, only before session close). |
| `sales_returns` | `number UQ`, `original_sale_id`, `location_id`, `session_id`, `cashier_id`, `customer_id`, `reason CK(size_issue, defect, not_as_expected, changed_mind, other)`, `refund_mode CK(original, store_credit, exchange)`, `exchange_sale_id NULL FK sales`, `refund_total`, `tax_reversed`, `points_reversed`, `status CK(pending_approval, completed, rejected)`, `approval_request_id`. |
| `return_lines` | `return_id CASCADE`, `sale_line_id`, `quantity > 0`, `refund_amount ≥ 0`, `taxable_value`, `cgst`, `sgst`, `igst`, `disposition CK(restock, damaged)`. |
| `credit_notes` | `number UQ`, `customer_id`, `source_return_id`, `amount > 0`, `balance ≥ 0`, CK(balance ≤ amount), `expires_at`, `status CK(active, redeemed, expired, cancelled)`. |
| `parked_sales` | handled by `sales.status = parked` (no stock movement, expires end of day). |
| `daily_reconciliations` | `location_id`, `business_date`, UQ(location_id, business_date), `expected_by_method JSON`, `declared_by_method JSON`, `variance_total`, `status CK(open, submitted, approved)`, `approved_by_id`. |

#### Customers, loyalty, promotions

| Table | Key columns and constraints |
|---|---|
| `customers` | `mobile UQ` (E.164, IN default), `name`, `email`, `gender`, `birthday`, `anniversary`, `city`, `gstin`, `tier CK(silver, gold, platinum)`, `points_balance ≥ 0`, `marketing_consent`, `first_purchase_at`, `last_purchase_at`, `home_location_id`; IX(name). |
| `loyalty_transactions` | `customer_id`, `type CK(earn, redeem, reverse, expire, adjust)`, `points` (signed, ≠ 0), `balance_after ≥ 0`, `sale_id NULL`, `return_id NULL`, `expires_at NULL`, `reason`, `created_by_id`. Append-only; `customers.points_balance` must equal the sum (reconciliation test). |
| `customer_segment_snapshots` | `customer_id`, `as_of_date`, `recency_days`, `frequency`, `monetary`, `rfm_score`, `segment`; UQ(customer_id, as_of_date). Written by a deterministic job. |
| `promotions` | `code UQ`, `name`, `type CK(percent, amount, fixed_price, buy_x_get_y, bill_threshold, coupon)`, `value`, `buy_qty`, `get_qty`, `min_bill_amount`, `max_discount`, `coupon_code UQ NULL`, `usage_limit`, `per_customer_limit`, `starts_at`, `ends_at`, CK(starts_at < ends_at), `priority`, `stackable`, `status CK(draft, pending_approval, active, paused, ended)`, `all_locations`, `source CK(manual, ai_recommendation)`, `approval_request_id`. |
| `promotion_scopes` | `promotion_id CASCADE`, `scope_type CK(brand, category, collection, style, variant)`, `scope_id`, `is_exclusion`; UQ(promotion_id, scope_type, scope_id). |
| `promotion_locations` | PK(promotion_id, location_id). |

#### Analytics read models

| Table | Purpose |
|---|---|
| `sales_daily_facts` | PK(`business_date`, `location_id`, `variant_id`): `qty_sold`, `qty_returned`, `gross_sales`, `discounts`, `net_sales`, `tax`, `cogs`, `bills`. Updated in the same transaction as each sale/return (incremental), with a full rebuild command. Enables fast analytics and forecasting. |
| `inventory_daily_snapshots` | PK(`snapshot_date`, `location_id`, `variant_id`): `on_hand`, `value`. Nightly job; used for turnover, days of cover, stock-out detection. |

#### AI and approvals

| Table | Key columns and constraints |
|---|---|
| `agent_conversations` | `user_id`, `title`, `thread_id UQ` (LangGraph checkpoint thread), `archived`. |
| `agent_runs` | `conversation_id NULL` (NULL for scheduled runs), `user_id`, `trigger CK(chat, scheduled)`, `request_text`, `status CK(queued, running, completed, partial, failed, cancelled, timed_out)`, `mode CK(llm, deterministic)`, `provider`, `model`, `started_at`, `finished_at`, `input_tokens`, `output_tokens`, `final_response JSON`, `error`. |
| `agent_steps` | `run_id CASCADE`, `seq`, `agent CK(supervisor, sales, inventory, forecasting, replenishment, customer, pricing, audit, synthesizer)`, `step_type CK(plan, delegate, tool_call, llm_call, result, error, approval)`, `tool_name`, `input JSON` (redacted), `output JSON` (truncated), `status`, `latency_ms`, `tokens`; IX(run_id, seq). Append-only. |
| `ai_recommendations` | `run_id`, `agent`, `type CK(purchase_order, stock_transfer, markdown, promotion, stock_count, replenishment_settings, investigation)`, `title`, `summary`, `rationale`, `evidence JSON`, `assumptions JSON`, `confidence CK(0–1)`, `expected_impact JSON`, `proposed_action JSON` (validated against the action schema), `location_id`, `status CK(open, submitted_for_approval, approved, rejected, executed, expired, dismissed)`, `approval_request_id`. |
| `approval_requests` | `action_type`, `payload JSON`, `payload_hash`, `origin CK(user, ai_recommendation, system)`, `recommendation_id NULL`, `requested_by_id`, `location_id`, `required_role`, `status CK(pending, approved, rejected, expired, executed, failed, cancelled)`, `decided_by_id`, `decided_at`, `decision_note`, `executed_entity_type`, `executed_entity_id`, `execution_error`, `expires_at`; IX(status, location_id). |

### 5.4 Key indexes

SKU, barcode, style code and mobile (unique); `styles.name`; `stock_levels(location_id)`;
`stock_movements(variant_id, location_id, created_at)`; `sales(location_id, business_date)`;
`sales(customer_id)`; `sale_lines(variant_id)`; `sales_daily_facts` PK covers date-range scans;
`approval_requests(status, location_id)`; `audit_logs(entity_type, entity_id)`; all foreign keys.

---

## 6. Inventory and stock-movement lifecycle

### 6.1 Single write path

```
Document service (GRN, sale, return, transfer, adjustment, count)
      │  validates document state, permissions, location scope
      ▼
InventoryService.apply(movements[], context)        ← one DB transaction with the document
      1. lock/load stock_levels rows (sorted by id to avoid deadlocks)
      2. validate: no on_hand < 0, no available < 0 (A4), decimal precision per UoM (A5)
      3. update on_hand / reserved / in_transit_in, bump version
      4. update weighted-average cost on inbound purchase receipts (A3)
      5. add / consume FIFO stock_age_layers
      6. insert stock_movements rows with on_hand_after and unit_cost
      7. update sales_daily_facts for sale/return movements
      8. write audit entry
   any failure → whole document transaction rolls back
```

### 6.2 Movement rules

| Event | Movement(s) | Effect |
|---|---|---|
| Opening balance (import) | `opening` +q | on_hand += q; age layer at import date |
| Goods receipt posted | `receipt` +q at unit cost | on_hand += q; avg_cost = (Σon_hand × avg + q × cost) / (Σon_hand + q) across all locations; age layer |
| POS sale completed | `sale` −q at avg cost | on_hand −= q (available must cover); age layers consumed; `unit_cost_at_sale` stored |
| Return – restock | `return` +q at original sale cost | on_hand += q; age layer (dated original receipt approximated as return date) |
| Return – damaged | `return` +q then `write_off` −q | net zero sellable; recorded loss |
| Transfer dispatched | `transfer_out` −q at source | source on_hand −= q; destination in_transit_in += q |
| Transfer received | `transfer_in` +q_received at destination | destination on_hand += q_received, in_transit_in −= q_sent; difference → discrepancy approval → `write_off` or corrective movement |
| Adjustment posted | `adjustment` ±q | after approval if above threshold |
| Count posted | `count_variance` ±(counted − system at snapshot ± movements since snapshot) | sales during counting handled by snapshot + delta |
| Reservation | no movement | `reserved` changes for future channels (e.g. customer holds); POS sales are immediate |

Costs on transfers are unchanged (company-wide weighted average). Reconciliation invariant:
`Σ stock_movements.quantity = stock_levels.on_hand` for each (variant, location), and
`Σ age_layers.quantity_remaining = on_hand`.

---

## 7. POS transaction lifecycle

### 7.1 Register session

```
[closed] --open(float, counted by denomination)--> [open]
[open] --paid-in / paid-out / safe-drop / X-report--> [open]
[open] --close(denomination count)--> expected = float + cash sales − cash refunds + paid-in − paid-out − drops
         variance ≤ ₹100 → [closed]       variance > ₹100 → [closed, pending approval] → manager → [approved]
Z-report generated on close; a register cannot open a new session while one is open.
```

### 7.2 Sale

```
1. Cashier logs in (password or POS PIN) → selects register → session must be open.
2. Scan / search → add variant → client calls POST /pos/cart/price (stateless) on every change.
   Server returns authoritative lines: price ≤ MRP, promotions applied (R10), manual discounts
   validated (R9), GST slab per line (R6), totals, round-off, loyalty redeemable, warnings
   (low stock, clearance = final sale, discount needs override).
3. Optional: attach customer (mobile), apply coupon, redeem points/credit note, park bill.
4. Tender: one or more payments; Σ payments = grand total (cash may exceed → change).
5. POST /pos/sales with Idempotency-Key:
     re-price on server (client totals ignored) → validate stock → one transaction:
     sale + lines + discounts + payments + InventoryService(sale) + LoyaltyService(earn/redeem)
     + credit-note redemption + facts + invoice number + audit
   Retried request with the same key returns the original sale (no duplicate).
6. Receipt (80 mm) / A4 GST invoice rendered from stored data; reprint any time.
7. Void: same session only, before close, manager approval; reverses stock, payments, loyalty.
```

### 7.3 Tax calculation (tax-inclusive)

For each line: `net = unit_price × qty − line discount − allocated bill discount` (bill discounts
allocated pro rata by net value). Per-piece value = net / qty → GST slab for HSN on the business date
→ `taxable = net / (1 + rate)` → `tax = net − taxable` → split CGST/SGST equally (intra-state) or IGST.
Rounded per line to paise; invoice grand total rounded to the rupee with a `round_off` amount.
All in one `tax` module with exhaustive unit tests (slab boundaries, discounts crossing a slab, returns).

### 7.4 Returns, refunds and exchanges

```
1. Find original sale by invoice number / receipt barcode (or customer history).
2. Select lines and quantities (≤ sold − already returned); policy checks: within 30 days,
   returnable style, not clearance (R11).
3. Server calculates refund per line from what was actually paid (including allocated bill
   discount and tax), points to reverse, and refund options.
4. Approval needed? (no invoice, amount > ₹10,000, outside window by override) → approval request.
5. Complete in one transaction: return + lines + InventoryService(return / write_off) +
   refund payment(s) to original method or credit note + loyalty reversal + facts + audit.
   Cash refund limited to drawer cash.
6. Exchange: return + new sale in one request/transaction; net difference collected or refunded.
```

### 7.5 Daily reconciliation

Per store and business date: expected totals per payment method (from payments), declared cash
from closed sessions, entered card/UPI settlement totals → variance per method → store manager
submits → approval if variance above threshold. Sessions must be closed before submission.

---

## 8. Multi-agent AI architecture

### 8.1 Principles

1. **Supervisor pattern** with LangGraph: one central Retail Supervisor plans and delegates; specialists
   never call each other directly — collaboration happens through the supervisor and shared state.
2. **Numbers come from tools, not from the model.** Every figure in an answer is produced by a
   deterministic query/analytics function; the LLM interprets, combines and explains.
3. **Agents are read-only.** They can only read through permission-checked query tools and create
   *recommendations*. Business changes happen only when a human approves and a deterministic service
   executes (§9).
4. **Structured outputs everywhere** (Pydantic), validated before anything is stored or shown.
5. **Graceful degradation:** without an LLM, the system still routes requests and returns
   deterministic analyses with templated explanations.

### 8.2 Graph

```
                 ┌────────────┐
   request ───▶  │  guard     │  auth context, rate/budget limit, input length, PII policy
                 └─────┬──────┘
                       ▼
                 ┌────────────┐  structured SupervisorPlan: intent, steps[{agent, task, depends_on}],
          ┌────▶ │ supervisor │  clarification_needed?
          │      └─────┬──────┘
          │            ▼ (LangGraph Send → parallel for independent steps)
          │   ┌────────┴─────────┬──────────────┬─────────────┬──────────────┬───────────┬──────────┐
          │   ▼                  ▼              ▼             ▼              ▼           ▼          ▼
          │ sales          inventory     forecasting   replenishment    customer     pricing     audit
          │ (ReAct subgraph per agent: LLM ↔ allowed tools, max N tool calls, AgentResult output)
          │   └────────┬─────────┴──────────────┴─────────────┴──────────────┴───────────┴──────────┘
          │            ▼
          │      ┌────────────┐  supervisor reviews results: more work needed? (e.g. forecast → replenishment)
          └──────│  review    │  max 3 rounds
                 └─────┬──────┘
                       ▼
                 ┌────────────┐  FinalResponse; recommendations validated against action schemas and
                 │ synthesize │  persisted by the orchestrator (not by the LLM)
                 └─────┬──────┘
                       ▼
                 ┌────────────┐  if the user clicks "Request approval": approval request created (§9)
                 │   END      │
                 └────────────┘
```

Clarification: if the plan sets `clarification_needed`, the graph uses a LangGraph **interrupt** to ask
the user (e.g. "Which store?") and resumes on the same thread. Conversations are persisted with the
LangGraph checkpointer (SQLite saver in development, PostgreSQL saver in production).

### 8.3 Shared workflow state

```python
class RetailState(TypedDict):
    run_id: int
    user: UserContext            # id, role, permitted location_ids, permissions (immutable)
    request: str
    messages: Annotated[list[AnyMessage], add_messages]
    plan: SupervisorPlan | None
    round: int                   # review loop counter
    agent_results: Annotated[dict[AgentName, AgentResult], merge_dicts]
    shared_context: dict         # e.g. forecast_id produced by forecasting, consumed by replenishment
    recommendations: list[Recommendation]
    errors: list[AgentError]
    mode: Literal["llm", "deterministic"]
    final: FinalResponse | None
```

### 8.4 Structured outputs (Pydantic)

* `SupervisorPlan` — `intent`, `steps: list[PlanStep{agent, task, depends_on, required_inputs}]`,
  `clarification_needed: str | None`.
* `AgentResult` — `agent`, `summary`, `findings: list[Finding{title, detail, metrics: dict, evidence_refs}]`,
  `recommendations: list[Recommendation]`, `data_coverage` (period, locations, rows), `limitations`,
  `confidence: float`.
* `Recommendation` — `type`, `title`, `rationale`, `expected_impact`, `confidence`, `evidence_refs`,
  `proposed_action: ProposedAction | None` (discriminated union: `DraftPurchaseOrder`, `StockTransfer`,
  `Markdown`, `Promotion`, `StockCount`, `MinMaxUpdate`, `Investigation`).
* `FinalResponse` — `answer` (markdown), `key_metrics`, `agent_contributions`, `recommendations`,
  `reasoning_summary` (a concise explanation of how the conclusion was reached — not raw model reasoning),
  `assumptions`, `limitations`.

Invalid model output → one automatic repair attempt with the validation error → otherwise the step is
marked failed and the run continues with the remaining agents (`partial`).

### 8.5 Agents, responsibilities and tools

All tools are **read-only** except proposal tools (marked ✎), which only create an in-state
`Recommendation` object — never a database business record.

| Agent | Responsibility | Tools | Minimum role / data scope |
|---|---|---|---|
| **Retail Supervisor** | Interpret request, plan, delegate, resolve dependencies, request clarification, consolidate | `list_agents`, `get_business_calendar`, `resolve_locations`, `resolve_products` | Any authenticated user; plan filtered to agents the user may use |
| **Sales Intelligence** | Revenue trends, store/brand/category/style performance, size/colour mix, best/slow sellers, period comparison | `sales_summary`, `sales_by_dimension`, `top_products`, `slow_movers`, `size_colour_mix`, `compare_periods`, `hourly_sales` | Analyst, managers; cashier: own store, no cost/margin |
| **Inventory Intelligence** | Stock position, availability, broken size runs, ageing, dead stock, discrepancies, in-transit | `stock_position`, `size_availability`, `inventory_ageing`, `dead_stock`, `count_variances`, `transfer_discrepancies`, `stock_cover` | Inventory/store managers, analyst |
| **Demand Forecasting** | Forecast demand per style/variant/size/colour/location with seasonality and events | `sales_timeseries`, `seasonality_profile`, `run_forecast` (Holt-Winters / Croston-TSB / seasonal naive, chosen by backtest), `forecast_accuracy` | Managers, analyst |
| **Replenishment** | Reorder quantities, supplier grouping, allocation across stores, transfers from overstocked locations | `stock_position`, `open_orders`, `supplier_terms`, `compute_reorder` (R17), `compute_allocation` (size-curve aware), ✎`propose_purchase_order`, ✎`propose_transfer`, ✎`propose_min_max` | Purchase/inventory managers |
| **Customer Intelligence** | Segments, repeat rate, cohort retention, loyalty usage, churn risk, preferences | `rfm_segments`, `repeat_purchase_stats`, `cohort_retention`, `loyalty_summary`, `customer_profile` (masked) | Store managers, analyst; PII masked |
| **Pricing & Promotion** | Margins, discount depth, promotion uplift, markdown candidates, price-band analysis | `margin_analysis`, `promotion_performance`, `discount_effectiveness`, `markdown_candidates` (ageing × sell-through), `price_band_mix`, ✎`propose_markdown`, ✎`propose_promotion` | Store managers (own stores), admin; cost data restricted |
| **Retail Audit & Anomaly** | Unusual sales, voids, refunds, discounts, cash variances, stock discrepancies, after-hours activity | `transaction_anomalies` (rules + robust z-score/MAD per cashier/store), `cash_variances`, `void_return_patterns`, `discount_overrides`, `stock_discrepancy_trend`, ✎`propose_stock_count`, ✎`flag_for_investigation` | Admin, store managers (own stores) |

Example collaborations (through the supervisor and `shared_context`):
* "What should we reorder for Diwali at our Bengaluru stores?" → Forecasting → Inventory → Replenishment → (Pricing for margin check) → synthesis with draft-PO and transfer recommendations.
* "Why did Store 2 margins drop last month?" → Sales ∥ Pricing ∥ Audit → synthesis.
* "Which customers should we target for the winter collection?" → Customer ∥ Sales (category affinity).

### 8.6 Tool gateway (access to validated business APIs)

* Tools call the **same query services used by the REST API**, in-process (no HTTP hop), through a
  `ToolGateway` that applies: tool allowlist per agent ∩ user's role permissions ∩ user's location scope;
  Pydantic input validation; row/period limits (e.g. max 24 months, max 500 rows); per-tool timeout (10 s);
  output size truncation; PII masking (R21); a trace entry per call.
* The gateway uses a **read-only database session** (SQLite `mode=ro` URI connection; PostgreSQL
  `SET TRANSACTION READ ONLY`, ideally a read-only DB role). The AI package has no import path to write
  services (enforced by an import-linter test).
* Data returned from the database (product names, notes) is wrapped as data, never as instructions.

### 8.7 LLM provider configuration

* `LLM_PROVIDER` (`anthropic | openai | google | ollama | none`), `LLM_MODEL`, optional
  `LLM_FALLBACK_PROVIDER/MODEL`, `LLM_TIMEOUT_SECONDS`, `LLM_MAX_TOKENS_PER_RUN`, `AI_DAILY_TOKEN_BUDGET_PER_USER`.
  API keys only from environment/secret store (`ANTHROPIC_API_KEY`, …); never in code, DB or logs.
* Provider factory returns a LangChain chat model with tool calling and structured output support;
  a startup health check marks the provider `available/unavailable`.
* Admin settings page shows provider status (never the key) and allows choosing among configured providers.

### 8.8 Reliability: timeouts, errors, unavailable providers

| Situation | Behaviour |
|---|---|
| Tool slow or failing | 10 s timeout, one retry for transient DB lock; error returned to the agent as a structured tool error |
| Agent exceeds 60 s or 8 tool calls | Agent stopped; partial result marked; run continues |
| Whole run exceeds 180 s | Cancelled; status `timed_out`; partial results shown |
| LLM transient error / rate limit | Exponential backoff (3 tries) → fallback provider if configured |
| LLM unavailable (circuit breaker open) | **Deterministic mode:** keyword/intent classifier picks agents; each agent runs its standard analysis tools and returns a templated summary; UI shows "AI narrative unavailable – showing calculated results" |
| Invalid structured output | One repair attempt; then step failed, run `partial` |
| Token budget exceeded | Request refused with a clear message |

### 8.9 Safety and authorisation controls

* **No direct mutations:** no agent tool writes business tables; proposal tools only produce
  `Recommendation` objects; the orchestrator stores validated recommendations in `ai_recommendations`.
* **Execution only through approval:** an approved request is executed by the corresponding deterministic
  service as the **approving user**, with RBAC, location scope, validation, transaction and audit (§9).
* **Least privilege:** each agent has a fixed tool allowlist; effective permissions are the intersection
  with the requesting user's role and locations — an agent can never see more than the user can.
* **Prompt-injection resistance:** system prompts state that tool data is untrusted; even a successful
  injection cannot gain write access or more data, because enforcement is in the gateway, not the prompt.
* **Privacy:** PII masking before the LLM; traces store redacted inputs; optional external tracing (e.g.
  LangSmith) off by default.
* **Audit:** every run, step, recommendation, approval and execution is logged (`actor_type = agent`
  for recommendations; `user` for approvals and executions).

### 8.10 Execution logs, traces and explanations

* `agent_runs` / `agent_steps` store plan, delegations, tool calls (inputs/outputs, latency), LLM calls
  (tokens, latency), results and errors.
* **Live status** via Server-Sent Events: `run.started`, `agent.started`, `tool.called`, `agent.completed`,
  `agent.failed`, `run.completed` — the UI shows a timeline per agent.
* **Explanations:** each recommendation shows rationale, the figures it relies on (linked to the tool
  outputs in the trace), assumptions, confidence and expected impact; the final answer includes a
  concise reasoning summary. Admins can open the full trace.

### 8.11 Deterministic analytics used by agents

| Capability | Method |
|---|---|
| Forecasting | Weekly series per style × location (and variant via size/colour share); model chosen by rolling backtest among seasonal naive, Holt-Winters (statsmodels), Croston/TSB for intermittent demand; event uplift factors from past collections; prediction intervals |
| Size curve | Historical share of sales per size per category/store, smoothed |
| Reorder | R17 with service-level safety stock (z × σ × √lead time), MOQ and pack rounding |
| Allocation | Store demand share × size curve, minimum display quantity, available warehouse stock |
| RFM / segments | Quintile scoring over 12 months, segment rules |
| Markdown candidates | Age > 90 days and sell-through below target and weeks of cover above threshold |
| Anomalies | Rules (voids/refunds after close, discounts above limit, repeated refunds to same customer, cash variance) + robust z-score (MAD) per cashier vs store peers |

### 8.12 Scheduled insight runs

Daily anomaly scan (06:00 IST), weekly replenishment review (Monday 07:00), weekly markdown review —
results appear as recommendations in the Approvals inbox and an "AI insights" dashboard card.

---

## 9. Human-in-the-loop approval architecture

### 9.1 One approval engine for humans and AI

`ApprovalService` handles every approval: AI recommendations and human operations above thresholds
(manual discount override, cash variance, large adjustments, transfer discrepancies, returns needing
approval, price changes, promotions, purchase orders above value limit).

### 9.2 Lifecycle

```
recommendation (open) ──user clicks "Request approval"──▶ approval_request (pending)
   payload = validated ProposedAction (+ payload_hash), required_role and location from rules
pending ──approve (authorised user, optional edits re-validated)──▶ approved
        ──▶ ActionExecutor re-validates against CURRENT data (stock, prices, document states)
             ├─ OK  ──▶ domain service executes in one transaction ──▶ executed (+ link to created entity)
             └─ stale/invalid ──▶ failed (reason shown; nothing changed)
pending ──reject (note)──▶ rejected        pending ──timeout (default 7 days)──▶ expired
```

### 9.3 Rules

| Action | Executed as | Approver role |
|---|---|---|
| Draft purchase order (AI) | Creates PO in **draft** (normal PO approval still applies) | Purchase manager |
| Stock transfer (AI/replenishment) | Creates transfer in **draft** | Inventory manager / store manager of source |
| Markdown / price change | Scheduled `price_change` applied at effective time | Store manager (own stores) / admin for all-store |
| Promotion | Promotion created in **active/scheduled** state | Store manager / admin |
| Stock count | Count document created in **draft** | Inventory / store manager |
| Min/max update | Settings updated | Inventory manager |
| Investigation | Task record and notification (no data change) | Admin / store manager |
| Human overrides (discount, variance, adjustment, return) | Original operation completes | Store manager (not the requester — four-eyes) |

* Approvers must hold the required role **and** location access.
* Edits at approval time are re-validated with the same schema; the audit log stores both versions.
* Execution is idempotent (`approval_request_id` unique on the created entity).

---

## 10. API structure (`/api/v1`)

Conventions: JSON with `snake_case`; decimals as strings; list endpoints
`?page&page_size&sort&q&filters` → `{items, total, page, page_size}`; errors
`{error: {code, message, details, request_id}}`; state changes as explicit action endpoints;
`Idempotency-Key` header on POS checkout/returns and approval execution; optimistic concurrency via `version`.

| Area | Endpoints |
|---|---|
| System | `GET /health`, `GET /settings`, `PATCH /settings` |
| Auth | `POST /auth/login`, `POST /auth/pin-login`, `POST /auth/refresh`, `POST /auth/logout`, `GET /auth/me`, `POST /auth/change-password` |
| Users | `GET/POST /users`, `GET/PATCH /users/{id}`, `POST /users/{id}/reset-password`, `PUT /users/{id}/locations` |
| Locations | `GET/POST /locations`, `GET/PATCH /locations/{id}`, `GET/POST /locations/{id}/registers`, `PATCH /registers/{id}` |
| Tax | `GET/POST /tax/hsn-codes`, `GET/POST /tax/hsn-codes/{id}/slabs`, `PATCH /tax/slabs/{id}`, `POST /tax/preview` |
| Catalogue | `/brands`, `/categories` (tree), `/collections`, `/size-scales` (+sizes), `/colors`, `/uoms` — CRUD + archive |
| Styles | `GET/POST /styles`, `GET/PATCH /styles/{id}`, `POST /styles/{id}/variants/generate` (matrix), `GET /styles/{id}/matrix?location_id`, `POST /styles/{id}/images`, `PATCH/DELETE /style-images/{id}`, `POST /styles/import`, `GET /styles/export` |
| Variants | `GET /variants` (search), `GET/PATCH /variants/{id}`, `GET /variants/lookup?barcode=`, `GET /variants/{id}/stock`, `GET /variants/{id}/movements`, `POST /labels` (printable barcode labels) |
| Pricing | `GET/POST /price-changes`, `POST /price-changes/{id}/cancel` |
| Inventory | `GET /inventory/stock`, `GET /inventory/movements`, `GET /inventory/low-stock`, `GET /inventory/ageing`, `GET /inventory/dead-stock`, `GET /inventory/reconciliation` (admin), `PUT /inventory/settings` (min/max) |
| Adjustments | `GET/POST /adjustments`, `GET/PATCH /adjustments/{id}`, `POST …/submit`, `POST …/post`, `POST …/cancel` |
| Stock counts | `GET/POST /stock-counts`, `GET /stock-counts/{id}`, `POST …/start`, `PUT …/lines` (scan/enter), `POST …/review`, `POST …/post`, `POST …/cancel` |
| Transfers | `GET/POST /transfers`, `GET/PATCH /transfers/{id}`, `POST …/dispatch`, `POST …/receive`, `POST …/cancel` |
| Suppliers | `GET/POST /suppliers`, `GET/PATCH /suppliers/{id}`, `GET/PUT /suppliers/{id}/items`, `GET /suppliers/{id}/performance` |
| Purchasing | `GET/POST /purchase-orders`, `GET/PATCH /purchase-orders/{id}`, `POST …/submit`, `POST …/approve`, `POST …/send`, `POST …/close`, `POST …/cancel`; `GET/POST /goods-receipts`, `POST /goods-receipts/{id}/post`; `GET /replenishment/suggestions`, `POST /replenishment/create-orders` |
| Customers | `GET/POST /customers`, `GET/PATCH /customers/{id}`, `GET /customers/lookup?mobile=`, `GET /customers/{id}/purchases`, `GET /customers/{id}/returns`, `GET /customers/{id}/loyalty`, `POST /customers/{id}/loyalty/adjust`, `GET /customers/{id}/credit-notes`, `GET /customers/segments` |
| Promotions | `GET/POST /promotions`, `GET/PATCH /promotions/{id}`, `POST …/activate`, `POST …/pause`, `POST …/end`, `GET /promotions/{id}/performance` |
| POS | `GET /pos/registers/available`, `POST /pos/sessions/open`, `GET /pos/sessions/current`, `POST /pos/sessions/{id}/cash-movements`, `GET /pos/sessions/{id}/x-report`, `POST /pos/sessions/{id}/close`, `GET /pos/sessions/{id}/z-report`; `POST /pos/cart/price`; `POST /pos/sales`, `GET /pos/sales`, `GET /pos/sales/{id}`, `POST /pos/sales/park`, `GET /pos/sales/parked`, `POST /pos/sales/{id}/void`; `GET /pos/sales/{id}/receipt`, `GET /pos/sales/{id}/invoice`; `POST /pos/returns/quote`, `POST /pos/returns`, `POST /pos/exchanges`; `GET /pos/payment-methods`; `POST /pos/payments/gateway/webhook` (optional adapter) |
| Reconciliation | `GET /reconciliation/daily?location_id&date`, `POST /reconciliation/daily/{id}/submit`, `POST …/approve` |
| Analytics | `GET /analytics/{revenue, sales-by-dimension, size-colour, best-sellers, slow-movers, turnover, margin, discounts, promotions, seasonal, cashiers, suppliers}` with `?from&to&location_id&brand_id&category_id&collection_id&granularity&format=csv` |
| Dashboard | `GET /dashboard/summary`, `GET /dashboard/charts` |
| AI | `GET /ai/status`, `GET /ai/agents`, `GET/POST /ai/conversations`, `GET/DELETE /ai/conversations/{id}`, `POST /ai/conversations/{id}/messages` (starts run), `GET /ai/runs/{id}`, `GET /ai/runs/{id}/events` (SSE), `POST /ai/runs/{id}/resume` (clarification), `POST /ai/runs/{id}/cancel`, `GET /ai/runs/{id}/trace`, `GET /ai/recommendations`, `GET /ai/recommendations/{id}`, `POST /ai/recommendations/{id}/request-approval`, `POST /ai/recommendations/{id}/dismiss` |
| Approvals | `GET /approvals`, `GET /approvals/{id}`, `POST /approvals/{id}/approve`, `POST /approvals/{id}/reject`, `POST /approvals/{id}/cancel` |
| Audit | `GET /audit-logs` |

OpenAPI docs at `/api/docs` (disabled in production unless enabled). Endpoint-level permissions are
defined in one matrix module and tested per role.

### 10.1 Role permission summary

| Capability | Admin | Store Mgr | Inventory Mgr | Purchase Mgr | Cashier | Analyst |
|---|---|---|---|---|---|---|
| Users, settings, tax, locations | ✔ | – | – | – | – | – |
| Catalogue & pricing | ✔ | view, price change (own) | view | ✔ | view | view |
| Inventory view | ✔ | own | ✔ | ✔ | own store | ✔ |
| Adjustments / counts / transfers | ✔ | own | ✔ | – | – | – |
| Purchasing & suppliers | ✔ | view | receive | ✔ | – | view |
| POS sell / return | ✔ | ✔ | – | – | ✔ (own store) | – |
| Overrides, voids, session approvals | ✔ | own | – | – | – | – |
| Customers & loyalty | ✔ | ✔ | – | – | lookup/create | view (masked) |
| Promotions | ✔ | own stores | – | view | – | view |
| Analytics (cost & margin) | ✔ | own stores | stock only | purchase | – | ✔ |
| AI assistant | ✔ | ✔ | ✔ | ✔ | – (configurable) | ✔ |
| Approvals | ✔ | own scope | own scope | own scope | – | – |
| Audit log, AI traces | ✔ | – | – | – | – | – |

---

## 11. Frontend modules and navigation

### 11.1 Application structure

* Two layouts: **Back office** (sidebar + top bar + content) and **POS** (full-screen, no sidebar,
  large touch targets, keyboard shortcuts: F2 search, F4 customer, F8 pay, F9 park, Esc cancel).
* Access token in memory, refresh via httpOnly cookie; TanStack Query for server state; list filters in the URL;
  permission map mirrored from the backend for hiding actions (backend still enforces).
* Location switcher in the top bar for users with several locations.
* Shared UI kit (Tailwind): Button, Input, Select, Combobox, DataTable, Modal, Drawer, ConfirmDialog, Tabs,
  Badge, StatCard, Toasts, Skeleton, EmptyState, ErrorBoundary, **SizeColourMatrix** (editable grid),
  **BarcodeInput** (scanner-aware), **MoneyInput**, **DenominationCounter**, **AgentTimeline**, **RecommendationCard**.
* Printing: receipt (80 mm) and invoice (A4) print stylesheets; barcode labels (JsBarcode).
* Charts: Recharts with a consistent palette; lucide-react icons.

### 11.2 Navigation

```
/login · /pos/login (PIN)
/                          Dashboard (KPIs, revenue chart, store comparison, alerts, AI insights)
POS
  /pos                     Register selection → session open → selling screen
  /pos/returns             Returns & exchanges
  /pos/session             X/Z reports, cash movements, close register
Catalogue
  /styles  /styles/new  /styles/:id (overview · variants matrix · images · stock by store · price history)
  /brands  /categories  /collections  /attributes (size scales, colours, UoM)  /labels
Inventory
  /inventory (stock matrix by store)  /inventory/movements  /inventory/ageing  /inventory/low-stock
  /transfers  /adjustments  /stock-counts (count entry screen with scanner)
Purchasing
  /purchase-orders  /goods-receipts  /replenishment  /suppliers  /suppliers/:id (performance)
Sales & Customers
  /sales (bill history)  /returns  /customers  /customers/:id (history · loyalty · credit notes)  /segments
  /promotions  /price-changes  /reconciliation
Analytics
  /analytics/{revenue, products, size-colour, margin, inventory, promotions, seasonal, staff, suppliers}
AI
  /ai                      Assistant: conversations · chat · agent timeline · recommendation cards
  /ai/recommendations      All recommendations with status
  /approvals               Approvals inbox (AI + human requests), detail with evidence and payload diff
Administration
  /admin/users  /admin/locations  /admin/registers  /admin/tax  /admin/payment-methods
  /admin/settings  /admin/ai (provider status, budgets, schedules)  /admin/audit-log  /admin/ai-traces
/profile · 404
```

### 11.3 AI assistant interface

* Conversation list; chat with suggested prompts by role; streaming status timeline (which agents are
  running, tools called, durations, failures).
* Answer panel: summary, key-metric chips, charts rendered from returned metric data, per-agent
  contribution tabs, "How this was reached" (reasoning summary, assumptions, data coverage, confidence).
* Recommendation cards: impact, confidence, evidence, proposed action preview (e.g. PO lines in a size grid)
  with **Request approval** / **Dismiss**; status chip updates (pending → approved → executed).
* Clear banner when running in deterministic mode or with partial results.

---

## 12. Security requirements

| Area | Measures |
|---|---|
| Authentication | Argon2id; passwords ≥ 10 chars; 15-min access JWT; 7-day rotating refresh token (httpOnly, Secure, SameSite=Strict) with reuse detection; POS PIN (6 digits, Argon2, lockout) only valid together with an open register session on a trusted register |
| Brute force | Lockout after 5 failures for 15 min; per-IP rate limit on login, PIN and AI endpoints |
| Authorisation | Deny by default; permission matrix + location scope on every route and every AI tool; tests per role |
| Four-eyes | Overrides and approvals cannot be decided by the requester |
| Input validation | Pydantic with `extra="forbid"`, length limits, decimal bounds, GSTIN/HSN/mobile validators |
| Injection | ORM-only parameterised queries; whitelisted sort/filter fields; CSV export formula escaping |
| XSS / clickjacking | React escaping, no raw HTML (AI markdown rendered with a sanitising renderer), CSP, X-Frame-Options DENY |
| AI-specific | Read-only DB session for tools; tool allowlists; no secrets or PII in prompts; output validation; token budgets; prompt-injection test suite |
| Secrets | Environment variables only (`SECRET_KEY`, DB URL, LLM keys); refuse to start in production with defaults; keys never logged or returned |
| Files | Image type sniffing, size limits, re-encoding via Pillow, random file names, served with safe headers |
| Payments | No card data stored (only last 4 + approval code); gateway webhook signature verification if enabled |
| Privacy | Customer PII visible only to permitted roles; masked in AI and analyst views; consent flag respected |
| Supply chain | Lockfiles; `pip-audit`, `npm audit` in CI |
| Audit | Logins, role changes, overrides, voids, refunds, price changes, approvals, AI runs |

## 13. Data integrity requirements

1. Database constraints (NOT NULL, UNIQUE, CHECK, FK) on every table as the last line of defence.
2. Single write paths: InventoryService (stock), PaymentService (payments), LoyaltyService (points),
   ApprovalService (approvals); all in the caller's transaction.
3. Append-only ledgers: stock movements, payments, loyalty transactions, audit logs, agent steps.
4. State machines for every document; invalid transitions → 409; completed documents immutable
   (corrections through new documents).
5. Server-side recalculation of prices, discounts, taxes and totals; client values ignored.
6. Selling price ≤ MRP; discounts bounded; GST slab resolution deterministic and tested at boundaries.
7. Idempotent POS checkout, returns and approval execution.
8. Optimistic locking on stock and editable documents; row locks on PostgreSQL.
9. Document numbering gap-free per store/type/FY, allocated inside the transaction.
10. Reconciliation checks (admin endpoint + nightly job + tests): stock ledger = stock levels;
    age layers = on hand; loyalty ledger = customer balance; payments = sale totals;
    credit-note balances = issued − redeemed; daily facts = raw sales.
11. AI recommendations re-validated against current data before execution.

## 14. Testing strategy

| Level | Tool | Focus |
|---|---|---|
| Unit | pytest | Tax engine (slabs, inclusive maths, rounding), promotion engine, pricing rules, WAC, FIFO ageing, loyalty, refund allocation, sequences, forecasting/RFM/anomaly functions on fixed datasets |
| Service / integration | pytest | Every document lifecycle; rollback on failure; concurrency (two checkouts for the last unit); reconciliation invariants after randomised operation sequences (property-style) |
| API | pytest + TestClient | All endpoints: validation, 404/409, pagination, role × location permission matrix |
| Migrations | pytest + Alembic | Upgrade on empty DB = models; downgrade/upgrade round trip; same suite on PostgreSQL in CI |
| AI graph | pytest with scripted fake chat models | Routing for representative intents, parallel delegation, supervisor review loop, structured-output repair, timeouts, provider failure → deterministic mode, budget enforcement |
| AI safety | pytest | Agents cannot reach write services (import-linter + runtime check), read-only session rejects writes, cashier cannot obtain margin data, prompt-injection fixtures in product names/notes, recommendations never mutate data before approval |
| AI quality (optional, not in CI) | Evaluation set of ~40 retail questions run against a real provider; checks agent selection, tool use, numeric fidelity (answers match tool outputs) |
| Frontend unit/component | Vitest + RTL + MSW | UI kit, matrix editor, POS cart and payment flows, forms, permission gating, AI timeline rendering from SSE fixtures |
| End-to-end | Playwright (Chromium) | Login; create style with matrix; receive PO; sell with split payment and promotion; return and exchange; close register; transfer; approve AI recommendation (fake LLM); role restrictions |
| Non-functional | scripts | Performance (POS endpoints, analytics on seeded 1-year dataset), accessibility checks (axe in Playwright), dependency audits |

Coverage targets: backend ≥ 85% (services and tax/promotion engines ≥ 95%), frontend ≥ 70%.
A checklist item is marked done only when implemented, tested, and checked in a running build.

## 15. Risks and mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| GST rules change or seed rates wrong | Incorrect invoices | Rates are data with effective dates; slab engine tested; owner/tax-advisor sign-off before go-live (R6) |
| SQLite write contention with several stores billing | Slow/locked checkouts | Short transactions, `BEGIN IMMEDIATE`, busy timeout; PostgreSQL recommended for production (R23); CI proves portability |
| Stock drift from bugs or concurrency | Wrong availability | Single write path, constraints, optimistic locking, reconciliation job and property tests |
| LLM hallucinating figures | Wrong decisions | Figures only from tools; numeric-fidelity checks; evidence shown; recommendations need approval and re-validation |
| Prompt injection via product/customer text | Data leakage or misuse | Permission enforcement in gateway, read-only session, no write tools, masking, test fixtures |
| LLM provider outage / cost | AI unavailable or expensive | Fallback provider, deterministic mode, token budgets, caching of tool results within a run |
| Forecast quality with little history | Poor recommendations | Model selection by backtest, fallback to category-level and size-curve methods, confidence and data-coverage shown |
| Network loss at store | POS cannot bill | v1 requires connectivity (R24); clear error states and idempotent retry; offline mode on the v2 backlog |
| Scope size | Delays | Phased roadmap with milestones; each phase shippable; v2 backlog for out-of-scope items |
| Personal data of customers | Privacy/legal exposure | Minimal PII, masking, role-based visibility, consent flag, audit |
| External LLM hosts blocked in the cloud dev environment | Cannot test against real provider here | CI and local tests use fake models; real-provider evaluation runs once a key and network access are configured |
