# Inventory Management System

A system for tracking and managing product inventory, including stock levels and item records.

This repository contains a **basic, single-store fashion retail inventory and POS system** with a
zero-cost AI assistant: products with size/colour variants, barcode billing with GST, stock control,
purchases, customers, returns/exchanges, reports, and three read-only AI agents.

* **Backend:** Python 3.13.5, FastAPI, SQLAlchemy 2, Pydantic 2, Alembic, SQLite, LangGraph
* **Frontend:** React 19, Vite, Tailwind CSS 4, Recharts, lucide-react
* **Tests:** pytest (+ coverage), Vitest + React Testing Library, Playwright; GitHub Actions CI
* **Design docs:** [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/ROADMAP.md](docs/ROADMAP.md),
  [docs/CHECKLIST.md](docs/CHECKLIST.md)

## Features

| Area | What you can do |
|---|---|
| Dashboard | Today's sales, bills, items sold, stock value, low-stock count, 30-day trend, top products, payment mix |
| Products | Brands, categories, products (MRP, selling price, cost, GST rate), size × colour variants, SKU + EAN-13 barcodes, label printing, search and barcode lookup |
| Inventory | Stock in/out, adjustments to a counted quantity, full movement ledger, weighted-average cost, negative stock blocked, low-stock alerts |
| Purchasing | Suppliers and purchase records that add stock at cost |
| POS billing | Scan/search, change size/colour in the cart, line and bill discounts (cashier limit), GST-inclusive prices calculated by the server, split cash/UPI/card payments, UPI QR (display only — cashier confirms receipt), safe retries (no duplicate bills), `INV/2627/000001` invoice numbers |
| Sales | Sales history, printable GST invoice, returns and exchanges (manager/admin) with refunds that reconcile to the bill |
| Customers | Profiles, phone lookup and quick-add at the till, purchase history |
| Reports | Daily sales (refunds, payment mix, top products), inventory valuation, low stock — all with CSV download |
| AI assistant | Retail Supervisor routes questions to the Inventory Intelligence and/or Sales Intelligence agents; answers show the agents used, key figures, findings, advice-only recommendations and the supporting data; usage limits and a run history |
| Administration | Users and roles (admin, manager, cashier), store settings (GST slabs, discount limit, return window, invoice prefix, UPI ID), audit log |

**Roles:** *admin* — everything; *manager* — everything except users and store settings;
*cashier* — POS, sales history, customers and product lookup (no costs, returns, reports or AI).

## Zero-cost AI

The AI assistant works **without any AI model** (`LLM_PROVIDER=none`, the default): the agents answer
with built-in analysis of live store data. No paid APIs or services are used, and the agents can only
read data — they cannot change stock, prices, sales or payments.

Optionally you can use a **free local model with Ollama**. The app never downloads models and only
talks to Ollama on your own computer; if Ollama is closed or missing, answers fall back to built-in
analysis. Set-up on Windows: **[docs/OLLAMA_WINDOWS.md](docs/OLLAMA_WINDOWS.md)**.

## Install and run on Windows

### 1. Prerequisites (one time)

Open **PowerShell** and install Git, uv (Python manager) and Node.js LTS:

```powershell
winget install --id Git.Git -e
winget install --id astral-sh.uv -e
winget install --id OpenJS.NodeJS.LTS -e
```

Close and reopen PowerShell so the new commands are found. uv installs the exact Python version
(3.13.5) automatically in the next step; you do not need to install Python separately.

### 2. Get the code

```powershell
git clone https://github.com/Miyaz-U/inventory-management-system.git
cd inventory-management-system
git checkout claude/great-cori-utczv2
```

### 3. Backend (API) — first window

```powershell
cd backend
uv sync
Copy-Item .env.example .env
uv run python -m app.seed --demo
uv run uvicorn app.main:app --reload --port 8000
```

* `uv sync` installs Python 3.13.5 and all packages into `backend\.venv`.
* `app.seed --demo` creates the database (`backend\retail.db`), applies migrations and loads demo
  data: 8 products / 73 variants, a supplier, 6 customers and 30 days of sales. Without `--demo` it
  only creates the admin user.
* **Demo data is simulated and labelled as such.** The store is marked as holding simulated demo
  data; every page shows a red *Simulated demo data* banner, and replenishment plans, forecast checks
  and AI answers say "simulated". Once you record real sales, the banner turns amber (*Mixed data*)
  and fictional demo calendar entries are no longer used.
* **Optional 400-day history** (for trying seasonal and festival planning), on a fresh database only:
  ```powershell
  uv run python -m app.seed --demo --extended-history
  ```
  It adds seasonal demand, weekly simulated restocks and three fictional calendar entries named
  "… (simulated)". It takes about 15 seconds.
