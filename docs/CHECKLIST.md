# Checklist & Progress (basic scope, revision 3)

Legend: `[x]` done and tested · `[~]` in progress · `[ ]` not started

## Handoff (update at the end of every session)

- **State:** P1–P5 and R1–R5 complete and approved. Light/Dark/System theme T1–T4 done; **T4 waits for owner review.** No further phase is approved.
- **Theme entry points:** `frontend/index.html` (no-flash script), `src/index.css` (`[data-theme]` variable blocks, `--color-field`, print), `src/lib/theme.jsx` (provider, `trendz.theme`, `ThemeToggle`, `useChartColors`); tests `src/lib/theme.test.jsx`, `e2e/theme.spec.js`, `e2e/theme-t2.spec.js`, `e2e/a11y-contrast.spec.js`.
- **R1 entry points:** migration `c12437583bba`; `services/purchase_orders.py` (PO lifecycle, `receive_and_commit`), `services/planning_data.py` (settings, calendar, prices), `services/versioning.py`; `api/purchase_orders.py`, `api/replenishment.py`; `schemas/replenishment.py` (`ReplenishmentConfig`). Close short for partially received POs added (migration `71df9dd56d44`).
- **R2 entry points:** `services/point_in_time.py`, `spike_detection.py`, `supplier_pricing.py`, `replenishment.py`; `api/replenishment_plans.py`; tests `test_replenishment_{spikes,calendar,calc,suppliers,api}.py` with builder `tests/rp_builder.py`. No migration in R2 (tables came in R1).
- **R3 entry points:** `app/ai/replenishment_tools.py` (shared read-only snapshot + 7 tools), `app/ai/graph.py` (routing, replenishment node, cross-check, figure check), `app/ai/tools.py` (`agent_tools`); tests `tests/test_ai_replenishment.py`.
- **R4 entry points:** `frontend/src/pages/Replenishment.jsx`, `PurchaseOrders.jsx`, `lib/replenishment.js`; Suppliers/Settings/Assistant/Purchases extended; tests `src/pages/replenishment.test.jsx`, `e2e/replenishment.spec.js`.
- **R5 entry points:** `services/demo_data.py`, `GET /demo-data` (`api/dashboard.py`), `app/seed.py` (`check_demo_allowed`, `--extended-history`), `Layout.jsx` `DemoDataBanner`; tests `tests/test_demo_seed.py`, R5 block in `replenishment.test.jsx`, `@mobile` test in `e2e/replenishment.spec.js`.
- **Setup:** see `README.md` (Windows) and `docs/OLLAMA_WINDOWS.md` (optional local AI). CI: `.github/workflows/ci.yml`.
- **P4 entry points:** `backend/app/ai/` (`tools.py` read-only tools, `graph.py` LangGraph workflow, `llm.py` provider + budget, `service.py` limits + `ai_runs`), `api/ai.py`; frontend `pages/Assistant.jsx`.
- **P3 entry points:** `services/pos.py` (quote/checkout/returns/exchange), `api/pos.py`, `api/reports.py`; frontend `lib/pos.js`, `pages/POS.jsx`, `Sales.jsx`, `Invoice.jsx`, `Customers.jsx`, `Reports.jsx`.
- **Frontend:** `cd frontend && npm install && npm run dev` (proxies `/api` to :8000); tests `npm test`, `npm run e2e`.
- **Run:** `cd backend && uv run python -m app.seed --demo && uv run uvicorn app.main:app` (docs at `/api/docs`).
- **Tests:** `cd backend && uv run pytest --cov=app`; CI runs everything on push.
- **Key paths:** `CLAUDE.md`, `docs/`, `backend/`, `frontend/`.

## Progress log

