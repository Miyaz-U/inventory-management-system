# Inventory Management System — Architecture

Status: **Draft for review** · Version 0.1 · Branch `claude/great-cori-utczv2`

This document defines the requirements, system architecture, data model, API, frontend
structure, module dependencies, and the security / integrity / testing requirements for the
Inventory Management System (IMS). The phased plan is in [ROADMAP.md](ROADMAP.md) and live
progress is tracked in [CHECKLIST.md](CHECKLIST.md).

---

## 1. Requirements analysis

No written specification existed in the repository beyond the README, so the requirements below
are derived from the project brief ("a complete, functional and professionally designed
Inventory Management System") and standard practice for small-to-mid-sized businesses.
Defaults chosen for open business questions are listed in §1.4 and are easy to change before
implementation.

### 1.1 Users and roles

| Role | Purpose |
|---|---|
| **Admin** | Full access, user management, system settings, delete/deactivate master data. |
| **Manager** | All operational work plus approvals: confirm/cancel orders, post adjustments, view all reports and costs. |
| **Staff** | Day-to-day operations: create/edit products, receive goods, create orders/transfers/adjustments (drafts), ship confirmed orders. |
| **Viewer** | Read-only access to inventory, documents, dashboard and reports. |

### 1.2 Functional requirements

| ID | Module | Requirement |
|---|---|---|
| F-01 | Auth | Email + password login, logout, token refresh, change own password. No public sign-up; Admin creates users. |
| F-02 | Users | Admin can create, edit, deactivate users and assign roles. A user cannot deactivate or demote themselves. |
| F-03 | Categories | CRUD with optional parent category (hierarchy). Cannot delete a category with products or children. |
| F-04 | Products | CRUD with SKU, barcode, name, description, category, unit of measure, cost price, sale price, reorder point/quantity, default supplier, active flag. Search, filter, sort, paginate. Archive instead of delete when history exists. |
| F-05 | Products | CSV import (validated, all-or-nothing with row-level error report) and CSV export. |
| F-06 | Suppliers | CRUD with contact details, payment terms; list of their purchase orders and products. |
| F-07 | Customers | CRUD with contact details; list of their sales orders. |
| F-08 | Warehouses | Multiple stock locations; one default. Cannot deactivate a warehouse holding stock. |
| F-09 | Stock levels | On-hand, reserved and available quantity per product per warehouse, and totals per product. |
| F-10 | Stock ledger | Every stock change is written as an immutable movement record (who, when, why, how much, resulting balance, unit cost, source document). |
| F-11 | Adjustments | Stock adjustment documents with reason codes (count correction, damage, loss, expiry, found, other). Draft → Posted. |
| F-12 | Transfers | Move stock between warehouses. Draft → Completed (atomic out + in). |
| F-13 | Purchasing | Purchase orders: Draft → Submitted → Partially received → Received, or Cancelled. Partial receipts. Receipts increase stock and update weighted-average cost. |
| F-14 | Sales | Sales orders: Draft → Confirmed (reserves stock) → Partially shipped → Shipped, or Cancelled (releases reservations). Shipping decreases stock. |
| F-15 | Alerts | Low-stock list (available ≤ reorder point) and out-of-stock list; badge in navigation; "create PO from low stock" helper. |
| F-16 | Dashboard | KPIs (SKU count, stock value, low/out-of-stock counts, open POs/SOs) and charts: stock value by category, movements over time, top moving products, PO/SO status breakdown. |
| F-17 | Reports | Inventory valuation, stock on hand by warehouse, movement history, low stock, purchase summary, sales summary. Filter by date range / warehouse / category. CSV export. |
| F-18 | Audit | Audit log of create/update/delete/status changes on all business entities, viewable by Admin. |
| F-19 | Settings | Company name, currency code/symbol, low-stock default, document number prefixes. |
| F-20 | UX | Responsive layout (desktop-first, usable on tablet/phone), light/dark theme, toasts, confirm dialogs for destructive actions, empty/loading/error states, keyboard-accessible forms. |

### 1.3 Non-functional requirements

| ID | Requirement |
|---|---|
| N-01 | **Data integrity:** stock can only change through a service that writes a ledger entry in the same transaction; the sum of movements always equals the stock level (verified by tests and a reconciliation endpoint). |
| N-02 | **Database portability:** SQLite for development and first deployment; PostgreSQL by changing `DATABASE_URL` and running the same Alembic migrations. No SQLite-only SQL. |
| N-03 | **Security:** OWASP Top 10 mitigations (§8). Passwords hashed with Argon2. Role-based authorization on every endpoint. |
| N-04 | **Performance:** list endpoints paginated on the server; p95 < 300 ms for lists of up to 50k products on SQLite; indexes on all foreign keys and search columns. |
| N-05 | **Quality:** backend test coverage ≥ 85% (services ≥ 95%); frontend unit/component tests on all forms and critical flows; Playwright end-to-end smoke tests; CI on every push. |
| N-06 | **Maintainability:** layered architecture, typed schemas, linting (Ruff, ESLint), formatting (Ruff format, Prettier), OpenAPI docs generated automatically. |
| N-07 | **Operability:** one command for local dev, seed/demo data script, Docker image for deployment, structured logging, health endpoint. |
| N-08 | **Accessibility:** WCAG 2.1 AA colour contrast, labelled form controls, focus management in dialogs. |

### 1.4 Business decisions — defaults chosen (please confirm or change)

| # | Decision | Default chosen | Alternative |
|---|---|---|---|
| D1 | Stock locations | **Multiple warehouses** (one is the default) | Single location only (simpler UI) |
| D2 | Inventory costing | **Weighted average cost** | FIFO (lot-level cost layers, more complex) |
| D3 | Negative stock | **Not allowed** (a shipment or adjustment fails if stock is short) | Allow, with a warning |
| D4 | Sales side | **Included**: customers + sales orders with reservations | Only "stock issue" documents, no customers |
| D5 | Currency | **Single currency**, set in Settings (default USD) | Multi-currency |
| D6 | Quantities | **Decimal quantities** (up to 3 decimal places, for kg/litres) | Whole units only |
| D7 | Tax | One tax rate per order (percentage on the order header) | Per-line tax codes |
| D8 | Out of scope for v1 | Batch/lot and serial tracking, expiry dates, barcode scanner hardware, invoicing/payments, email notifications, multi-tenant | — |

---

## 2. System architecture

### 2.1 Overview

```
┌──────────────────────────────┐      HTTPS / JSON       ┌───────────────────────────────────────┐
│  React SPA (Vite build)      │  ─────────────────────▶ │  FastAPI application (/api/v1)        │
│  React Router · TanStack     │  Authorization: Bearer  │  ┌─────────────────────────────────┐  │
│  Query · Tailwind · Recharts │ ◀─────────────────────  │  │ Routers (HTTP, validation)      │  │
└──────────────────────────────┘   refresh: httpOnly     │  │ Services (business rules, tx)   │  │
                                   cookie                │  │ Repositories / SQLAlchemy ORM   │  │
                                                         │  └─────────────────────────────────┘  │
                                                         └──────────────────┬────────────────────┘
                                                                            │ SQLAlchemy 2.x
                                                                 ┌──────────▼───────────┐
                                                                 │ SQLite → PostgreSQL  │
                                                                 │ (Alembic migrations) │
                                                                 └──────────────────────┘
```

* **Development:** Vite dev server (`:5173`) proxies `/api` to Uvicorn (`:8000`).
* **Production:** one container — FastAPI serves the API under `/api` and the built SPA
  (`frontend/dist`) as static files, with an SPA fallback route. Same origin, so no CORS and
  the refresh cookie can be `SameSite=Strict`.

### 2.2 Technology choices

| Layer | Choice | Notes |
|---|---|---|
| Python | **3.13.5** (installed via `uv`, verified available; system default is 3.13.18) | Pinned in `backend/.python-version` |
| Package management | `uv` + `pyproject.toml` + `uv.lock` | Reproducible installs |
| Web framework | FastAPI | OpenAPI at `/api/docs` |
| ORM | SQLAlchemy 2.x (typed `Mapped[]`, sync engine) | Sync is simpler and fully adequate for SQLite; FastAPI runs sync endpoints in a thread pool |
| Validation | Pydantic v2 + pydantic-settings | Separate Create / Update / Read schemas |
| Migrations | Alembic (`render_as_batch=True` for SQLite ALTERs) | Same migrations run on PostgreSQL |
| Auth | PyJWT (HS256) + pwdlib[argon2] | Short-lived access token, rotating refresh token |
| Backend tests | pytest, pytest-cov, httpx `TestClient`, factory helpers | Fresh in-memory/temp DB per test |
| Lint / format | Ruff (lint + format), mypy (strict on services) | |
| Node | 22.x (installed: v22.23.5), npm | |
| Frontend | React 19, JavaScript (ES2023), Vite 7 | |
| Styling | Tailwind CSS v4 (`@tailwindcss/vite`) | Own small component library, no heavy UI kit |
| Routing | React Router v7 (data-less "library" mode) | |
| Server state | TanStack Query v5 | Caching, invalidation, optimistic updates where safe |
| HTTP | axios with interceptors (auth header, 401 → refresh → retry) | |
| Forms | react-hook-form + zod | Client validation mirrors server rules |
| Charts | Recharts | |
| Icons | lucide-react | |
| Frontend tests | Vitest + React Testing Library + MSW; Playwright for E2E | Chromium is pre-installed in the environment |
| Lint / format | ESLint (flat config) + Prettier | |
| CI | GitHub Actions: backend lint/type/test, frontend lint/test/build, E2E | |

### 2.3 Repository layout

```
inventory-management-system/
├── README.md                     # preserved; expanded with setup instructions later
├── docs/                         # ARCHITECTURE, ROADMAP, CHECKLIST, API notes
├── backend/
│   ├── pyproject.toml  uv.lock  .python-version  alembic.ini
│   ├── alembic/versions/
│   ├── app/
│   │   ├── main.py               # app factory, middleware, routers, static SPA
│   │   ├── core/                 # config, database, security, permissions, errors, logging
│   │   ├── models/               # SQLAlchemy models (one file per aggregate)
│   │   ├── schemas/              # Pydantic schemas
│   │   ├── repositories/         # query helpers: filtering, pagination, sorting
│   │   ├── services/             # business logic & transactions (inventory engine here)
│   │   ├── api/v1/               # routers + dependencies
│   │   └── scripts/              # seed data, create-admin
│   └── tests/                    # unit/ (services), api/ (endpoints), integration/
├── frontend/
│   ├── package.json  vite.config.js  index.html
│   ├── src/
│   │   ├── main.jsx  App.jsx  index.css
│   │   ├── api/                  # axios client + one module per resource
│   │   ├── auth/                 # AuthProvider, ProtectedRoute, RoleGate
│   │   ├── components/ui/        # Button, Input, Select, Table, Modal, Badge, Card, Pagination…
│   │   ├── components/layout/    # AppShell, Sidebar, Topbar, PageHeader
│   │   ├── features/<module>/    # pages, forms, hooks per module
│   │   ├── hooks/  lib/          # formatting, permissions, query keys
│   │   └── routes.jsx
│   └── tests/ (unit)  e2e/ (Playwright)
├── Dockerfile  docker-compose.yml
└── .github/workflows/ci.yml
```

### 2.4 Backend layering rules

1. **Routers** only parse input, call one service method, and map the result to a response schema.
2. **Services** own business rules and the transaction boundary (`with session.begin()`).
   They raise domain errors (`NotFoundError`, `ConflictError`, `ValidationError`,
   `InsufficientStockError`, `PermissionDeniedError`), which a global handler maps to HTTP.
3. **Only `InventoryService`** may change `stock_levels` or insert `stock_movements`.
   Purchasing, sales, adjustments and transfers call it inside their own transaction.
4. Models have no business logic beyond simple derived properties.

---

## 3. Database design

### 3.1 Conventions (portable SQLite ↔ PostgreSQL)

* Integer surrogate primary keys `id` (autoincrement); natural unique keys (`sku`, `code`, `number`).
* `created_at` / `updated_at` as timezone-aware UTC timestamps set by the application.
* Money and quantity columns: `Numeric(18, 4)` mapped to Python `Decimal`; rounding is done in
  the service layer (money to 2 dp for display/totals, quantity to 3 dp). On SQLite, values are
  stored in a NUMERIC-affinity column; tests verify round-trip precision.
* Enums stored as `VARCHAR` with a `CHECK` constraint (SQLAlchemy `Enum(native_enum=False)`), so
  no PostgreSQL `ENUM` type migrations are needed.
* Explicit naming convention for constraints (`pk_`, `fk_`, `uq_`, `ck_`, `ix_`) so Alembic
  produces identical, stable names on both databases.
* SQLite: `PRAGMA foreign_keys=ON`, WAL journal mode, `busy_timeout`, set on every connection.
* Concurrency: stock rows have a `version` column (SQLAlchemy optimistic locking). On PostgreSQL,
  stock rows are additionally locked with `SELECT … FOR UPDATE` (no-op on SQLite, where writes are
  serialized).
* Deletion: business entities with history are **archived** (`is_active = false`), never hard-deleted.
  Foreign keys from documents/ledger use `ON DELETE RESTRICT`.

### 3.2 Entity-relationship diagram

```mermaid
erDiagram
    USERS ||--o{ REFRESH_TOKENS : has
    USERS ||--o{ AUDIT_LOGS : performs
    USERS ||--o{ STOCK_MOVEMENTS : records
    CATEGORIES ||--o{ CATEGORIES : parent_of
    CATEGORIES ||--o{ PRODUCTS : groups
    SUPPLIERS ||--o{ PRODUCTS : default_supplier
    SUPPLIERS ||--o{ PURCHASE_ORDERS : receives
    CUSTOMERS ||--o{ SALES_ORDERS : places
    WAREHOUSES ||--o{ STOCK_LEVELS : holds
    PRODUCTS ||--o{ STOCK_LEVELS : stocked_as
    PRODUCTS ||--o{ STOCK_MOVEMENTS : moved
    WAREHOUSES ||--o{ STOCK_MOVEMENTS : at
    PURCHASE_ORDERS ||--|{ PURCHASE_ORDER_LINES : contains
    SALES_ORDERS ||--|{ SALES_ORDER_LINES : contains
    STOCK_ADJUSTMENTS ||--|{ STOCK_ADJUSTMENT_LINES : contains
    STOCK_TRANSFERS ||--|{ STOCK_TRANSFER_LINES : contains
    PRODUCTS ||--o{ PURCHASE_ORDER_LINES : ordered
    PRODUCTS ||--o{ SALES_ORDER_LINES : sold
    PRODUCTS ||--o{ STOCK_ADJUSTMENT_LINES : adjusted
    PRODUCTS ||--o{ STOCK_TRANSFER_LINES : transferred
    WAREHOUSES ||--o{ PURCHASE_ORDERS : delivers_to
    WAREHOUSES ||--o{ SALES_ORDERS : ships_from
    WAREHOUSES ||--o{ STOCK_ADJUSTMENTS : at
    WAREHOUSES ||--o{ STOCK_TRANSFERS : from_to
```

### 3.3 Tables

Common columns on every business table unless stated: `id PK`, `created_at`, `updated_at`.
Document tables also carry `created_by_id FK users RESTRICT`.

**users**
| Column | Type | Constraints |
|---|---|---|
| email | varchar(255) | NOT NULL, UNIQUE (stored lower-case) |
| full_name | varchar(120) | NOT NULL |
| hashed_password | varchar(255) | NOT NULL |
| role | varchar(16) | NOT NULL, CHECK in (admin, manager, staff, viewer) |
| is_active | bool | NOT NULL default true |
| last_login_at | timestamp | NULL |
| failed_login_count / locked_until | int / timestamp | brute-force lockout |

**refresh_tokens** — `user_id FK users CASCADE`, `token_hash varchar(64) UNIQUE` (SHA-256 of the
token, never the token itself), `family_id` (rotation/reuse detection), `expires_at`, `revoked_at`.

**categories** — `name varchar(100) UNIQUE NOT NULL`, `description`, `parent_id FK categories RESTRICT NULL`,
CHECK `parent_id <> id`; cycle prevention enforced in service.

**suppliers** / **customers** — `code varchar(32) UNIQUE NOT NULL`, `name NOT NULL`, `contact_name`,
`email`, `phone`, `address`, `tax_id`, `payment_terms_days int CHECK >= 0` (suppliers), `notes`,
`is_active`. Index on `name`.

**warehouses** — `code UNIQUE`, `name NOT NULL`, `address`, `is_active`, `is_default`.
Exactly one default enforced in service (+ partial unique index on PostgreSQL).

**products**
| Column | Type | Constraints |
|---|---|---|
| sku | varchar(64) | NOT NULL, UNIQUE (upper-cased, trimmed) |
| barcode | varchar(64) | NULL, UNIQUE |
| name | varchar(200) | NOT NULL, indexed |
| description | text | NULL |
| category_id | FK categories | NULL, RESTRICT, indexed |
| default_supplier_id | FK suppliers | NULL, SET NULL, indexed |
| unit | varchar(16) | NOT NULL default `pcs` |
| cost_price | Numeric(18,4) | NOT NULL ≥ 0 — maintained as weighted-average cost |
| sale_price | Numeric(18,4) | NOT NULL ≥ 0 |
| reorder_point | Numeric(18,4) | NOT NULL ≥ 0 |
| reorder_quantity | Numeric(18,4) | NOT NULL ≥ 0 |
| is_active | bool | NOT NULL default true |

**stock_levels** — one row per (product, warehouse).
| Column | Type | Constraints |
|---|---|---|
| product_id | FK products RESTRICT | NOT NULL |
| warehouse_id | FK warehouses RESTRICT | NOT NULL |
| quantity_on_hand | Numeric(18,4) | NOT NULL, CHECK ≥ 0 |
| quantity_reserved | Numeric(18,4) | NOT NULL, CHECK ≥ 0, CHECK ≤ quantity_on_hand |
| version | int | optimistic lock |
| | | UNIQUE (product_id, warehouse_id) |

Available = on_hand − reserved (computed, never stored).

**stock_movements** — append-only ledger. No update/delete endpoints; service has no update path.
| Column | Type | Constraints |
|---|---|---|
| product_id, warehouse_id | FK RESTRICT | NOT NULL |
| movement_type | varchar(24) | CHECK in (receipt, shipment, adjustment_in, adjustment_out, transfer_in, transfer_out, opening_balance) |
| quantity | Numeric(18,4) | NOT NULL, CHECK ≠ 0 (signed: + in, − out) |
| balance_after | Numeric(18,4) | NOT NULL, CHECK ≥ 0 |
| unit_cost | Numeric(18,4) | NOT NULL ≥ 0 (cost at time of movement) |
| reference_type / reference_id | varchar / int | source document (purchase_order, sales_order, adjustment, transfer) |
| note | varchar(500) | NULL |
| created_by_id | FK users RESTRICT | NOT NULL |
| created_at | timestamp | NOT NULL, indexed with product_id |

**purchase_orders** — `number UNIQUE` (e.g. `PO-000123`), `supplier_id FK RESTRICT`,
`warehouse_id FK RESTRICT`, `status CHECK in (draft, submitted, partially_received, received, cancelled)`,
`order_date`, `expected_date`, `tax_rate Numeric CHECK 0–100`, `notes`, `subtotal`, `tax_amount`, `total`
(recomputed by service), `submitted_at`, `received_at`, `cancelled_at`.

**purchase_order_lines** — `purchase_order_id FK CASCADE`, `product_id FK RESTRICT`,
`quantity_ordered > 0`, `quantity_received ≥ 0 AND ≤ quantity_ordered`, `unit_cost ≥ 0`,
UNIQUE (purchase_order_id, product_id).

**sales_orders** — `number UNIQUE` (`SO-…`), `customer_id FK RESTRICT`, `warehouse_id FK RESTRICT`,
`status CHECK in (draft, confirmed, partially_shipped, shipped, cancelled)`, dates, `tax_rate`, totals.

**sales_order_lines** — `quantity_ordered > 0`, `quantity_shipped ≥ 0 AND ≤ quantity_ordered`,
`unit_price ≥ 0`, UNIQUE (sales_order_id, product_id).

**stock_adjustments** — `number UNIQUE` (`ADJ-…`), `warehouse_id`, `reason CHECK in (count_correction, damaged, lost, expired, found, other)`,
`status CHECK in (draft, posted, cancelled)`, `notes`, `posted_at`, `posted_by_id`.
**stock_adjustment_lines** — `product_id`, `quantity_change ≠ 0` (signed), UNIQUE (adjustment, product).

**stock_transfers** — `number UNIQUE` (`TRF-…`), `from_warehouse_id`, `to_warehouse_id`,
CHECK `from_warehouse_id <> to_warehouse_id`, `status CHECK in (draft, completed, cancelled)`.
**stock_transfer_lines** — `product_id`, `quantity > 0`, UNIQUE (transfer, product).

**document_sequences** — `name PK` (po, so, adj, trf), `next_value int`; incremented inside the
document's transaction (portable alternative to PostgreSQL sequences).

**audit_logs** — `user_id FK SET NULL`, `action` (create/update/delete/status_change/login),
`entity_type`, `entity_id`, `changes JSON` (before/after diff), `ip_address`, `created_at`. Indexed on
(entity_type, entity_id) and created_at. Append-only.

**app_settings** — `key PK`, `value JSON`.

### 3.4 Inventory rules (the "engine")

* **Receipt** (PO receiving): `on_hand += q`; new average cost =
  `(total_on_hand_all_warehouses × old_cost + q × unit_cost) / (total_on_hand + q)`; movement `receipt`.
* **Confirm sales order:** for each line, `reserved += q` if `available ≥ q`, else the whole
  confirmation fails with a list of short lines.
* **Ship:** `on_hand −= q`, `reserved −= q`; movement `shipment` at current average cost.
* **Cancel SO:** releases remaining reservations. **Cancel PO:** only if nothing received, or
  closes remaining quantities if partially received.
* **Adjustment post:** signed changes; negative changes cannot exceed available quantity.
* **Transfer complete:** `transfer_out` and `transfer_in` movements in one transaction; cost unchanged.
* Every operation runs in one DB transaction; any failure rolls back all lines.
* **Reconciliation check:** `SUM(stock_movements.quantity)` per (product, warehouse) must equal
  `stock_levels.quantity_on_hand`; exposed as an Admin endpoint and asserted in tests.

---

## 4. Backend API (`/api/v1`)

Conventions:
* JSON, `snake_case` fields; decimals serialized as strings to avoid float precision loss.
* Lists: `?page=1&page_size=25&sort=-created_at&q=search&<filters>` →
  `{ "items": [...], "total": 123, "page": 1, "page_size": 25 }` (max page_size 100).
* Errors: `{ "error": { "code": "insufficient_stock", "message": "...", "details": [...] } }`
  with status 400/401/403/404/409/422/429.
* Status changes are explicit action endpoints (`POST …/{id}/confirm`), never a PATCH of `status`.
* Optimistic concurrency on editable documents via `version` in the update body → 409 on conflict.

| Area | Endpoints | Min role |
|---|---|---|
| Health | `GET /health` | public |
| Auth | `POST /auth/login`, `POST /auth/refresh`, `POST /auth/logout`, `GET /auth/me`, `POST /auth/change-password` | public / any |
| Users | `GET/POST /users`, `GET/PATCH /users/{id}`, `POST /users/{id}/reset-password` | admin |
| Categories | `GET/POST /categories`, `GET/PATCH/DELETE /categories/{id}` | read: viewer · write: staff · delete: manager |
| Products | `GET/POST /products`, `GET/PATCH /products/{id}`, `POST /products/{id}/archive`, `POST /products/{id}/restore`, `GET /products/{id}/stock`, `GET /products/{id}/movements`, `POST /products/import`, `GET /products/export` | read: viewer · write: staff · archive/import: manager |
| Suppliers | `GET/POST /suppliers`, `GET/PATCH /suppliers/{id}`, archive/restore | viewer / staff / manager |
| Customers | same pattern as suppliers | viewer / staff / manager |
| Warehouses | `GET/POST /warehouses`, `GET/PATCH /warehouses/{id}`, archive | viewer / manager |
| Inventory | `GET /inventory/stock-levels`, `GET /inventory/movements`, `GET /inventory/low-stock`, `GET /inventory/reconciliation` | viewer (reconciliation: admin) |
| Adjustments | `GET/POST /adjustments`, `GET/PATCH /adjustments/{id}`, `POST /adjustments/{id}/post`, `POST /adjustments/{id}/cancel` | create: staff · post: manager |
| Transfers | `GET/POST /transfers`, `GET/PATCH /transfers/{id}`, `POST …/complete`, `POST …/cancel` | staff |
| Purchase orders | `GET/POST /purchase-orders`, `GET/PATCH /purchase-orders/{id}`, `POST …/submit`, `POST …/receive` (body: lines + quantities), `POST …/cancel`, `POST /purchase-orders/from-low-stock` | create/receive: staff · submit/cancel: manager |
| Sales orders | `GET/POST /sales-orders`, `GET/PATCH /sales-orders/{id}`, `POST …/confirm`, `POST …/ship`, `POST …/cancel` | create/ship: staff · confirm/cancel: manager |
| Dashboard | `GET /dashboard/summary`, `GET /dashboard/charts?range=30d` | viewer |
| Reports | `GET /reports/{valuation\|stock-on-hand\|movements\|low-stock\|purchases\|sales}` with `?format=json\|csv` | viewer (cost columns: manager) |
| Audit | `GET /audit-logs` | admin |
| Settings | `GET /settings`, `PATCH /settings` | read: any · write: admin |

Interactive documentation: `/api/docs` (Swagger) and `/api/redoc`, disabled in production unless enabled.

---

## 5. Frontend architecture

### 5.1 Structure and state

* **AuthProvider** holds the current user and access token **in memory only** (never localStorage);
  the refresh token is an httpOnly cookie. On load the app calls `/auth/refresh` to restore the session.
* **TanStack Query** handles all server data; query keys come from one factory (`lib/queryKeys.js`);
  mutations invalidate the affected lists, stock levels and dashboard.
* **URL holds list state** (search, filters, sort, page) so views can be bookmarked and the back button works.
* **Permissions** come from one map (`lib/permissions.js`), mirroring the backend matrix; `<RoleGate>` hides
  actions the user cannot perform (the backend still enforces them).
* **UI kit** built with Tailwind: Button, IconButton, Input, Textarea, Select, Combobox (async product search),
  Checkbox, DataTable (sorting, pagination, empty/loading states), Modal, ConfirmDialog, Drawer, Badge
  (status colours), Card, StatCard, Tabs, Toasts, Skeleton, EmptyState, ErrorBoundary.
* **Formatting** helpers for money, quantity and dates using `Intl` and the currency from Settings.

### 5.2 Navigation and pages

```
/login
/                      Dashboard (KPIs, charts, low-stock widget, recent activity)
/products              List · /products/new · /products/:id (overview, stock by warehouse, movements) · /products/:id/edit · import
/categories            List with tree + inline create/edit
/inventory             Stock levels (by product × warehouse, filters, low-stock toggle)
/inventory/movements   Ledger with filters
/adjustments           List · new · :id
/transfers             List · new · :id
/purchase-orders       List · new · :id (receive goods dialog) · :id/edit
/sales-orders          List · new · :id (confirm/ship) · :id/edit
/suppliers             List · new · :id
/customers             List · new · :id
/warehouses            List · new · :id
/reports               Report picker → report view (filters, table, chart, CSV export)
/settings              Company & numbering (admin) · /settings/users (admin) · /settings/audit-log (admin)
/profile               Change password, theme
*                      404 page
```

Sidebar groups: **Overview** (Dashboard) · **Catalog** (Products, Categories) ·
**Inventory** (Stock levels, Movements, Adjustments, Transfers) · **Purchasing** (Purchase orders, Suppliers) ·
**Sales** (Sales orders, Customers) · **Analytics** (Reports) · **Administration** (Warehouses, Users, Audit log, Settings).

### 5.3 Design system

Neutral slate base with one primary accent (indigo), semantic status colours (success, warning, danger, info),
8-px spacing scale, Inter/system font stack, light and dark themes via a `class` strategy, consistent page
header with breadcrumbs and primary action, tables with sticky headers, and forms in cards with inline validation.

---

## 6. Modules and dependencies

```
core (config, db, security, errors) ─┬─▶ auth/users ─▶ audit
                                     └─▶ settings, document_sequences
master data: categories, warehouses, suppliers, customers ─▶ products
inventory engine (stock_levels + stock_movements) ◀── depends on products, warehouses, users
   ├─▶ adjustments
   ├─▶ transfers
   ├─▶ purchasing (+ suppliers)
   └─▶ sales (+ customers)
dashboard & reports ◀── read models over everything above
frontend modules mirror the same order (UI kit + auth shell first)
```

Build order is therefore: core → auth/users/audit → master data → products → inventory engine →
adjustments/transfers → purchasing → sales → dashboard/reports, with the frontend following each
backend module once its API is tested.

---

## 7. Data integrity requirements

1. Database constraints (NOT NULL, UNIQUE, CHECK, FK) are the last line of defence; services validate first
   to return clear messages.
2. Stock changes only through `InventoryService`, always with a ledger entry, in one transaction.
3. Ledger and audit log are append-only (no update/delete code paths or endpoints).
4. Document state machines enforced in services; invalid transitions → 409.
5. Posted/received/shipped documents are immutable; corrections are made with new documents.
6. Optimistic locking (`version`) prevents lost updates on documents and stock rows.
7. Master data with history is archived, not deleted; archived items cannot be added to new documents.
8. Monetary totals recomputed server-side; client-sent totals ignored.
9. CSV imports validated fully before any write (all-or-nothing).
10. Reconciliation endpoint + automated test that ledger sums equal stock levels.

## 8. Security requirements

| Area | Measure |
|---|---|
| Authentication | Argon2id password hashing; min. 10-char passwords; access JWT 15 min; refresh token 7 days in httpOnly, Secure, SameSite=Strict cookie, rotated on every use with reuse detection (revokes the family) |
| Brute force | Account lockout after 5 failed logins for 15 min; per-IP rate limit on `/auth/login` |
| Authorization | Role dependency on every route; deny by default; tests for each role × endpoint group |
| Input validation | Pydantic schemas with length limits, enums, decimal bounds; `extra="forbid"` |
| Injection | SQLAlchemy parameterized queries only; whitelisted sort fields; CSV export escapes formula prefixes (`= + - @`) |
| XSS | React escaping; no `dangerouslySetInnerHTML`; strict Content-Security-Policy in production |
| Headers | HSTS (prod), X-Content-Type-Options, X-Frame-Options DENY, Referrer-Policy |
| CORS | Allowlist from config (dev only; prod is same-origin) |
| Secrets | `SECRET_KEY` and DB URL from environment; app refuses to start in production with default secret |
| Errors | No stack traces or SQL in responses; request ID in logs and error body |
| Uploads | CSV only, size limit (5 MB), parsed in memory, never stored |
| Dependencies | Lockfiles; `pip-audit` and `npm audit` in CI |
| Audit | Logins, user/role changes, and all document state changes recorded |

## 9. Testing strategy

| Level | Tool | Scope |
|---|---|---|
| Backend unit | pytest | Inventory engine (costing, reservations, negative-stock prevention, rollback), state machines, number sequences, security helpers |
| Backend API | pytest + TestClient | Every endpoint: success, validation errors, 404/409, permission matrix per role, pagination/sort/filter |
| Backend integration | pytest | Full flows: PO → receive → SO → confirm → ship → report; reconciliation holds after random operation sequences (property-style test) |
| Migrations | pytest + Alembic | `upgrade head` on empty DB matches models; downgrade/upgrade round trip |
| PostgreSQL compatibility | CI job with a PostgreSQL service | Run the backend suite against PostgreSQL (added in hardening phase) |
| Frontend unit/component | Vitest + RTL + MSW | UI kit, forms validation, auth flow, permission gating, list filters |
| End-to-end | Playwright (Chromium) | Login, create product, receive PO, ship SO, check dashboard numbers, role restrictions |
| Static checks | Ruff, mypy, ESLint, Prettier | In CI and pre-commit |

Coverage targets: backend ≥ 85% overall, ≥ 95% for `services/`; frontend ≥ 70% lines on `src/`.
A feature is only marked complete in the checklist when its backend tests, frontend tests and a
manual run in the browser (screenshot check) have passed.