* **Safety:** demo seeding is checked *before* anything is written. It is refused (exit code 2,
  "Nothing was changed") if the database holds any real sale or an unmarked product catalogue, and
  `--extended-history` is refused on a database that already holds the 30-day demo. Running
  `--demo` twice simply skips the second time.
* API documentation: <http://localhost:8000/api/docs>

### 4. Frontend — second window

```powershell
cd inventory-management-system\frontend
npm install
npm run dev
```

Open <http://localhost:5173> and sign in.

### Demo logins

| User | Password | Role |
|---|---|---|
| `admin` | `admin12345` (or `SEED_ADMIN_PASSWORD`) | Admin |
| `manager` | `password123` | Manager |
| `cashier` | `password123` | Cashier |

Change these passwords (My profile) before real use.

### Run as a single server (no dev server)

```powershell
cd frontend
npm run build
cd ..\backend
uv run uvicorn app.main:app --host 0.0.0.0 --port 8000
```

The backend then serves the built app at <http://localhost:8000> (other devices on your network can
use `http://<this-PC-IP>:8000`). For real use set `ENVIRONMENT=production` and a long random
`SECRET_KEY` in `backend\.env`.

### Start again with fresh demo data

Stop the backend, delete `backend\retail.db`, then run `uv run python -m app.seed --demo` again
(add `--extended-history` for the 400-day demo). Never delete a database that holds real sales.

## Configuration

Settings are read from environment variables or `backend\.env` (see `backend\.env.example`).

| Setting | Default | Meaning |
|---|---|---|
| `DATABASE_URL` | `sqlite:///./retail.db` | Database (SQLite file in `backend`) |
| `SECRET_KEY` | dev value | Token signing key — **must** be changed in production |
| `ENVIRONMENT` | `development` | `production` refuses to start with the default secret |
| `ACCESS_TOKEN_MINUTES` | `480` | Sign-in session length |
| `LLM_PROVIDER` | `none` | `none` (built-in analysis) or `ollama` (local, optional) |
| `LLM_MODEL` / `LLM_BASE_URL` | — / `http://localhost:11434` | Ollama model you pulled / local Ollama address |
| `AI_DAILY_REQUEST_LIMIT` / `AI_DAILY_TOKEN_LIMIT` | `30` / `20000` | Per-user daily AI limits |
| `AI_TIMEOUT_SECONDS`, `AI_MAX_LLM_CALLS`, `AI_MAX_RUN_TOKENS`, `AI_MAX_TOOL_CALLS` | `30`, `6`, `6000`, `4` | Per-question AI limits |

Store settings (store name, GSTIN, GST rates and slab, cashier discount limit, return window,
invoice prefix, UPI ID) are edited in the app under **Store settings** (admin).

## Tests

```powershell
# Backend: lint + tests with coverage
cd backend
uv run ruff check app tests
uv run pytest --cov=app

# Frontend: unit/component tests and production build
cd ..\frontend
npm test
npm run build

# End-to-end against the real backend (one-time browser download for testing only)
npx playwright install chromium
npm run e2e
```

The end-to-end suite starts its own backend on port 8001 with a fresh seeded database
(`backend\e2e.db`) and a Vite server on port 5174, always in built-in AI mode. AI tests use a fake
model; no test calls a real AI service. GitHub Actions runs all of the above on every push
(`.github/workflows/ci.yml`).

## Project layout

```
backend/   app/api (routes), app/services (business rules), app/ai (agents), app/models.py,
           alembic/ (migrations), app/seed.py, tests/
frontend/  src/pages, src/components, src/lib, e2e/ (Playwright)
docs/      architecture, roadmap, checklist, Ollama Windows guide
```

## Troubleshooting

* **`npm` is blocked by "running scripts is disabled"** in PowerShell:
  `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`, then reopen PowerShell.
* **Port already in use:** change `--port 8000`; for the dev frontend, set `VITE_BACKEND_URL`
  (e.g. `$env:VITE_BACKEND_URL="http://127.0.0.1:8010"; npm run dev`).
* **AI answers say "built-in fallback":** Ollama is not running or the model is missing — see
  [docs/OLLAMA_WINDOWS.md](docs/OLLAMA_WINDOWS.md), or set `LLM_PROVIDER=none`.

## Limitations (by design, basic scope)

Single store and stock location; no multi-store/warehouse, loyalty, promotion engine, demand
forecasting, e-invoicing/e-way bills, payment-gateway integration (payments are recorded, not
processed), offline billing or batch/expiry tracking. GST defaults are editable and should be
confirmed with your tax adviser. SQLite suits one store; the models avoid SQLite-only features so a
PostgreSQL move is possible later.
