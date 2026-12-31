# Inventory Management System

A system for tracking and managing product inventory, including stock levels and item records.

This repository contains a **basic fashion retail inventory and POS system** (one or more stores, each with
its own stock locations) with a
zero-cost AI assistant: products with size/colour variants, barcode billing with GST, stock control,
purchases and purchase orders, customers, returns/exchanges, reports, stock replenishment planning
(demand forecast, festival calendar, supplier price comparison), and a read-only AI assistant. The legacy four-agent workflow is retained alongside a unified assistant engine.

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
| Purchasing | Suppliers (lead time, order charge, versioned price lists), direct purchase records that add stock at cost, and purchase orders (with an optional per-order charge, billed with the first delivery): draft → submitted → approved/rejected → partially received → received, cancel, close short; each delivery has a unique delivery reference so it is never counted twice |
| Replenishment | On-demand plan per variant: forecast demand from sales history (recent and longer windows, trend, category seasonality, festival calendar), safety stock, review period and look-ahead, stock on hand plus unreceived quantities on approved purchase orders; recommended quantity, projected stock-out and order-by dates, priority, lowest-priced eligible supplier with delivery feasibility and minimum-order cost; approve/dismiss and create draft purchase orders. Also falling demand, excess and dead stock, a versioned festival calendar, planning settings and a forecast check (backtest). Every figure is labelled actual, simulated, configured assumption or calculated |
| POS billing | Scan/search, change size/colour in the cart, line and bill discounts (cashier limit), GST-inclusive prices calculated by the server, split cash/UPI/card payments, UPI QR (display only — cashier confirms receipt), safe retries (no duplicate bills), `INV/2627/000001` invoice numbers |
| Sales | Sales history, printable GST invoice, returns and exchanges (manager/admin) with refunds that reconcile to the bill |
| Customers | Profiles, phone lookup and quick-add at the till, purchase history |
| Reports | Daily sales (refunds, payment mix, top products), inventory valuation, low stock — all with CSV download |
| AI assistant | Legacy four-agent and unified Plan → Execute → Answer engines; answers show the tools used, key figures, findings, advice-only recommendations and supporting data; usage limits and run history |
| Themes | Light, Dark and System (default) themes, saved per browser; see [Themes and accessibility](#themes-and-accessibility) |
| Stores | Several stores, each with stock locations (e.g. retail floor, backroom, warehouse); stock is kept per variant and location; a store switcher for users with more than one store; POS sells from the store's sales location and purchases arrive at its receiving location |
| Stock transfers | Move stock between locations of one store at once; send stock to another store with approval, dispatch, partial receipt and close short; goods on the way are shown as "in transit"; the replenishment plan suggests stock another store can spare and creates a draft transfer for it, without changing the purchase quantity (managers and admins) |
| Administration | Users and roles (admin, manager, cashier) with store assignment, store settings (GST slabs, discount limit, return window, invoice prefix, UPI ID, store state), audit log |

**Roles:** *admin* — everything; *manager* — everything except users and store settings;
*cashier* — POS, sales history, customers and product lookup (no costs, returns, reports, purchasing,
replenishment or AI). Purchase-order approval and replenishment are for managers and admins.
Admins can use every store and create stores; managers work in the stores assigned to them and manage their
locations; a cashier is assigned exactly one store.

## AI assistant architecture

The application supports two AI engines, selected with `AI_ENGINE`:

- `legacy` — the original four-agent workflow described below. This remains the default unless the setting is changed.
- `unified` — one Trendz AI Assistant using a Plan → Execute → Answer workflow. It reuses the existing authorized read-only tools rather than replacing the underlying inventory, sales or replenishment calculations.

The unified assistant groups tool execution by capability and uses backend-calculated evidence as its source of truth. The legacy workflow remains available for compatibility and comparison. The active engine is reported by the `/api/ai/status` endpoint.

### Legacy four-agent workflow

| Agent | Responsibility |
|---|---|
| **Retail Supervisor** | Reads the question, sends it to the right specialist agents, combines their answers |
| **Inventory Intelligence** | Stock levels and value, low stock, stock by category, stock movements, dead stock; for replenishment questions it also supplies each variant's stock position (on hand plus approved incoming orders) |
| **Sales Intelligence** | Sales and revenue, top products, sales by category and by size/colour, payment mix, daily trend; for replenishment questions it also supplies each variant's demand signals |
| **Stock Replenishment** | What and how much to reorder, before which date and from which supplier; festivals, forecasts, supplier prices and lead times. It runs after the other two and explains the backend's replenishment calculation, cross-checked against their figures |

The legacy agents and the unified assistant are **read-only**: they cannot change stock, prices, sales, payments or purchase orders, and cannot approve anything. Quantities and business recommendations must come from deterministic backend calculations; AI only explains the returned evidence. If the model is unavailable or its answer fails evidence validation, the application uses built-in deterministic analysis rather than accepting an unsupported answer.

### Current AI validation status (31 December 2026)

- **Sales ranking with local Ollama:** passed a manual real-model test. The top-five product names and unit quantities matched the `top_products` supporting data.
- **Replenishment explanation:** not fully passed. The model confused replenishment priority with low-stock status; evidence validation rejected the answer and built-in fallback was used.
- **Transfer-question routing:** not passed. A transfer question was routed to replenishment tools instead of the transfer-evaluation tool; the unsupported answer was rejected and fallback was used.
- **Automated CI:** GitHub Actions workflow #73 passed the backend, frontend and Playwright end-to-end jobs on 31 December 2026.

These checks used simulated demo data. They do not establish forecast accuracy or business performance on real retail data. The two AI limitations above remain outstanding; do not interpret a fallback answer as a successful real-model answer.

## Themes and accessibility

The app has **Light**, **Dark** and **System** themes. **System is the default**: it follows the
device's light/dark setting and switches live when that setting changes. An explicit Light or Dark
choice overrides it.

* **Where to switch:** the Theme switch (three buttons: Light, System, Dark) is in the sidebar footer
  on desktop, in the top bar and the slide-out menu on phones, and in the top-right corner of the
  sign-in page. It works with the mouse, touch and keyboard (arrow keys), and changes the theme at
  once, without reloading the page.
* **Saved per browser:** the choice is stored in the browser's `localStorage` under the key
  `trendz.theme` (`light`, `dark` or `system`), so it survives refreshes and restarts and is shared by
  open tabs. Nothing is saved on the server; another browser or computer has its own choice.
* **No flash of the wrong theme:** a small script in `frontend\index.html` applies the saved theme
  before the page is first drawn.
* **Always light where it must be:** printed or on-screen invoices, barcode label sheets and the POS
  UPI QR code stay black on white in both themes, so they print and scan reliably. Printing from any
  page always uses light colours.
* **Contrast:** both themes target WCAG 2.1 AA — 4.5:1 for normal text, 3:1 for large text, and 3:1
  for form-control borders and the payment-mix chart colours. Disabled controls are deliberately
  faded, as the standard allows. Keyboard focus shows a rose outline or ring in both themes. The
  end-to-end suite checks this on every main page in both themes
  (`frontend\e2e\a11y-contrast.spec.js`).

## Zero-cost AI

The AI assistant works **without any AI model** (`LLM_PROVIDER=none`, the default): the agents answer
with built-in analysis of live store data. No paid APIs or services are used, and the agents can only
read data — they cannot change stock, prices, sales or payments.

Optionally you can use a **free local model with Ollama**. The app never downloads models and only
talks to Ollama on your own computer; if Ollama is closed or missing, answers fall back to built-in
analysis. Set-up on Windows: **[docs/OLLAMA_WINDOWS.md](docs/OLLAMA_WINDOWS.md)**.

## Install and run on Windows

All commands below are for the Windows **Command Prompt (CMD)**: press Win + R, type `cmd`, press Enter.
Run each block one line at a time, or paste the block as a whole.

### 1. Prerequisites (one time)

Install Git, uv (Python manager) and Node.js LTS:

```bat
winget install --id Git.Git -e
winget install --id astral-sh.uv -e
winget install --id OpenJS.NodeJS.LTS -e
```

Close and reopen Command Prompt so the new commands are found, then check them:

```bat
git --version
uv --version
node --version
npm --version
```

uv installs the exact Python version the project needs (3.13.5, from `backend\.python-version`)
automatically in the next step; you do not need to install Python separately.

### 2. Get the code

```bat
git clone https://github.com/Miyaz-U/inventory-management-system.git
cd inventory-management-system
git checkout claude/great-cori-utczv2
```

The application lives on the `claude/great-cori-utczv2` branch.

### 3. Backend (API) — first Command Prompt window

From the `inventory-management-system` folder:

```bat
cd backend
uv sync
copy .env.example .env
uv run python -m app.seed --demo
uv run uvicorn app.main:app --reload --port 8000
```

* `uv sync` installs Python 3.13.5 and all packages (from `pyproject.toml` / `uv.lock`) into
  `backend\.venv`.
* `copy .env.example .env` creates your local settings file (only needed once; answer `No` if it asks
  to overwrite an existing `.env`).
* `app.seed --demo` creates the database (`backend\retail.db`), applies the migrations and loads
  demo data: 8 products / 73 variants, a supplier, 6 customers and 30 days of sales. Without `--demo`
  it only applies migrations and creates the admin user.
* Leave this window open; the API runs at <http://localhost:8000> and its documentation at
  <http://localhost:8000/api/docs>.

**Demo data is simulated and labelled as such.** The store is marked as holding simulated demo data:
every page shows a red *Simulated demo data* banner, and replenishment plans, forecast checks and AI
answers say "simulated". Once you record real sales the banner turns amber (*Mixed data*) and the
fictional demo calendar entries are no longer used.

**Optional 400-day history** (to try seasonal and festival planning) — on a fresh database only,
instead of the plain `--demo` command:

```bat
uv run python -m app.seed --demo --extended-history
```

It adds seasonal demand, weekly simulated restocks and three fictional calendar entries whose names
end in "(simulated)". It takes about 15 seconds. `--extended-history` without `--demo` is rejected.

**Safety:** demo seeding is checked *before* anything is written. It is refused with "Nothing was
changed" (exit code 2) if the database holds any real sale or a product catalogue that the demo seed
did not create, and `--extended-history` is refused on a database that already holds the 30-day demo.
Running `--demo` a second time simply skips. To see the exit code of the last command in CMD:

```bat
echo %ERRORLEVEL%
```

### 4. Frontend — second Command Prompt window

From the `inventory-management-system` folder:

```bat
cd frontend
npm install
npm run dev
```

Open <http://localhost:5173> and sign in. The dev server forwards `/api` to the backend on port 8000.

### Demo logins

| User | Password | Role |
|---|---|---|
| `admin` | `admin12345` (or the `SEED_ADMIN_PASSWORD` value in `backend\.env` when seeding) | Admin |
| `manager` | `password123` | Manager |
| `cashier` | `password123` | Cashier |

Change these passwords (My profile) before real use. On My profile every user can also change their own username (their sign-in name) and full name; every password field has a show/hide button.

### Run as a single server (no dev server)

From the `inventory-management-system` folder:

```bat
cd frontend
npm run build
cd ..\backend
uv run uvicorn app.main:app --host 0.0.0.0 --port 8000
```

The backend then serves the built app from `frontend\dist` at <http://localhost:8000> (other devices
on your network can use `http://<this-PC-IP>:8000`). For real use set `ENVIRONMENT=production` and a
long random `SECRET_KEY` in `backend\.env`.