| Date | Phase | Summary | Tests | Commit |
|---|---|---|---|---|
| 2026-12-14 | Setup | Repo access verified, README | n/a | `c6dab54` |
| 2026-12-14 | Planning | Revisions 1–2 (superseded) | n/a | `ce2cf0d`, `7a01e10` |
| 2026-12-14 | Planning | Revision 3: basic single-store scope, 3 agents, 5 phases | n/a | `8979a12` |
| 2026-12-14 | P1 backend | Core, models, migration, auth, users, settings, audit, dashboard, seed | 53 passed, 0 failed, 0 skipped; coverage 96%; ruff clean | `0d3e331` |
| 2026-12-14 | P1 frontend | React/Vite/Tailwind shell, login, protected + role routes, dashboard (Recharts), users, settings, profile | Vitest 26 passed; Playwright 8 passed (real API, desktop + mobile); build OK | `71d7156` |
| 2026-12-14 | P2 | Brands, categories, products, variants (SKU + EAN-13), search/barcode lookup, stock in/out/adjust, ledger, WAC, low stock, suppliers, purchases; 9 new pages | pytest 77 passed (97% cov); Vitest 40 passed; Playwright 10 passed | `fb06432` |
| 2026-12-14 | P3 | Server-side quote (GST slabs, line + bill discounts, cashier limit, rounding), idempotent atomic checkout, split cash/UPI/card, invoice numbering, customers, sales history, printable invoice, returns + exchanges, daily/inventory/low-stock reports + CSV; migration `b64eed23dfca` (UPI ID, exchange credit) | pytest 99 passed, 0 failed, 0 skipped (97% cov), ruff clean; Vitest 54 passed; Playwright 12 passed; build OK | `1a327ae` |
| 2026-12-14 | P4 | LangGraph supervisor → inventory/sales agents (parallel) → finalize; 12 read-only tools; Pydantic outputs; deterministic mode (default, no LLM, no cost) + per-step fallback; provider factory (none/anthropic/openai/ollama, optional packages); limits: daily requests/tokens, per-question tokens/LLM calls/tool calls/timeout; `ai_runs` records; AI Assistant page | pytest 122 passed, 0 failed, 0 skipped (97% cov), ruff clean; Vitest 59 passed; Playwright 14 passed; build OK | `4711eae` |
| 2026-12-14 | P4 update | Zero-cost AI: Anthropic/OpenAI removed, `LLM_API_KEY` dropped, Ollama (localhost only, JSON mode, never pulls models) as the only optional provider; `langchain-ollama` added; Windows setup guide | pytest 123 passed (AI 24), ruff clean; Playwright AI spec 2 passed; frontend code unchanged | `f588195` |
| 2026-12-14 | P5 | Final verification, CI workflow, Windows README, full `.env.example`, cross-platform e2e launcher, clearer Ollama-unavailable notes | pytest 124 passed (97.2% cov), ruff clean; Vitest 59 passed; Playwright 14 passed; build OK; clean migrate + seed OK | `3d01a6a` |
| 2026-12-14 | Fix | Tests isolated from developer `backend/.env` and `LLM_*`/`AI_*` variables (Windows run failed 2 AI tests after copying `.env.example`); `tzdata` dependency added for Windows time zones | pytest 125 passed with a `.env` present | see git log |
| 2026-12-15 | Fix | Login show/hide password toggle (74b336c). CI e2e fix: Vite webServer timed out on GitHub runners because it listened on `localhost` (IPv6 `::1`) while Playwright probed `127.0.0.1:5174`; now started with `--host 127.0.0.1` | Vitest 60, build OK, Playwright 14, pytest 125 | see git log |
| 2026-12-15 | Fix | Vitest `shows daily sales and downloads CSV` failed on Windows: lazy-loaded Reports + Recharts load slowly there, and with React 19's 300 ms Suspense reveal delay this exceeded `findBy`'s 1 s wait. Tests now load lazily-loaded pages (Reports, Dashboard, Assistant) in `beforeAll`; assertions unchanged | Vitest 60, build OK; failure reproduced with simulated slow module load, passes after fix | see git log |
| 2026-12-15 | UI | Number-input spinner arrows hidden app-wide via one global rule in `frontend/src/index.css` (WebKit spin-button pseudo-elements + `appearance: textfield`); inputs stay `type="number"` | Vitest 60, build OK, Playwright 15 (new spinner test; fails without the CSS) | see git log |
| 2026-12-15 | R1 | Replenishment foundation: migration `c12437583bba` (8 tables + supplier/settings/purchase fields), versioned supplier prices + festival calendar, supplier lead time/order charge, store state (admin), planning settings, PO lifecycle (self-approval audited, partial receiving, delivery-reference replay/conflict, concurrency-safe) | pytest 217 passed (125 existing + 92 new), 0 failed, 0 skipped, coverage 97%, ruff clean; Vitest 60; build OK; Playwright 15 | see git log |
| 2026-12-15 | R1 follow-up | Close short for partially received POs: mandatory reason, remainder written off per line (`short_closed_qty`), received stock/purchases/movements kept, audit with per-line quantities, no further receiving; migration `71df9dd56d44` (status + received check updated, `closed_at`/`closed_by`) | pytest 228 passed (217 + 11 new), 0 failed, 0 skipped, 97% cov, ruff clean; Vitest 60; build OK; Playwright 15 | see git log |
| 2026-12-15 | R2 | Deterministic replenishment calculations: point-in-time history layer, frozen forward-safe spike rows (calendar view A), calendar view B at T, rates/seasonality/trend/festival factor, today's remaining demand, incoming = ordered − received − written off, supplier comparison (price lists › history ≤ 180 d, MOQ, lead time, feasibility, ties, order charge), saved idempotent plans, recommendation approve/dismiss/MOQ decision, draft POs, backtest (MAE/WAPE/bias + naive baseline, retrospective report separate). Bug fixed: plan list pagination | pytest 315 passed (228 + 87 new), 0 failed, 0 skipped, coverage 97%, ruff clean; Vitest 60; build OK; Playwright 15 | see git log |
| 2026-12-15 | R2 fix | Simulated demo festival entries could act as historical evidence (and stayed visible in mixed data). Now: never evidence; visible only while data known at T is purely simulated (point-in-time); simulated uplift labelled | pytest 320 passed (315 + 5 new; new tests fail on the old code), 97% cov, ruff clean; Vitest 60; build OK; Playwright 15 | see git log |
| 2026-12-15 | R3 | Stock Replenishment Agent: supervisor → inventory + sales (parallel) → replenishment → finalize; 7 read-only tools on one shared snapshot (engine with `persist=False`, nothing saved); fixed tool plans on this route, LLM explains only, explanations with figures not in the data rejected; failing tools contained; status lists 4 agents; Assistant page shows the new agent (no crash) | pytest 347 passed (320 + 27 new; 1 existing status assertion extended for the 4th agent), 97% cov, ruff clean; Vitest 61; build OK; Playwright 16 | see git log |
| 2026-12-15 | R4 | Replenishment page (6 tabs), Purchase orders tab + detail, supplier lead time/order charge/prices, store state, Assistant four agents; fixed a festival-form bug (blank expected change became 0); backend: display-only `target_label` on supplier prices | pytest 348 passed (+1), 97% cov, ruff clean; Vitest 90 (61 + 29 new; menu check gained Replenishment); build OK; Playwright 20 (16 + 4 new) | see git log |
| 2026-12-15 | R5 | Demo marked simulated + banner; safe seeding (validated before writes); optional 400-day history; UTC demo timestamps; phone layouts for Replenishment/PO/Suppliers; docs | pytest 362 passed (97% cov), ruff clean; Vitest 95 passed; Playwright 21 passed; build OK | `cda461d` |
| 2026-12-15 | R5 docs | README: four agents, replenishment features and real forecasting limitations (removed "no demand forecasting"), Windows instructions rewritten for Command Prompt; paths, seed flags and branch checked against the code | docs only; links and seed CLI checked | `585f65a` |
| 2026-12-15 | R5 docs | `docs/OLLAMA_WINDOWS.md` rewritten for Command Prompt, four agents, manual-only model download (warns that `ollama run` pulls a missing model); labels, loopback rule and defaults checked against code | docs only; provider/fallback tests 7 passed | `a5ae7f7` |
| 2026-12-15 | R5 docs | P4 checklist updated to the four-agent workflow (order, tool lists, explanation-only replenishment agent), checked against `app/ai/graph.py` and `app/ai/tools.py` | docs only; `test_ai_replenishment.py` 27 passed | `66c258a` |
| 2026-12-15 | UI fix | All text areas non-resizable: one global base rule in `index.css` (`resize: none !important; overflow-y: auto`), covers current and future textareas | Vitest 96 passed; Playwright 22 passed; build OK | `18c8936` |
| 2026-12-15 | UI fix | Text-area browser test compares size only (async banner/form data moved the box down the page in full runs) | Playwright 22 passed in 3 consecutive full runs | `082f95f` |
| 2026-12-15 | Theme T1 | Light/Dark/System foundation: dark variable remap + explicit light restore block (`index.css`), fixed tokens for T2, no-flash inline script (`index.html`), `lib/theme.jsx` (provider, localStorage `trendz.theme`, System follows device live, other tabs sync, accessible toggle); toggle in sidebar, mobile header, slide-out menu, Login | Vitest 104 passed; Playwright 27 passed; build OK; ESLint (temporary install) clean | `d31c901` |
| 2026-12-15 | Theme T2 | Ink tokens for sidebar / Login panel / POS amount-due; solid rose + danger buttons fixed; themed scrim (black in dark); `useChartColors()` for Dashboard + Reports; invoice, label sheet and UPI QR in `data-theme="light"` areas; print forces light | Vitest 106 passed; Playwright 33 passed; build OK; ESLint (temporary) clean | see git log |
| 2026-12-15 | Theme T3 | Audit of 198 views (every page, dialog, all 6 Replenishment tabs, assistant answer, NotFound, error/empty/form-error states; light + dark; desktop + phone): no sideways scroll; contrast fixes: muted `text-slate-400` → `slate-500`, global readable `::placeholder`, sidebar headings `ink-400`, NotFound link `brand-700`, Assistant read-only note `slate-600`; focus ring (rose outline/ring) visible in both themes | Audit: 0 non-exempt text failures (disabled controls exempt); Vitest 106; Playwright 33; build OK; ESLint (temporary) clean | see git log |
| 2026-12-15 | Theme T3 follow-up | Light-mode non-text contrast: form-control border token `--color-field` (#7b8799 light, dark keeps its previous `slate-300` remap) on inputs, selects, text areas and the POS checkbox; light payment-mix colours cash `#059669`, card `#0284c7` | Light borders 1.48 → 3.48–3.64:1 (77 controls, 15 pages); pie cash 2.54 → 3.77, card 2.77 → 4.10; audit unchanged; Vitest 107; Playwright 33; build OK; ESLint clean | see git log |
| 2026-12-16 | Theme T3 dark borders | Dark `--color-field` raised from the `slate-300` remap (#475569) to #5c6b81; light value and light-only/print areas unchanged (#7b8799) | Dark borders 2.35–2.66 → 3.29–3.72:1 (91 controls, 17 pages, desktop + phone); light 3.48–3.64:1 unchanged; audit 198 views clean; Vitest 107; Playwright 33; build OK; ESLint clean | see git log |
| 2026-12-16 | Date-dependent test fix | `test_extended_demo_supports_seasonal_festival_and_backtest_scenarios` assumed a festival-category item would need a reorder on the run date (false on 16 Dec); it now empties the best-selling Kurti/Dress through the stock-out API and checks that item's seasonal index and simulated, labelled +60 % festival effect (never historical evidence). Test-only | Passes on today and 6 simulated dates; backend 362 passed; CI green | `e7e3224` |
| 2026-12-16 | Theme T4 | Permanent WCAG AA suite `e2e/a11y-contrast.spec.js`: text 4.5:1 / large 3:1 (incl. chart labels, placeholders, field values, badges, links, alerts), form-control borders and pie colours 3:1, no horizontal overflow; 32 desktop views × 2 themes + 8 phone views × 2 themes; disabled controls the only exemption (probe test); waits for transitions to settle. Found and fixed: validation border `ring-red-400` 2.89:1 → `ring-red-600`. README theme + accessibility section and limitations | Backend 362 passed (97 %); Vitest 107; Playwright 38 (incl. 5 contrast tests; contrast suite stable over 3 runs); mutation checks (light borders, pie colour) fail it as expected; screenshot audit 198 views clean; build OK; ESLint clean | see git log |
| 2026-12-16 | Dashboard Refresh fix | Refresh kept old figures on screen while reloading (spinner only when no data) and gave almost no feedback; now `reload({ clear, fresh })` in `useApi` (one reload at a time, cancelled on unmount, `cache: 'no-store'` via `api()`), Dashboard clears figures, shows a loading state and a busy "Refreshing…" button, and on failure shows the error with Try again | Vitest 112 (5 new); Playwright 39 (1 new: sale added, product renamed, product deactivated through the API, then one Refresh shows exactly the new state); backend 362; build OK; ESLint clean | see git log |
| 2026-12-16 | Dashboard skeleton | `components/DashboardSkeleton.jsx` (new, no skeleton existed): 4 stat cards, sales-trend bars, payment-mix ring + legend, 5-row top-products table in the Dashboard's own grid; theme-aware `bg-slate-200` placeholders, `motion-safe:animate-pulse`; `role=status` with the same "Loading the latest figures…" announcement; replaces the spinner on first load and Refresh. Refresh logic unchanged | Vitest 112 (refresh tests extended); Playwright 41 (2 new: Light/Dark/System + reduced motion, phone layout); build OK; ESLint clean | see git log |
| 2026-12-16 | App-wide skeleton UI | New shared `components/Skeleton.jsx` (bones, text, heading, stat card, card, table with real column headings, chart, thumbnail, field/form, list; region layouts Table/List/Form/Detail/Page). Every page-level spinner replaced: app start-up + lazy-page fallback, 9 list pages + Users/Catalog/Reports stock tab (table skeleton on every reload incl. search/filter/page, decision A), product/purchase/PO/sale detail, invoice, labels, product/PO/settings forms, supplier-prices and customer-history dialogs, all Replenishment tabs, Assistant status. Dashboard skeleton moved onto the shared parts. Kept: button spinners, dropdown "Loading…", POS "Calculating…", Assistant routing status (decision B); empty and error states unchanged | Vitest 119 (7 new); Playwright 47 (6 new: 11 pages × light/dark, System, reduced motion, error, search, phone); backend 362; build OK; ESLint clean | see git log |
| 2026-12-16 | Ollama agent failures (llama3.2:3b) | (1) Supervisor "Model output did not match Route: Field required": the prompt pasted the raw JSON schema and Ollama ran in plain JSON mode, so a small model could return a copy of the schema or omit `reason`. `structured()` now sends each schema as Ollama's `format` (constrained decoding; plain JSON retried on older Ollama), describes fields in plain text, unwraps single-key wrappers, and names the failing field; invalid output still falls back to keyword routing. (2) Sales "demand_signals failed (AttributeError)": a variant with no forecast at any level (e.g. a new product without sales) has `rate = None`; the tool called `.get` on it. Figures unchanged | Backend 378 (16 new, real ChatOllama client against a local fake Ollama server); Vitest 119; Playwright 47; build OK; ruff clean. Not run against a real model here | see git log |
| 2026-12-16 | AI evidence consistency | Root cause: only the replenishment agent's model text was checked, and only for invented numbers; inventory/sales summaries and the final answer were shown unchecked, so a model could state order quantities, call a 25-unit variant low stock or advise ordering when the calculation recommends nothing; built-in texts also mixed threshold advice ("raise a purchase") with calculated orders. New `app/ai/evidence.py` checks every model text against complete calculated sets (low stock, dead stock, falling demand, recommended SKUs, allowed order quantities, zero recommendations); failing text falls back to built-in text. Final answer always leads with the calculation's result (incl. "recommends no orders"); low-stock-without-order explained with reason; missing rates labelled insufficient history; findings deduplicated; advice labelled `Advice:` vs `Calculated:` | Backend 404 (26 new); Vitest 119; Playwright 47; build OK; ruff clean | see git log |
| 2026-12-16 | AI evidence: per-SKU order quantities | Gap: allowed order quantities were one global set, so "order 25 units of SKU-A" passed when 25 was calculated only for SKU-B. `replenishment_recommendations` now also returns a private SKU→quantity map (recommended qty + MOQ-adjusted qty per SKU); `Evidence.check` splits each order sentence into clauses and checks every quantity against the calculated quantities of the SKU or product named in that clause, naming the SKU the quantity belongs to when swapped. A quantity with no SKU (e.g. a total) is still checked against the global set. Zero-recommendation, unsupported-SKU, low/dead/falling and missing-history checks unchanged | Backend 421 (17 new); Vitest 119; build OK; ruff clean | see git log |
| 2026-12-16 | AI `variant_stock` listing | Root cause: an Ollama-planned `variant_stock(query="*")` ran `ILIKE '%*%'`, matching a literal asterisk, so 0 rows came back while the Stock page showed 8; the tool also required a query, included deactivated variants (Stock page excludes them), capped at 30 rows silently, and the no-LLM planner never called it. Now: `*`, `%`, "all", empty or no query list every active variant; same filter and order as `GET /inventory`; returns `total`, `listed`, `truncated`; no-LLM planner calls it for variant/SKU listing questions; built-in text lists each row (SKU, product, colour, size, stock, reorder level) or says none were found | Backend 436 (15 new); ruff clean | see git log |
| 2026-12-17 | AI inventory summary contradiction | Root cause: the inventory agent's built-in summary was written only from `stock_summary`; when the plan ran only `variant_stock` (as the model planned), the summary was empty and became "No inventory data found." while the findings listed all 8 rows. A model summary saying "no data" was also not checked against the results. Now the summary states what `variant_stock` returned (found with count / none found / truncated "only the first N … incomplete"), and "No inventory data found." is used only when no tool returned anything. Evidence check rejects model text claiming no records/data were found when the tools returned records (agent summary and final answer), falling back to the built-in text | Backend 447 (11 new); Playwright 47; ruff clean | see git log |
| 2026-12-17 | Low-stock boundary (stock = reorder level) | Root cause: low stock was defined everywhere as `stock_qty <= reorder_level`, so TSH100-BLA-S (5 on hand, level 5) was counted as low (`Total low: 1`) and the agent advised reviewing it, while its explanation said stock equals the level. Now one shared rule `queries.low_stock_condition()` = strictly `stock < reorder_level`, used by the AI tools (`low_stock_items`, `stock_summary`), replenishment `low_stock_not_recommended`, `GET /inventory?low_only`, `GET /inventory/low-stock`, `/reports/low-stock`, Dashboard count and the three frontend highlights; `total_low` now counts the same set as the listed items; wording "at or below" → "below" | Backend 455 (8 new, `test_low_stock_boundary.py`); Vitest 119; Playwright 47; build OK; ruff + ESLint clean | see git log |
| 2026-12-17 | Inventory reorder advice vs threshold | Root cause: on an inventory-only route (no replenishment calculation) the model's recommendations were shown unchecked — the evidence check only judged ordering advice against the replenishment calculation — so "Reorder TSH100-BLA-S" (5 of 5) appeared while the findings said it was not below its level. Now the inventory agent's recommendations always come from the same filtered `low_stock_items` records (model recommendations never used); a deterministic finding states the threshold result ("N product variant(s) are strictly below their reorder level: …" or "No product variants are strictly below their reorder level."); with no qualifying variant there is no recommendation; the evidence check rejects reorder advice for a SKU not in the strictly-below set when no replenishment calculation ran; the supervisor drops any recommendation contradicting any agent's data. Replenishment-route behaviour (forecast-based orders) unchanged | Backend 464 (9 new); see report | see git log |

## P1 — Foundation & dashboard
- [x] Backend project (uv, Python 3.13.5), config, DB session, error handling, security headers
- [x] All models + Alembic initial migration (verified: models = migration, clean upgrade, re-run no-op)
- [x] Auth (login, JWT, Argon2, login rate limit), role dependencies, users API, settings API, audit log API
- [x] Dashboard endpoint; seed script (`python -m app.seed [--demo]`, idempotent)
- [x] Shared helpers: GST-inclusive tax split, slab rate, rupee rounding, EAN-13/SKU, FY invoice numbering
- [x] Frontend: Vite + React + Tailwind, router, auth context, responsive layout, login, dashboard, users, settings, profile
- [x] Frontend tests: Vitest + RTL (26) and Playwright integration against real backend (8)
- [x] Tests: auth, role matrix, users, settings, audit, dashboard, migration/seed, helpers (53 passed)

## P2 — Products & inventory
- [x] Brands, categories, products (price ≤ MRP), variant generator, unique SKU + internal EAN-13 (skips used codes)
- [x] Variant search (name/style/SKU/barcode) and barcode/SKU lookup
- [x] Inventory service (single write path): stock-in/out/adjust, ledger, weighted-average cost, whole-unit rule, low stock
- [x] Negative stock blocked by service (409) and DB CHECK; optimistic-lock conflicts return 409
- [x] Suppliers, purchases (atomic: all items or nothing; PUR/FY numbering; updates stock + avg cost)
- [x] Frontend: products list/form/detail, size×colour generator, variant edit, barcode labels (own EAN-13 SVG), brands & categories, stock (in/out/adjust dialogs, low-stock filter), movements, suppliers, purchases (scan to add)
- [x] Tests: backend 24 new (validation, roles, WAC, negative stock, ledger invariant on 60 random ops, atomic purchases); Vitest 14 new; Playwright 2 new flows

## P3 — POS & sales
- [x] Pricing/discount/GST engine, `/pos/quote` — totals always recomputed server-side; client totals rejected (422)
- [x] Checkout: one transaction, idempotency key (replay returns the same bill, 409 for another user), split payments, cash change, `PREFIX/FY/000001` numbering
- [x] UPI: QR shown from store UPI ID is display-only; server refuses UPI payments not confirmed by the cashier
- [x] Customers (CRUD, phone lookup, quick-add at POS, purchase history), sales history + detail, printable GST invoice
- [x] Returns (manager/admin, window, proportional refunds that reconcile to the bill total, stock back at original cost) and exchanges (credit applied to the new bill; balance paid or refunded)
- [x] Reports (daily sales, payment mix, top products, inventory valuation, low stock; CSV)
- [x] Frontend: POS, invoice print, sales, returns/exchanges, customers, reports; cashier home is now POS
- [x] Tests: tax/rounding, discount limits, checkout atomicity, idempotency, payment rules, returns/exchanges, reports, roles; E2E incl. lost-response retry

## P4 — Multi-agent AI
- [x] LLM provider factory + usage limits (provider `none` by default; only local Ollama supported — paid cloud providers removed; no model downloads; loopback URL only)
- [x] Windows guide `docs/OLLAMA_WINDOWS.md` + `backend/.env.example`; fallback verified with Ollama configured but not running
- [x] Read-only tools with per-agent allow-lists, Pydantic-validated args and sessions that refuse any flush: Inventory 6 + `inventory_position`, Sales 6 + `demand_signals` (planning tools added in R3), Stock Replenishment 5 (`replenishment_recommendations`, `supplier_options`, `festival_outlook`, `latest_saved_plan`, `forecast_accuracy`)
- [x] LangGraph workflow with four agents — Retail Supervisor, Inventory Intelligence, Sales Intelligence and (added in R3) Stock Replenishment — sharing one workflow state; structured Pydantic outputs; supervisor cross-check (best sellers low on stock)
- [x] Execution order (`app/ai/graph.py`): replenishment questions run Supervisor → Inventory and Sales in parallel → Stock Replenishment (once, after both) → final response; other questions run Supervisor → Inventory, Sales or both → final response
- [x] Stock Replenishment Agent explains only: every quantity, date, priority and supplier comes from the deterministic backend replenishment calculation (one read-only snapshot per question, nothing saved); explanations with figures not in the calculated results are rejected; it cannot modify inventory, purchase orders or stock records
- [x] Deterministic mode + per-step fallback (provider error, bad output, timeout, budget), `ai_runs` record + trace, `/ai/status|ask|runs`
- [x] Frontend AI Assistant page: handling agents, mode, key figures, findings, advice-only recommendations, notes, trace + supporting data, usage, history (managers/admins only)
- [x] Tests with a scripted fake LLM: routing, outputs, LLM mode, denied/invalid tools, write blocked, fallback, timeout, daily/per-question limits

## P5 — Testing & delivery
- [x] Full pytest + coverage — 124 passed, 0 failed, 0 skipped; coverage 97.2% (CI gate 90%); ruff clean
- [x] Vitest — 59 passed (5 files); production build OK
- [x] Playwright end-to-end suite against the real backend — 14 passed, 0 failed (13 desktop + 1 mobile), fresh seeded DB, `LLM_PROVIDER=none`
- [x] Clean database: `alembic upgrade head` (2 migrations) + `alembic check` (no drift) + `app.seed --demo` (8 products, 73 variants, 202 sales, 6 customers)
- [x] Real server, `LLM_PROVIDER=none`: SPA, `/api/docs`, dashboard, AI (both agents, 0 tokens) OK
- [x] Real server, `LLM_PROVIDER=ollama` with Ollama not running: AI falls back to built-in analysis with a clear note; `openai` refused
- [x] Playwright backend launcher made cross-platform (`frontend/e2e/start-backend.mjs`, works on Windows)
- [x] GitHub Actions workflow `.github/workflows/ci.yml` (backend lint + migrations + seed + pytest/coverage; frontend Vitest + build; Playwright e2e)
- [x] README: features, Windows install/config/run, demo logins, tests, troubleshooting, limitations; links `docs/OLLAMA_WINDOWS.md`
- [x] Final report

## R1 — Replenishment foundation & purchasing
- [x] Migration `c12437583bba`: upgrade, `alembic check` (no drift), downgrade → `b64eed23dfca` → upgrade with data kept (tested)
- [x] Supplier `lead_time_days` (0–365) and `order_charge` (≥ 0), API + DB checks; existing supplier PATCH contract kept
- [x] Versioned supplier price lists (variant or product; MOQ, pack size, validity; overlap 409; stale 409; history; no delete)
- [x] Versioned festival calendar (states, categories, % change, prep days; duplicates 409; simulated entries read-only; history; no delete; point-in-time boundary test)
- [x] Planning settings (defaults = approved plan, bounds on every value, cross-field rules, customised fields, audit)
- [x] Store state (ISO 3166-2:IN, admin-only via Store settings; omitted = kept)
- [x] PO lifecycle draft → pending → approved/rejected → partially received → received, cancel; self-approval audited; expected-date source (manual/supplier/default)
- [x] Receiving: unique normalised delivery reference per PO, identical repeat replays (no stock/audit change), differing repeat 409, over-receipt/not-on-order/future-date/duplicate lines rejected, stock via existing purchase service; concurrency tests (4 identical → 1 receipt; 2 competing → 1 succeeds)
- [x] Direct purchase entry unchanged; managers/admins only (cashier 403)
- [x] Close short (follow-up): partially received only, reason required, remainder excluded from incoming, audit, receiving blocked afterwards; status handling tested for every other state; migration `71df9dd56d44` round trip

## R2 — Replenishment calculations
- [x] Point-in-time `History` (sales, returns by processing time, movements, prices/calendar by `recorded_at`, PO approvals/receipts/close short); seeded 50-change no-leakage test
- [x] Days in stock from movements (1 / partial 0.5 / 0; excluded before first movement)
- [x] Frozen spike classification (median/MAD, zero-MAD fallback, cap, 3-of-7 confirmation from the confirming day only); incremental = full rebuild; stored rows never recomputed; retrospective festival can't change frozen rows or earlier forecasts (examples 1–3 hand-calculated)
- [x] Rates (28/90 blend, Ŝ adjustment, fallbacks with weak support), seasonal index with evidence, trend limits, festival factor (max, history beats configured %)
- [x] Quantity, stock-out date, order-by date, priority, lost sales; today's remaining demand not double counted
- [x] Supplier comparison: precedence, 180-day history limit, inactive/expired/not-yet-valid, MOQ extra units/cost, order charge, default lead time labelled, feasibility, ties (lead time → on-time ≥ 3 → recency → name), historical label
- [x] Indicators: falling demand, excess stock, dead stock (independent)
- [x] Plans on demand, idempotent; approve/dismiss/MOQ decision; draft POs once; superseded plan 409; audit; cashier 403; analysis endpoints read-only
- [x] Backtest: origins, MAE/WAPE/bias, naive baseline, sufficient/insufficient groups, simulated label, retrospective report separate
- [x] Every one of the 32 planning settings has an effect test (registry test)
- [x] Simulated festival entries: never historical evidence; ignored for actual/mixed data (simulated-only, actual, mixed, point-in-time label and frozen spike-row tests)

## R3 — Stock Replenishment Agent
- [x] Fourth agent in the LangGraph graph; specialists run first (parallel), replenishment once, then finalize
- [x] Routing (keywords + LLM route normalised to include both specialists); existing routes unchanged
- [x] Read-only tools per agent; shared snapshot at one instant T; no plan/recommendation/spike row/audit/PO written (tested)
- [x] Deterministic explanation of each recommendation from calculated figures; uncertainty notes (data label, weak support, assumed lead time, simulated festivals)
- [x] Fake-LLM tests: explanation only, invented figures rejected, provider failure and timeout fall back with full figures
- [x] Failures: failing tool / failing calculation contained, no invented quantities
- [x] Assistant page renders the new agent (minimal; full UI in R4)

## R4 — Replenishment frontend
- [x] Replenishment page: plan, falling demand, excess & dead stock, festival calendar, planning settings, forecast check
- [x] Evidence with source labels, seasonal evidence, uncertainty, supplier comparison (price source/date, feasibility, MOQ cost)
- [x] Approve (MOQ accept/decline), dismiss with reason, draft POs; superseded plan reported
- [x] Purchase orders tab + lifecycle screens (receive with delivery reference, close short); direct purchases unchanged
- [x] Suppliers: lead time, order charge, versioned price list; store state (admin only); Assistant shows four agents
- [x] Manager/admin only (nav, routes, API); Vitest + Playwright tests

## R5 — Demo data, docs & regression
- [x] Default 30-day demo marked simulated (`demo_data_info`); banner on every page (simulated / mixed)
- [x] Optional 400-day history behind `--demo --extended-history`; fictional calendar entries labelled simulated
- [x] Seeding validated before any write: real sales, unmarked catalogue, extended over default refused; repeat is a no-op
- [x] Simulated evidence never used for actual/mixed data (point-in-time label; AI answers disclose mixed data)
- [x] Demo timestamps stored as true UTC (pre-existing IST offset bug)
- [x] Phone layouts: Replenishment cards with full-width evidence; PO items and Suppliers keep key columns/actions on screen
- [x] README, ARCHITECTURE §12.4b/§12.5, ROADMAP, checklist updated; full regression + CI

## Theme — Light / Dark / System
- [x] T1 foundation: variables, no-flash script, provider + persistence, toggle (sidebar, mobile header, slide-out menu, Login), tests
- [x] T2 special cases (sidebar/Login panel/POS total ink, solid buttons, backdrops, mobile header), chart colours, light-only invoice/labels/QR + print
- [x] T3 every page in both themes (desktop + phone), contrast check
- [x] T4 permanent contrast tests (`e2e/a11y-contrast.spec.js`), README theme + accessibility docs, final regression