### Updating an existing database

The migrations run automatically when you start `app.seed`. The multi-store update moves your existing stock
into store `MAIN`, location `MAIN-STOCK`, without changing any quantity. The stock-transfer update adds a
hidden "In transit" location to every store and changes no stock. Back up first, with the backend stopped:

```bat
copy retail.db retail_backup.db
uv run python -m app.seed
```

### Start again with fresh demo data

Stop the backend (Ctrl + C in its window), then from the `backend` folder:

```bat
del retail.db retail.db-shm retail.db-wal
uv run python -m app.seed --demo
```

(`del` may report that the `-shm`/`-wal` files were not found; that is fine.) Use
`--demo --extended-history` instead for the 400-day demo. Never delete a database that holds real sales.

## Configuration

Settings are read from environment variables or `backend\.env` (see `backend\.env.example`).

| Setting | Default | Meaning |
|---|---|---|
| `DATABASE_URL` | `sqlite:///./retail.db` | Database (SQLite file in `backend`) |
| `SECRET_KEY` | dev value | Token signing key — **must** be changed in production |
| `ENVIRONMENT` | `development` | `production` refuses to start with the default secret |
| `ACCESS_TOKEN_MINUTES` | `480` | Sign-in session length |
| `AI_ENGINE` | `legacy` | `legacy` (four-agent workflow) or `unified` (single assistant) |
| `LLM_PROVIDER` | `none` | `none` (built-in analysis) or `ollama` (local, optional) |
| `LLM_MODEL` / `LLM_BASE_URL` | — / `http://localhost:11434` | Ollama model you pulled / local Ollama address |
| `AI_DAILY_REQUEST_LIMIT` / `AI_DAILY_TOKEN_LIMIT` | `30` / `20000` | Per-user daily AI limits |
| `AI_TIMEOUT_SECONDS`, `AI_MAX_LLM_CALLS`, `AI_MAX_RUN_TOKENS`, `AI_MAX_TOOL_CALLS` | `30`, `6`, `6000`, `4` | Per-question AI limits |

Store settings (store name, GSTIN, GST rates and slab, cashier discount limit, return window,
invoice prefix, UPI ID) are edited in the app under **Store settings** (admin).

## Tests

Backend lint and tests with coverage — from the `backend` folder:

```bat
uv run ruff check app tests
uv run pytest --cov=app
```

Frontend unit/component tests and the production build — from the `frontend` folder:

```bat
npm test
npm run build
```

End-to-end tests against the real backend — from the `frontend` folder. The first command is a
one-time download of the test browser:

```bat
npx playwright install chromium
npm run e2e
```

The end-to-end suite starts its own backend on port 8001 with a fresh seeded database
(`backend\e2e.db`) and a Vite server on port 5174, always in built-in AI mode, so your own
`retail.db` is not touched. Run `uv sync` in `backend` first. AI tests use a fake model; no test
calls a real AI service. GitHub Actions runs all of the above on every push
(`.github/workflows/ci.yml`).

## Project layout

```
backend\   app\api (routes), app\services (business rules, replenishment calculations),
           app\ai (agents), app\models.py, app\seed.py, alembic\ (migrations), tests\
frontend\  src\pages, src\components, src\lib, e2e\ (Playwright)
docs\      architecture, roadmap, checklist, Ollama Windows guide
```

## Troubleshooting

* **`'uv' (or 'node', 'npm') is not recognized as an internal or external command`:** close and
  reopen Command Prompt after installing; if it persists, sign out of Windows and back in.
* **Database setup fails with a time-zone error (`No time zone found with key Asia/Kolkata`):** run
  `uv sync` again in `backend`; it installs the `tzdata` package that Windows needs.
* **Port already in use:** find the process with `netstat -ano | findstr :8000` and close it, or use
  another port. For another backend port, start the dev frontend with:
  ```bat
  set "VITE_BACKEND_URL=http://127.0.0.1:8010"
  npm run dev
  ```
  (`set` applies only to that Command Prompt window.)
* **Seeding says "Refused … Nothing was changed":** the database already holds real data, a catalogue
  that was not created by the demo seed, or (with `--extended-history`) the 30-day demo. Use a fresh
  database for demo data.
* **AI answers say "built-in fallback":** Ollama is not running or the model is missing — see
  [docs/OLLAMA_WINDOWS.md](docs/OLLAMA_WINDOWS.md), or set `LLM_PROVIDER=none` in `backend\.env`.

## Limitations

**Multiple stores:** returns go back to the store of the original sale (no returns at another store);
replenishment suggests transfers only of the same variant, with one assumed transfer time for every pair of
stores, and at most one transfer per plan line; transfers carry no cost or freight. Suppliers, price history,
customers and the festival calendar are shared by all stores.

**Out of scope by design:** no loyalty, promotion engine, e-invoicing/e-way bills, payment-gateway integration
(payments are recorded, not processed), offline billing or batch/expiry tracking. GST defaults are
editable and should be confirmed with your tax adviser. SQLite suits a small business on one server; the models avoid
SQLite-only features, but PostgreSQL has not been tested.

**Replenishment forecasting** is a transparent, rule-based method (sales rates with trend, seasonal
and festival factors), not a statistical or machine-learning model. Its limits:

* Accuracy is unproven until real sales history builds up; results on simulated demo data prove
  nothing about real accuracy. The Forecast check tab measures it on your own history.
* Stock-outs are detected from end-of-day stock only, so in-stock days are approximate.
* Seasonality needs at least 12 months of history (until then it is neutral and says so), is worked
  out per category only, and with less than 24 months overall growth is mixed into it.
* Festival and promotion effects come only from calendar entries managers record; past effects count
  as evidence only for entries recorded before the forecast date. Overlapping events use the largest
  change, not the sum.
* After a sudden real jump in demand, the first 2 days stay capped as possible one-off spikes, so
  forecasts made then are slightly low.
* Supplier lead times and order charges keep only their current values; checks on past dates use
  today's values and say so. A missing lead time uses the configured default (14 days), labelled as an
  assumption.
* No external market or trend data is used.

**AI:** the agents' explanations are checked so they cannot invent numbers, but the check cannot catch a
wrong statement that reuses a correct figure. With Ollama, long explanations on large stores may hit
the per-question token limit; the built-in explanation is then shown.

**Themes:** contrast and layout were checked automatically in Chromium only (desktop and an emulated
Pixel 7 phone); Firefox, Safari and real phones and tablets have not been tried. The browser's own
controls (date pickers, open select menus, scroll bars) use the browser's light/dark styling, which
the app does not control. The contrast tests measure computed colours, so they cannot
judge colour-blind distinguishability or the readability of anti-aliased text.
