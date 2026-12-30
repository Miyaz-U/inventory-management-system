"""LangGraph supervisor workflow.

    supervisor → (inventory | sales | both) → finalize
    supervisor → inventory + sales (in parallel) → replenishment → finalize      (replenishment questions)

The Stock Replenishment Agent runs after the two specialists and reads their results from the shared state; every
figure it uses comes from the deterministic replenishment calculation (read-only, nothing saved).

Agents only read data through `tools.run_tool`, which enforces each agent's own tool list and a
read-only session. With no LLM (default) every step is deterministic; with an LLM, any failure or
exhausted budget in a step falls back to the deterministic version of that step.
"""

import operator
import re
import time
from decimal import Decimal
from typing import Annotated, Any, TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from sqlalchemy import func, select

from app.ai import tools as T
from app.ai.evidence import (
    NOT_ORDER_RE,
    ORDER_RE,
    SKU_RE,
    Evidence,
    calculation_statement,
    dedupe,
    is_supplier_question,
    public,
    ranking_basis,
    unsupported,
)
from app.ai.llm import LLMError, structured
from app.ai.schemas import AgentResult, AgentSummary, FinalAnswer, Route, ToolPlan
from app.models import ProductVariant, Store, User
from app.services.queries import today_local
from app.services.stores import can_access

NODE = {"inventory": "inventory_agent", "sales": "sales_agent", "replenishment": "replenishment_agent"}
SPECIALISTS = ("inventory", "sales")

SUPERVISOR_PROMPT = (
    "You are the Retail Supervisor of a single fashion store. Decide which specialist(s) should answer: "
    "'inventory' (stock levels, low/out of stock, reorder, dead or slow stock, stock value, movements) and/or "
    "'sales' (revenue, bills, best sellers, trends, categories, sizes, colours, payment methods). "
    "Choose both for general or mixed questions. Choose 'replenishment' for what/how much/when to order, restocking, "
    "demand forecasts, festivals and suppliers; it always works with both 'inventory' and 'sales'."
)
EVIDENCE_RULES = (
    " Rules for numbers: copy every number exactly as it appears in the data (stock, reorder level, price, value, "
    "percentage, date, count); never estimate, round, convert (no lakh/thousand), add up, subtract, average or "
    "work out percentages; if a number is not in the data, describe it in words or leave it out. Copy SKUs and "
    "product names exactly. Do not number your sentences or list items. Plain sentences without numbers are fine. "
    "Keep it short: a summary of at most 3 sentences and at most 5 findings."
    " Never state an order or restock quantity "
    "unless it is a recommended_qty from replenishment_recommendations; if total_recommendations is 0, say that the "
    "replenishment calculation recommends no orders. Only call an item low stock if it is in low_stock_items, dead "
    "stock if it is in dead_stock, falling demand if falling_demand is true. A null or missing value (e.g. no "
    "units_per_day because of insufficient sales history) means unknown: never treat it as zero demand or as a "
    "falling trend. Label general suggestions as advice. Amounts are in INR."
    " sales_summary figures (gross_sales, refunds, net_sales, bills, items_sold) are store-wide totals for all "
    "products together: never attribute them to one product. Product names and a product's own quantity or revenue "
    "come only from top_products; if top_products is missing, say that the product ranking cannot be verified."
    " In supplier_options, eligible (has a usable price), can meet date (arrival on or before the required date) "
    "and recommended are different things; a purchase_history price is a historical purchase price, not a current "
    "quotation; a lead time with lead_time_source 'default' is an assumption, not a supplier figure. Only the "
    "supplier named in recommended is recommended; if recommended is null, no supplier is recommended (never call "
    "the lowest historical price a recommendation). If supplier_options lists suppliers, never say that no "
    "supplier data exists."
)
INVENTORY_RECS_NOTE = (" Leave recommendations as an empty list: they are generated from the stock records by the "
                       "backend.")
AGENT_PROMPTS = {
    "inventory": "You are the Inventory Intelligence Agent. You analyse stock using read-only tools only.",
    "sales": "You are the Sales Intelligence Agent. You analyse sales using read-only tools only.",
    "replenishment": "You are the Stock Replenishment Agent. You explain the deterministic replenishment calculation "
                     "(quantities, order-by dates, suppliers, festivals) using read-only tools only. You never "
                     "calculate, change, approve or place orders yourself. Transfer options (transfer_options, "
                     "transfer_evaluation) are calculated too: name a donor store, transferable, suggested and "
                     "remaining quantities and arrival dates only exactly as given, say the transfer time is an "
                     "assumption, and never suggest a transfer that is not listed. A transfer is a recommendation "
                     "only; you never create one.",
}


class State(TypedDict, total=False):
    question: str
    route: list[str]
    route_reason: str
    results: Annotated[list[dict], operator.add]
    trace: Annotated[list[dict], operator.add]
    limitations: Annotated[list[str], operator.add]
    fallbacks: Annotated[list[str], operator.add]
    answer: dict
    scope: dict  # the selected store and any other store named in the question (see store_scope)


def _ctx(config: RunnableConfig) -> dict:
    return config["configurable"]


def _inr(v: Any) -> str:
    d = Decimal(str(v)).quantize(Decimal("1"))
    sign, n = ("-" if d < 0 else ""), f"{abs(int(d)):d}"
    head, tail = n[:-3], n[-3:]
    head = re.sub(r"(\d)(?=(\d{2})+$)", r"\1,", head)
    return f"{sign}₹{head + ',' if head else ''}{tail}"


# ---------------------------------------------------------------- deterministic helpers

INV_WORDS = ("stock", "inventor", "reorder", "low", "out of", "dead", "slow", "ageing",
             "aging", "movement", "available", "availability", "on hand", "shortage", "value")
SALES_WORDS = ("sale", "sell", "sold", "revenue", "bill", "best", "top", "trend", "payment", "upi", "cash", "card",
               "size", "colour", "color", "turnover", "earn", "income", "popular", "customer", "today", "week",
               "month", "growth", "perform")


GENERAL_WORDS = ("overview", "overall", "summary", "summarise", "summarize", "business", "store doing", "how are we",
                 "how is the store", "health")


REPL_WORDS = ("replenish", "restock", "what to order", "what should i order", "what should we order",
              "how much to order", "how much should", "how many should", "how many to order", "order quantit",
              "purchase plan", "order plan", "forecast", "demand", "festival", "supplier", "lead time", "moq",
              "safety stock", "order by", "stock-out", "stockout", "transfer", "donor", "spare", "another store",
              "other store")
TRANSFER_WORDS = ("transfer", "donor", "spare", "another store", "other store", "other branch", "another branch")


def is_transfer_question(q: str) -> bool:
    return _has(q.lower(), TRANSFER_WORDS)


_BRACKETS = re.compile(r"\s*\([^)]*\)")


def _phrase(text: str, phrase: str, flags=re.I):
    return re.search(rf"(?<![\w-]){re.escape(phrase)}(?![\w-])", text, flags)


# A store written in the question: capitalised words (or an upper-case code) next to Store/Branch/Shop/Outlet,
# e.g. "Branch Three", "Alpha Store", "store BR9". Lower-case phrases ("another store", "our store") are not names.
_STORE_WORD = r"(?:store|branch|shop|outlet|showroom)"
_NAME_WORD = r"(?:[A-Z][\w&'-]*|\d+)"
STORE_MENTION_RE = re.compile(rf"\b(?:{_NAME_WORD}\s+){{1,3}}(?i:{_STORE_WORD})\b(?:\s+{_NAME_WORD})?"
                              rf"|\b(?i:{_STORE_WORD})\s+(?:code\s+)?(?:{_NAME_WORD}\s*){{1,3}}")
_NOT_NAME = {"which", "what", "can", "could", "does", "do", "did", "is", "are", "the", "a", "an", "our", "my", "your",
             "this", "that", "another", "other", "any", "each", "every", "use", "show", "should", "will", "would",
             "evaluate", "identify", "please", "how", "much", "many", "from", "to", "for", "at", "in", "of", "and",
             "or", "between", "whether", "if", "give", "tell", "list", "compare", "transfer", "move", "send", "stock",
             "sku", "code"}
# Who receives and who gives, from the words next to a store: "from X" / "X can transfer" = donor; "to X", "for X",
# "X needs" = receiving. "to us", "for our store" = the selected store receives; "from us" = it gives.
_DONOR_BEFORE = re.compile(r"\bfrom\s+(?:the\s+)?$", re.I)
_RECV_BEFORE = re.compile(r"\b(?:to|for|into|at|in)\s+(?:the\s+)?$", re.I)
_DONOR_AFTER = re.compile(r"^\s+(?:(?:can|could|will|should|to)\s+)?(?:transfer|send|spare|give|supply|ship)\b", re.I)
_RECV_AFTER = re.compile(r"^\s+(?:needs?|requires?|is short|receives?|gets?)\b", re.I)
_US = r"(?:us|our store|our shop|this store|my store|here)\b"
_US_RECEIVES = re.compile(rf"\b(?:to|for|into)\s+{_US}", re.I)
_US_GIVES = re.compile(rf"\bfrom\s+{_US}", re.I)


def _role(q: str, start: int, end: int) -> str | None:
    before, after = q[max(0, start - 30):start], q[end:end + 40]
    donor = bool(_DONOR_BEFORE.search(before) or _DONOR_AFTER.search(after))
    recv = bool(_RECV_BEFORE.search(before) or _RECV_AFTER.search(after))
    return None if donor == recv else ("donor" if donor else "receiving")


def _clean_mention(text: str) -> str:
    words = [w for w in text.split() if not SKU_RE.fullmatch(w.strip(".,;:?!"))]  # a SKU is not a store name
    while words and words[0].lower() in _NOT_NAME:
        words.pop(0)
    while words and words[-1].lower() in _NOT_NAME:
        words.pop()
    return " ".join(words)


def store_scope(db, q: str, selected_id: int) -> dict:
    """Which store receives and which gives, as the question states it. Stores are matched exactly by code (as
    written, upper case) or name (bracketed text such as "(simulated)" ignored). A store name that matches no store
    is reported, never replaced by the selected store. Read-only.

    status: selected (the selected store receives: no store named, or "to us"/"for our store"), named (one other
    store receives), no_destination (a donor is named but not the receiving store: ask, never assume the selected
    store), ambiguous (the direction or the receiving store is unclear: ask), unknown (a store named in the question
    does not exist), inactive (the named receiving store is not active)."""
    sel = db.get(Store, selected_id)
    hits = []  # (store, label, start, end): every place a store is named
    for st in db.scalars(select(Store).order_by(Store.id)):
        for n, flags in [(n, re.I) for n in {st.name, _BRACKETS.sub("", st.name).strip()} if n] + [(st.code, 0)]:
            hits += [(st, n, m.start(), m.end())
                     for m in re.finditer(rf"(?<![\w-]){re.escape(n)}(?![\w-])", q, flags)]
    # a name inside a longer matched name is the longer one ("Branch Two" in "Branch Two Annex")
    hits = [h for h in hits if not any(o is not h and o[2] <= h[2] and h[3] <= o[3] and (o[3] - o[2]) > (h[3] - h[2])
                                       for o in hits)]
    # Store-like names that are no store: "Branch Three" when there is none.
    known = [(a, b) for _, _, a, b in hits]
    unknown = []
    for m in STORE_MENTION_RE.finditer(q):
        if any(a < m.end() and m.start() < b for a, b in known):
            continue
        name = _clean_mention(m.group(0))
        if name and name.lower().strip() not in {"store", "branch", "shop", "outlet", "showroom"} and \
                any(w[0].isupper() or w[0].isdigit() for w in name.split()
                    if w.lower() not in {"store", "branch", "shop", "outlet", "showroom"}):
            unknown.append(name)
    # A signed-in user who is not an administrator sees the names of active stores (donors, decision A) and of
    # stores they can access; any other store (inactive and not theirs) is shown only as the question wrote it.
    uid = db.info.get("ai_user_id")
    user = db.get(User, uid) if uid is not None else None
    allowed = lambda st: user is None or can_access(db, user, st.id)  # noqa: E731
    written = {}
    for st, _, a, b in hits:
        written.setdefault(st.id, q[a:b])
    name = lambda st: st.name if st.is_active or allowed(st) else written.get(st.id, st.code)  # noqa: E731
    ref = lambda st: {"id": st.id, "code": st.code, "name": name(st), "is_active": st.is_active}  # noqa: E731
    roles = [(st, _role(q, a, b)) for st, _, a, b in hits]
    distinct = lambda xs: list({st.id: st for st in xs}.values())  # noqa: E731
    receivers = distinct(st for st, r in roles if r == "receiving")
    donors = distinct(st for st, r in roles if r == "donor")
    unclear = distinct(st for st, r in roles if r is None)
    if _US_RECEIVES.search(q) and all(st.id != sel.id for st in receivers):
        receivers.append(sel)
    if _US_GIVES.search(q) and all(st.id != sel.id for st in donors):
        donors.append(sel)
    if donors and not receivers and len(unclear) == 1:  # "from X" and one other store: that one receives
        receivers, unclear = unclear, []
    out = {"selected": ref(sel), "named": None, "donor": None, "status": "selected",
           "matches": [name(st) for st in distinct(st for st, *_ in hits)], "unknown": unknown, "transfer": is_transfer_question(q),
           "receiving_basis": "selected"}
    if unknown:
        return out | {"status": "unknown"}
    if len(receivers) > 1 or (unclear and (receivers or len(unclear) > 1)) or \
            ({st.id for st in receivers} & {st.id for st in donors}) or len(donors) > 1:
        return out | {"status": "ambiguous"}
    receiving = receivers[0] if receivers else (unclear[0] if unclear else None)
    if donors:
        out["donor"] = ref(donors[0])
        if receiving is None:  # only the source is named: the receiving store must be stated, not assumed
            return out | {"status": "no_destination"}
    if receiving is None or receiving.id == sel.id:
        if receiving is not None:
            out["receiving_basis"] = "named"
        return out
    if not receiving.is_active and allowed(receiving):  # otherwise the evaluation is refused for lack of access
        return out | {"status": "inactive", "named": ref(receiving)}
    return out | {"status": "named", "named": ref(receiving), "receiving_basis": "named"}


def normalise_route(agents: list[str]) -> list[str]:
    """Replenishment always works with both specialists (it needs their demand and stock inputs)."""
    agents = list(dict.fromkeys(agents))
    if "replenishment" in agents:
        return ["inventory", "sales", "replenishment"]
    return agents


def keyword_route(q: str) -> Route:
    text = q.lower()
    if repl := [w for w in REPL_WORDS if _has(text, (w,))]:
        return Route(agents=["inventory", "sales", "replenishment"],
                     reason=f"Replenishment question (mentions {', '.join(repl[:3])}): Sales and Inventory "
                            "Intelligence report demand and stock, then the Stock Replenishment Agent explains the plan")
    if _has(text, GENERAL_WORDS):
        return Route(agents=["inventory", "sales"], reason="Overview question: both specialists report")
    inv = [w for w in INV_WORDS if _has(text, (w,))]
    sales = [w for w in SALES_WORDS if _has(text, (w,))]
    if inv and not sales:
        return Route(agents=["inventory"], reason=f"Stock question (mentions {', '.join(inv[:3])})")
    if sales and not inv:
        return Route(agents=["sales"], reason=f"Sales question (mentions {', '.join(sales[:3])})")
    if inv and sales:
        return Route(agents=["inventory", "sales"], reason="Question covers both stock and sales")
    return Route(agents=["inventory", "sales"], reason="General question: both specialists give an overview")


def period_days(q: str, default: int = 30) -> int:
    text = q.lower()
    if m := re.search(r"(\d{1,3})\s*days?", text):
        return max(1, min(365, int(m.group(1))))
    if m := re.search(r"(\d{1,2})\s*weeks?", text):
        return max(1, min(365, int(m.group(1)) * 7))
    if m := re.search(r"(\d{1,2})\s*months?", text):
        return max(1, min(365, int(m.group(1)) * 30))
    for word, days in (("today", 1), ("yesterday", 2), ("fortnight", 14), ("week", 7), ("quarter", 90),
                       ("month", 30), ("year", 365)):
        if word in text:
            return days
    return default


def _has(text: str, words) -> bool:
    return any(re.search(rf"\b{re.escape(w)}", text) for w in words)




# "14-day", "7-days", "2-week", "3-month", "1-year": durations, never SKUs (generated SKUs are STYLE-COLOUR-SIZE).
DURATION_RE = re.compile(r"^\d+-(?:days?|weeks?|months?|years?|hours?|minutes?)$", re.I)
_UNSET = object()


def sku_candidates(q: str) -> list[str]:
    """SKU-shaped words in a question (upper-cased), durations excluded. Not yet known to exist."""
    return list(dict.fromkeys(c for c in SKU_RE.findall(q.upper()) if not DURATION_RE.match(c)))


def resolve_sku(db, q: str) -> str | None:
    """The first SKU-shaped word in the question that is an active variant's SKU (read-only lookup); words such as
    LOW-STOCK or PRE-ORDER that are not real SKUs are ignored, so the plan stays an all-variant one."""
    if not (cands := sku_candidates(q)):
        return None
    found = {s.upper(): s for s in db.scalars(select(ProductVariant.sku).where(
        func.upper(ProductVariant.sku).in_(cands), ProductVariant.is_active.is_(True)))}
    return next((found[c] for c in cands if c in found), None)


def deterministic_plan(agent: str, q: str, route: list[str] | None = None, sku: Any = _UNSET,
                       scope: dict | None = None) -> list[dict]:
    """Fixed tool plan. `sku` is the SKU confirmed in the database (None = none); when not given, the first
    SKU-shaped word (durations excluded) is used. `scope` (store_scope) makes a transfer or named-store question
    evaluate the receiving store (within the tool-call limit: no festival outlook or saved plan)."""
    text, days = q.lower(), period_days(q)
    if sku is _UNSET:
        sku = (sku_candidates(q) or [None])[0]
    pick = {"limit": 8} | ({"query": sku} if sku else {})
    if agent == "replenishment" and scope and (scope["transfer"] or scope["status"] != "selected"):
        plan = [{"name": "replenishment_recommendations", "args": pick}]
        if sku and scope["status"] in ("selected", "named"):  # a SKU is required to evaluate a store (D2)
            plan.append({"name": "transfer_evaluation", "args": {"sku": sku} | (
                {"store": scope["named"]["code"]} if scope["status"] == "named" else {})})
        if sku and scope["status"] == "selected":  # supplier dates are the selected store's
            plan.append({"name": "supplier_options", "args": {"sku": sku}})
        return plan
    if agent == "replenishment":
        plan = [{"name": "replenishment_recommendations", "args": pick}]
        if sku:
            plan.append({"name": "supplier_options", "args": {"sku": sku}})
        if _has(text, ("accura", "reliab", "backtest", "error", "trust")):
            plan.append({"name": "forecast_accuracy", "args": {}})
        return plan + [{"name": "festival_outlook", "args": {}}, {"name": "latest_saved_plan", "args": {}}]
    if route and "replenishment" in route:
        return ([{"name": "stock_summary", "args": {}}, {"name": "low_stock_items", "args": {"limit": 10}},
                 {"name": "inventory_position", "args": pick}]
                if agent == "inventory" else [{"name": "demand_signals", "args": pick}])
    if agent == "inventory":
        plan = [{"name": "stock_summary", "args": {}}]
        if sku or _has(text, ("variant", "sku", "every item", "each item", "all item", "all product",
                              "every product", "each product", "list all", "list every", "list each")):
            plan.append({"name": "variant_stock", "args": {"query": sku or "*", "limit": 50}})
        if _has(text, ("low", "reorder", "restock", "replenish", "out of", "shortage")):
            plan.append({"name": "low_stock_items", "args": {"limit": 10}})
        if any(w in text for w in ("dead", "slow", "ageing", "aging", "not sell", "unsold")):
            plan.append({"name": "dead_stock", "args": {"days": period_days(q, 60), "limit": 10}})
        if "categor" in text:
            plan.append({"name": "stock_by_category", "args": {}})
        if "movement" in text:
            plan.append({"name": "recent_movements", "args": {"days": days}})
        if len(plan) == 1:
            plan.append({"name": "low_stock_items", "args": {"limit": 10}})
        return plan
    plan = [{"name": "sales_summary", "args": {"days": days}}]
    if any(w in text for w in ("categor",)):
        plan.append({"name": "sales_by_category", "args": {"days": days}})
    if any(w in text for w in ("size", "colour", "color")):
        plan.append({"name": "sales_by_size_color", "args": {"days": days}})
    if any(w in text for w in ("payment", "upi", "cash", "card")):
        plan.append({"name": "payment_mix", "args": {"days": days}})
    if any(w in text for w in ("trend", "daily", "growth", "day by day")):
        plan.append({"name": "daily_trend", "args": {"days": days}})
    if any(w in text for w in ("top", "best", "popular", "selling", "seller")) or len(plan) == 1:
        plan.append({"name": "top_products", "args": {"days": days, "limit": 5}
                     | ({"by": basis} if (basis := ranking_basis(q)) else {})})
    return plan


def ensure_ranking_call(plan: list[dict], basis: str, days: int) -> list[dict]:
    """A product-ranking question is answered from the top_products records, ranked on the basis the question asks
    for; the call is added (first, so a tool-call limit cannot drop it) when a plan left it out."""
    calls = [c for c in plan if c["name"] == "top_products"]
    rest = [c for c in plan if c["name"] != "top_products"]
    call = calls[0] if calls else {"name": "top_products", "args": {"days": days, "limit": 5}}
    return [{"name": "top_products", "args": dict(call.get("args") or {}) | {"by": basis}}] + rest


def product_ranking_statement(data: dict | None, basis: str) -> str:
    """The calculated answer to a product-ranking question (or why it cannot be given)."""
    tp = (data or {}).get("top_products")
    if tp is None:
        return "Product-level sales data is not available, so the requested product ranking cannot be verified."
    rows, days = tp.get("products", []), tp.get("days")
    if not rows:
        return f"No product sales were recorded in the last {days} day(s), so there is no product ranking."
    key = "revenue" if tp.get("ranked_by") == "revenue" else "quantity"
    best = Decimal(str(rows[0][key]))
    top = [r for r in rows if Decimal(str(r[key])) == best]
    tie = len(top) > 1
    if key == "revenue":
        items = "; ".join(f"{r['name']} ({_inr(r['revenue'])} revenue from {r['quantity']} unit(s) sold)" for r in top)
        return (f"{'Tied for highest' if tie else 'Highest'} revenue from a single product in the last {days} "
                f"day(s): {items}. Product revenue is net revenue: the value of its bill lines after discounts, minus "
                "refunds processed in the period; store-wide totals are reported separately.")
    items = "; ".join(f"{r['name']} ({r['quantity']} unit(s) sold, {_inr(r['revenue'])} revenue)" for r in top)
    return f"{'Tied best-selling products' if tie else 'Best-selling product'} by units in the last {days} day(s): {items}."


def inventory_summary(data: dict) -> AgentSummary:
    st = data.get("stock_summary", {})
    findings, recs = [], []
    summary = (f"Stock is worth {_inr(st.get('stock_value', 0))} at cost across {Decimal(st.get('units', '0')):.0f} "
               f"units in {st.get('active_variants', 0)} active variants. {st.get('low_stock_variants', 0)} variants "
               f"are below their reorder level ({st.get('out_of_stock_variants', 0)} out of stock).") if st else ""
    if low := data.get("low_stock_items", {}).get("items"):
        findings += [f"{i['product']} {i['size']}/{i['color']} ({i['sku']}): {i['stock']} left, reorder at "
                     f"{i['reorder_level']}" for i in low[:5]]
    recs += low_stock_recommendations(data)
    if dead := data.get("dead_stock", {}):
        if dead["items"]:
            findings.append(f"{len(dead['items'])} in-stock variants had no sales in {dead['days']} days "
                            f"(worth {_inr(dead['listed_value'])} at cost), e.g. {dead['items'][0]['sku']}.")
            recs.append("Advice: consider a markdown, bundle or better display for slow-moving variants.")
        else:
            findings.append(f"Every in-stock variant sold at least once in the last {dead['days']} days.")
    if cats := data.get("stock_by_category", {}).get("categories"):
        top = max(cats, key=lambda c: Decimal(c["value"]))
        findings.append(f"Largest stock value is in {top['category']} ({_inr(top['value'])}).")
    if mv := data.get("recent_movements", {}).get("by_type"):
        findings.append("Movements: " + ", ".join(f"{k} {v['count']}" for k, v in sorted(mv.items())) + ".")
    if pos := data.get("inventory_position", {}):
        findings.append(f"Confirmed incoming stock (approved purchase orders only): {pos['incoming_units_total']} units; "
                        f"{pos['excess_stock_total']} variants hold excess stock, {pos['dead_stock_total']} are dead stock.")
        for v in pos["variants"][:5]:
            out = f"stock-out projected {v['stock_out_date']}" if v["stock_out_date"] else "no stock-out in the look-ahead"
            findings.append(f"{v['sku']}: position {v['stock_position']} = {v['on_hand']} on hand + {v['incoming']} "
                            f"incoming; {out}.")
    if (vs := data.get("variant_stock")) is not None:
        rows = [f"{v['sku']} ({v['product']}, {v['color']}, {v['size']}): {v['stock']} in stock, "
                f"reorder level {v['reorder_level']}." for v in vs["variants"]]
        findings = [*rows, *findings]
        summary = f"{variant_stock_statement(vs)} {summary}".strip()
    if not summary:
        summary = ("Inventory results from read-only queries are listed below." if any(data.values())
                   else "No inventory data found.")
    return AgentSummary(summary=summary, findings=findings[:10], recommendations=recs[:6])


NO_LOW_STOCK = "No product variants are strictly below their reorder level."


def low_stock_statement(data: dict) -> list[str]:
    """The threshold result, stated from the same filtered records as the findings (stock < reorder level)."""
    if (ls := data.get("low_stock_items")) is None:
        return []
    if not ls["total_low"]:
        return [NO_LOW_STOCK]
    shown = ", ".join(f"{i['sku']} (stock {i['stock']}, reorder level {i['reorder_level']})" for i in ls["items"][:5])
    more = f" and {ls['total_low'] - len(ls['items'][:5])} more" if ls["total_low"] > len(ls["items"][:5]) else ""
    return [f"{ls['total_low']} product variant(s) are strictly below their reorder level: {shown}{more}."]


def low_stock_recommendations(data: dict) -> list[str]:
    """Advice only for variants in the filtered low-stock records; none when no variant qualifies."""
    ls = data.get("low_stock_items") or {}
    if not ls.get("items"):
        return []
    skus = ", ".join(i["sku"] for i in ls["items"][:5])
    more = f" and {ls['total_low'] - len(ls['items'][:5])} more" if ls["total_low"] > len(ls["items"][:5]) else ""
    return [f"Advice: review restocking the {ls['total_low']} variant(s) strictly below their reorder level "
            f"(a configured threshold, not an order quantity): {skus}{more}."]


def variant_stock_statement(vs: dict) -> str:
    """What `variant_stock` returned, stated from its own counts (found / none found / truncated)."""
    which = "active variants" if vs["query"] == "*" else f"active variants matching '{vs['query']}'"
    if not vs["total"]:
        return f"No {which} were found in the database."
    if vs["truncated"]:
        return (f"Retrieved {vs['total']} {which} (exact database values); only the first {vs['listed']} are "
                "listed, so the list is incomplete.")
    return f"Retrieved {vs['total']} {which} (exact database values); all {vs['listed']} are listed."


def sales_summary_text(data: dict) -> AgentSummary:
    ss = data.get("sales_summary", {})
    findings, recs = [], []
    summary = ""
    if ss:
        summary = (f"Store-wide over the last {ss['days']} day(s): gross sales {_inr(ss['gross_sales'])}, refunds "
                   f"{_inr(ss['refunds'])}, net sales (gross minus refunds) {_inr(ss['net_sales'])}, from "
                   f"{ss['bills']} bills and {ss['items_sold']} items sold before returns (average bill "
                   f"{_inr(ss['avg_bill_value'])}).")
        first, second = Decimal(ss["first_half_net"]), Decimal(ss["second_half_net"])
        if ss["days"] >= 7 and first > 0:
            change = (second - first) * 100 / first
            findings.append(f"Second half of the period is {abs(change):.0f}% {'up' if change >= 0 else 'down'} on "
                            "the first half.")
            if change < -10:
                recs.append("Advice: sales are slowing; review window displays and consider a short promotion.")
    if (top := data.get("top_products", {}).get("products")) and data["top_products"].get("ranked_by") == "revenue":
        findings.append("Top products by revenue: " + "; ".join(f"{p['name']} ({_inr(p['revenue'])}, {p['quantity']} "
                                                                 "sold)" for p in top[:5]) + ".")
        recs.append(f"Advice: keep {top[0]['name']} well stocked in its popular sizes.")
    elif top:
        findings.append("Best sellers: " + "; ".join(f"{p['name']} ({p['quantity']} sold)" for p in top[:5]) + ".")
        recs.append(f"Advice: keep {top[0]['name']} well stocked in its popular sizes.")
    if cats := data.get("sales_by_category", {}).get("categories"):
        findings.append(f"Top category: {cats[0]['category']} ({_inr(cats[0]['revenue'])}).")
    if sz := data.get("sales_by_size_color", {}):
        if sz.get("sizes"):
            findings.append("Leading sizes: " + ", ".join(f"{x['size']} ({x['quantity']})" for x in sz["sizes"][:3]) + ".")
        if sz.get("colors"):
            findings.append("Leading colours: " + ", ".join(f"{x['color']} ({x['quantity']})" for x in sz["colors"][:3]) + ".")
    if pm := data.get("payment_mix", {}).get("methods"):
        findings.append("Payments: " + ", ".join(f"{m['method'].upper()} {_inr(m['amount'])}" for m in pm) + ".")
    if trend := data.get("daily_trend", {}).get("days"):
        best = max(trend, key=lambda d: Decimal(d["net_sales"]))
        findings.append(f"Best day: {best['date']} ({_inr(best['net_sales'])}).")
    if ds := data.get("demand_signals", {}):
        if not summary:
            summary = (f"Demand signals from the replenishment calculation for {len(ds['variants'])} variant(s); "
                       f"{ds['falling_demand_total']} variant(s) show falling demand.")
        for v in ds["variants"][:6]:
            if v["units_per_day"] is None:
                findings.append(f"{v['sku']}: not enough sales history for a rate.")
                continue
            trend_txt = f"trend ×{v['trend']}" + (" (falling)" if v["falling_demand"] else "")
            findings.append(f"{v['sku']}: about {v['units_per_day']} a day, {trend_txt}, {v['support']} support"
                            + (f", {v['spike_days']} unusual day(s) handled" if v["spike_days"] else "") + ".")
    return AgentSummary(summary=summary or "No sales data found.", findings=findings, recommendations=recs)


def explain_recommendation(r: dict) -> str:
    """One recommendation, explained only with the calculated figures."""
    sup = r["supplier"]
    out = (f"stock-out projected {r['stock_out_date']}" if r["stock_out_date"]
           else "no stock-out within the look-ahead")
    text = (f"{r['sku']} ({r['priority']}): sells about {r['units_per_day']} a day (trend ×{r['trend']}); "
            f"position {r['stock_position']} ({r['on_hand']} on hand + {r['incoming']} incoming), {out}. "
            f"Need {r['window_demand']} over {r['window_days']} days + {r['safety_stock']} safety stock − "
            f"{r['stock_position']} = {r['required_qty']} → order {r['recommended_qty']}")
    if sup:
        text += (f" from {sup['name']} at ₹{sup['unit_price']} ({sup['price_source'].replace('_', ' ')}, "
                 f"{sup['price_date']}), lead time {sup['lead_time_days']} days ({sup['lead_time_source']})")
        if r["order_by"]:
            text += f", order by {r['order_by']}" + (" (date passed: order now)" if r["overdue"] else "")
    else:
        if r.get("price_confirmation_required"):
            text += ("; no supplier assigned: price confirmation required (no current quotation; historical prices "
                     "are reference only), so the configured default lead time is used")
        text += f"; {r['no_supplier_reason']}"
        if r["order_by"]:
            text += f"; order by {r['order_by']}" + (" (date passed: order now)" if r["overdue"] else "")
    return text + "."


def replenishment_summary(data: dict) -> AgentSummary:
    rr = data.get("replenishment_recommendations")
    if not rr:
        return AgentSummary(summary="Replenishment figures are unavailable, so no quantities are given.")
    bp = rr["by_priority"]
    summary = (f"{rr['total_recommendations']} of {rr['variants_analysed']} variants need ordering (critical "
               f"{bp['critical']}, high {bp['high']}, medium {bp['medium']}, low {bp['low']}): {rr['total_units']} "
               f"units, about {_inr(rr['estimated_value'])} at current quotations"
               + (f" ({rr['unpriced_recommendations']} item(s) need price confirmation and are not valued)"
                  if rr.get("unpriced_recommendations") else "") + ". Quantities cover lead time + "
               f"{rr['settings']['review_days']} review days + {rr['settings']['safety_days']} days of safety stock, "
               f"from the deterministic calculation on {rr['as_of_date']} ({rr['data']} data).")
    findings = [explain_recommendation(r) for r in rr["recommendations"][:5]]
    if not rr["total_recommendations"]:
        summary = calculation_statement(rr) + f" Quantities would cover lead time + {rr['settings']['review_days']} " \
            f"review days + {rr['settings']['safety_days']} days of safety stock ({rr['data']} data)."
    recs = [f"Calculated: order {r['recommended_qty']} × {r['sku']} from {r['supplier']['name']} "
            + ("now (order-by date passed)." if r["overdue"] else f"by {r['order_by']}.")
            for r in rr["recommendations"][:4] if r["supplier"] and r["order_by"]]
    recs += [f"Price confirmation required: choose a supplier and confirm the unit price for {r['recommended_qty']} "
             f"× {r['sku']} on the Replenishment page (no current quotation)."
             for r in rr["recommendations"][:4] if not r["supplier"] and r.get("price_confirmation_required")]
    for r in rr["recommendations"][:5]:
        sup = r["supplier"] or {}
        if sup.get("moq"):
            findings.append(f"{r['sku']}: the minimum order is {sup['moq']['min_order_qty']}; ordering "
                            f"{sup['moq']['adjusted_qty']} adds {sup['moq']['extra_units']} units "
                            f"(₹{sup['moq']['extra_cost']}) — a manager decides.")
        if sup.get("cheaper_but_late"):
            findings.append(f"{r['sku']}: a cheaper supplier cannot deliver before the stock-out date.")
        if sup.get("arrives_late"):
            findings.append(f"{r['sku']}: no supplier can deliver before the projected stock-out.")
    if fo := data.get("festival_outlook", {}).get("festivals"):
        findings.append("Ahead: " + "; ".join(
            f"{f['name']} {f['start']} (factor {f['factor'] or 'none'}, {f['source']})" for f in fo[:3]) + ".")
    if acc := data.get("forecast_accuracy"):
        findings.append(f"Forecast check: {acc['status']}" + (f" — {acc['data_note']}" if acc.get("data_note") else "")
                        + ".")
    plan = data.get("latest_saved_plan", {}).get("plan")
    recs.append(f"Review and approve on the Replenishment page (latest saved plan #{plan['id']}, {plan['as_of_date']})."
                if plan else "Generate and review a plan on the Replenishment page; the assistant cannot place or "
                             "approve orders.")
    return AgentSummary(summary=summary, findings=findings, recommendations=recs)


def _price(v: Any) -> str:
    d = Decimal(str(v))
    return _inr(d) if d == d.to_integral_value() else f"₹{d:.2f}"


def _price_text(row: dict) -> str:
    def one(ref: dict) -> str:
        if ref["source"] == "purchase_history":
            return f"{_price(ref['unit_price'])} historical purchase price from {ref['date']} (not a current quotation)"
        level = "variant" if ref["source"].endswith("variant") else "product"
        return f"{_price(ref['unit_price'])} current price list ({level}, valid from {ref['date']})"
    used = row["price_list_price"] if row["price_source"].startswith("price_list") else row["purchase_history_price"]
    other = row["purchase_history_price"] if used is row["price_list_price"] else row["price_list_price"]
    return one(used) + (f"; also {one(other)}, not used" if other else "")


def supplier_comparison_statement(so: dict | None) -> list[str]:
    """The supplier comparison for one SKU exactly as calculated: price type, lead time (recorded or assumed),
    arrival vs required date, feasibility, MOQ, on-time record, exclusions and the recommendation."""
    if not so:
        return []
    sku, req, rows = so["sku"], so.get("required_date"), so.get("suppliers", [])
    if not rows:
        return [f"Supplier comparison for {sku}: {so.get('no_supplier_reason') or 'no supplier has a price for it'}."]
    if req is None:
        when = "no required arrival date (no stock-out or festival preparation date in the look-ahead period)"
    elif req == so.get("stock_out_date"):
        when = f"required arrival by {req}, the projected stock-out date"
    else:
        when = f"required arrival by {req}, a festival preparation date"
    need = ("no order is currently needed (calculated quantity 0)" if not so.get("order_needed")
            else f"calculated quantity {so.get('recommended_qty')}")
    out = [f"Supplier comparison for {sku}: {when}; {need}."]
    for r in rows:
        if not r["eligible"]:
            out.append(f"{r['supplier']}: excluded ({'; '.join(r['exclusion_reasons'])}).")
            continue
        lead = (f"lead time {r['lead_time_days']} days (assumed: configured default, not a supplier figure)"
                if r["lead_time_source"] == "default" else f"lead time {r['lead_time_days']} days (recorded)")
        if req is None:
            feas = f"arrives {r['arrival_date']}; no required date to meet"
        elif r["feasibility"] == "can meet date":
            feas = f"arrives {r['arrival_date']}, can meet the required date {req}"
        else:
            feas = f"arrives {r['arrival_date']}, cannot meet the required date {req}"
        if r["moq"]:
            moq = (f"minimum order {r['moq']['min_order_qty']}: ordering {r['moq']['adjusted_qty']} adds "
                   f"{r['moq']['extra_units']} units ({_price(r['moq']['extra_cost'])}), a manager decides")
        elif r["min_order_qty"] is not None and Decimal(r["min_order_qty"]) > 1:
            moq = f"minimum order {r['min_order_qty']} (price list)"
        elif r["min_order_qty"] is not None:
            moq = "no minimum order (price list minimum 1)"
        else:
            moq = "minimum order none recorded (purchase history)"
        if r.get("order_charge") is None:
            charge = "order charge not recorded"
        else:
            charge = f"order charge {_price(r['order_charge'])}" + (
                f" (total {_price(r['total_cost'])} for {r['quantity']} units)" if r.get("total_cost") else "")
        out.append(f"{r['supplier']}: {_price_text(r)}; {lead}; {feas}; {moq}; {charge}; "
                   f"on-time record {r['on_time']}.")
    eligible = [r for r in rows if r["eligible"]]
    listed = [r["supplier"] for r in eligible if r.get("price_list_price")]
    history_only = [r["supplier"] for r in eligible if not r.get("price_list_price")]
    if eligible and not listed:
        out.append("Historical supplier information is available, but current quotation data is missing: no "
                   "supplier has a current quotation (price list), so every price shown is a historical purchase "
                   "price, for reference only, not an available offer.")
    elif listed and history_only:
        out.append(f"Prices are not like-for-like: {', '.join(listed)} have current price lists; "
                   f"{', '.join(history_only)} only historical purchase prices.")
    if assumed := [r for r in eligible if r["lead_time_source"] == "default"]:
        out.append(f"No lead time is recorded for {', '.join(r['supplier'] for r in assumed)}; the configured "
                   f"default of {assumed[0]['lead_time_days']} days is assumed.")
    if no_moq := [r["supplier"] for r in eligible if r.get("min_order_qty") is None]:
        out.append(f"No minimum order quantity is recorded for {', '.join(no_moq)}.")
    by_name = {r["supplier"]: r for r in eligible}

    def hist(name, label=" (historical purchase price, reference only)"):
        r = by_name.get(name)
        return label if r and not r["price_source"].startswith("price_list") else ""

    if eligible:
        line = (f"Lowest price{hist(so.get('lowest_price'))}: {so['lowest_price']}; lowest current quotation: "
                f"{so.get('lowest_current_quotation') or 'none'}; lowest that can meet the date: "
                f"{so.get('lowest_feasible') or 'none'}{hist(so.get('lowest_feasible'), ' (historical price)')}")
        if so.get("recommended"):
            line += (f"; lowest current quotation that can meet the date: "
                     f"{so.get('lowest_feasible_quotation') or 'none'}; recommended: {so['recommended']} "
                     f"({so.get('recommendation_basis')})")
            if so.get("arrives_late"):
                line += "; no current quotation can meet the required date"
        else:
            line += "; recommended: none (price confirmation required)"
        out.append(line + ".")
    if not so.get("recommended"):
        out.append(f"{so.get('no_supplier_reason')}.")
        if so.get("price_confirmation_required"):
            out.append("Price confirmation required: no supplier is assigned; a manager chooses a supplier and "
                       "confirms the unit price before a draft purchase order is created.")
    out += [f"{n}." for n in so.get("tie_notes", [])]
    if so.get("total_cost_note"):
        out.append(f"Total cost is not compared: {so['total_cost_note']}.")
    return out


def supplier_request_statement(q: str, so: dict | None, trace: list[dict]) -> str | None:
    """Why a supplier-comparison question got no comparison: no SKU named, SKU not found, or the lookup failed."""
    if so is not None or not is_supplier_question(q):
        return None
    failed = [t for t in trace if t.get("tool") == "supplier_options" and t.get("status") != "ok"]
    if failed:
        return (f"The supplier comparison for {failed[0]['args'].get('sku')} could not be retrieved "
                f"({failed[0].get('status')}), so no supplier prices, MOQ or lead times are given.")
    if cands := sku_candidates(q):
        return (f"SKU {', '.join(cands)} was not found among active variants, so no supplier comparison was made; "
                "check the SKU on the Stock page.")
    return ("No SKU was named, so no supplier comparison was made; name one SKU, for example \"Compare suppliers "
            "for SKU STYLE-COLOUR-SIZE\".")


def low_stock_without_order(data: dict) -> list[str]:
    """Low stock (a configured threshold) vs no order (the calculation), explained from the calculation itself."""
    rr = data.get("replenishment_recommendations") or {}
    if not (lsn := rr.get("low_stock_not_recommended")):
        return []
    return [f"{rr['low_stock_not_recommended_total']} variant(s) are below their reorder level but the "
            "calculation recommends no order: " + "; ".join(
                f"{x['sku']} ({x['on_hand']} on hand, reorder level {x['reorder_level']}: {x['reason']})"
                for x in lsn[:4]) + "."]


def uncertainty_notes(data: dict) -> list[str]:
    """Data label, weak support, assumed lead times and simulated festivals in the explained recommendations."""
    rr = data.get("replenishment_recommendations") or {}
    notes = [rr["data_note"]] if rr.get("data_note") else []
    recs = rr.get("recommendations", [])
    if weak := [r["sku"] for r in recs if r["support"] in ("weak", "none")]:
        notes.append(f"Weak forecast support (little history) for: {', '.join(weak[:5])}.")
    # No supplier assigned (price confirmation required) → the configured default lead time is assumed too.
    if assumed := [r["sku"] for r in recs if not r["supplier"] or r["supplier"]["lead_time_source"] == "default"]:
        notes.append(f"Lead time assumed (configured default) for: {', '.join(assumed[:5])}.")
    if (so := data.get("supplier_options")) and (assumed := [r["supplier"] for r in so.get("suppliers", [])
                                                              if r.get("lead_time_source") == "default"]):
        notes.append(f"Lead time assumed (configured default) for {', '.join(assumed[:5])} on {so['sku']}; no "
                     "supplier lead time is recorded.")
    if any(f["simulated"] for r in recs for f in r["festivals"]):
        notes.append("Some festival factors come from simulated demo entries, not real events.")
    return notes


def _timing(o: dict) -> str:
    if not o["can_meet_date"]:
        return f"after the required date {o['required_arrival']} (late)"
    return (f"on time for the required date {o['required_arrival']}" if o.get("required_arrival")
            else "no required date in the look-ahead period")


def _option_text(o: dict) -> str:
    rest = o["purchase_remaining_qty"]
    return (f"{o['store']} can transfer {o['transferable_qty']} (suggested {o['suggested_qty']}; "
            + (f"buy the remaining {rest}" if rest not in (None, "0") else "covers the full quantity")
            + f"), arriving {o['arrival_date']}, {_timing(o)}")


def transfer_option_lines(data: dict, transfer_question: bool = False) -> list[str]:
    """Stage 1: the transfer options already calculated for each purchase line, or why there are none (and, for a
    transfer question about a SKU without a purchase line, that no transfer is suggested)."""
    rr, te = data.get("replenishment_recommendations") or {}, data.get("transfer_evaluation")
    out = []
    for r in rr.get("recommendations", [])[:5]:
        if te and r["sku"] == te.get("sku"):
            continue  # stated by the transfer evaluation
        if opts := r.get("transfer_options"):
            out.append(f"{r['sku']} transfer option (recommendation only): "
                       + "; ".join(_option_text(o) for o in opts) + f" ({opts[0]['arrival_basis']}).")
        elif r.get("transfer_status") == "no_eligible_donor":
            out.append(f"{r['sku']}: no other store can spare stock (too little history for a forecast, or nothing "
                       f"spare), so no transfer is suggested; the calculated {r['recommended_qty']} is to be bought.")
    if transfer_question and rr.get("query") and not rr.get("recommendations") and rr.get("store") and not te:
        out.append(f"No transfer is suggested for {rr['query']} at {rr['store']['name']}: the calculation gives no "
                   "purchase quantity for it there.")
    return out


def transfer_admin_details(data: dict) -> list[str]:
    """Administrators only (the tool returns `details` to them alone): how each donor's spare was calculated."""
    out = []
    for o in (data.get("transfer_evaluation") or {}).get("options", []):
        if d := o.get("details"):
            out.append(f"Admin detail, {o['store']}: on hand {d['on_hand']}, reserved for approved transfers "
                       f"{d['reserved_out']}, available {d['available']}, incoming {d['incoming']}, look-ahead demand "
                       f"{d['lookahead_demand']} over {d['lookahead_days']} days, safety stock {d['safety_stock']}: "
                       f"spare {o['transferable_qty']}.")
    return out


def transfer_request_statement(scope: dict | None, data: dict, trace: list, evaluated: bool = True) -> str | None:
    """What was evaluated for a transfer or named-store question, from the tool result only; never the selected
    store in place of a store the question names. `evaluated`: the Stock Replenishment Agent ran."""
    if not scope or not (scope["transfer"] or scope["status"] != "selected"):
        return None
    sel, named = scope["selected"]["name"], (scope.get("named") or {}).get("name")
    status = scope["status"]
    others = f" The other figures in this answer are for the selected store, {sel}." if status != "selected" else ""
    unknown = ", ".join(f'"{n}"' for n in scope.get("unknown", []))
    if status == "unknown":
        return (f"The question names a store that could not be identified ({unknown}: no store has that exact code or "
                "name), so no store was evaluated in its place and no transfer is suggested." + others)
    if status == "inactive":
        return f"{named} is not active, so it was not evaluated and no transfer is suggested." + others
    if status == "no_destination":
        donor = scope["donor"]["name"]
        return (f"The question names {donor} as the source but not the store that should receive the stock: say which "
                f"store receives it (for example \"from {donor} to us\" or \"to <store>\"). No store was evaluated and "
                "no transfer is suggested." + others)
    if not evaluated:
        if status == "selected":
            return None
        return (f"This answer covers the selected store, {sel}, only: "
                + (f"{named} is named in the question but was not analysed; switch to {named} to see its figures."
                   if named else f"the question names more than one store ({', '.join(scope['matches'])})."))
    if status == "ambiguous":
        return (f"The question names {', '.join(scope['matches'])}, but which store gives and which receives is not "
                "clear: say which store should receive the stock (for example \"from <store> to us\"). No store "
                "was evaluated." + others)
    call = next((t for t in reversed(trace) if t.get("tool") == "transfer_evaluation"), None)
    te = data.get("transfer_evaluation")
    if call is None:
        return (f"Name the SKU to evaluate for {named}: a SKU is required, so {named} was not evaluated." + others
                if named else None)
    if call.get("status") == "denied":
        return f"You don't have access to {named}, so it was not evaluated and no transfer is suggested." + others
    if call.get("status") != "ok" or te is None:
        return f"{named or sel} could not be evaluated (not found, not active or the calculation failed), so no " \
               "transfer is suggested." + others
    rs, sku = te["receiving_store"]["name"], te["sku"]
    donor = (scope.get("donor") or {}).get("name")
    if te["status"] == "unknown_sku":
        return f"{sku} is not an active variant at {rs}, so nothing was evaluated." + others
    head = f"Transfer evaluation for {sku} at {rs} (receiving store, {te['data']} data):"
    rc = te["receiving"]
    if te["status"] == "no_forecast":
        text = f"{head} too little sales history for a forecast, so a shortage cannot be calculated and no transfer " \
               "is suggested."
    elif te["status"] == "no_shortage":
        text = (f"{head} no transfer is suggested: the calculation shows no purchase requirement (stock position "
                f"{rc['stock_position']}, forecast {rc['units_per_day']} a day).")
    else:
        text = (f"{head} calculated shortage {rc['recommended_qty']} (on hand {rc['on_hand']}, incoming "
                f"{rc['incoming']}" + (f", stock-out {rc['stock_out_date']}" if rc.get("stock_out_date") else "")
                + ").")
        if te["options"]:
            text += (" " + "; ".join(_option_text(o) for o in te["options"]) + f" ({te['arrival_basis']}). "
                     "Recommendation only: no transfer was created.")
        if donor and te["no_option_reason"] != "single_store":
            asked = next((o for o in te["options"] if o["store"] == donor), None)
            text += (f" The source named in the question, {donor}, is one of these options." if asked else
                     f" The source named in the question, {donor}, is not a calculated donor for {sku}: it cannot "
                     "spare stock (too little history for a forecast, nothing spare, or not active).")
        elif te["no_option_reason"] == "single_store":
            text += " There is no other active store to transfer from, so no transfer is suggested."
        else:
            text += (" No other store can spare it (too little history for a forecast, or nothing spare), so no "
                     "transfer is suggested.")
    return text + others


TEMPLATES = {"inventory": inventory_summary, "sales": sales_summary_text, "replenishment": replenishment_summary}


def key_figures(agent: str, data: dict) -> dict[str, str]:
    if agent == "inventory" and (st := data.get("stock_summary")):
        return {"Stock value (cost)": _inr(st["stock_value"]), "Units in stock": f"{Decimal(st['units']):.0f}",
                "Low-stock variants": str(st["low_stock_variants"]), "Out of stock": str(st["out_of_stock_variants"])}
    if agent == "sales" and (ss := data.get("sales_summary")):
        return {f"Net sales ({ss['days']}d)": _inr(ss["net_sales"]), "Bills": str(ss["bills"]),
                "Average bill": _inr(ss["avg_bill_value"]), "Refunds": _inr(ss["refunds"])}
    if agent == "replenishment" and (rr := data.get("replenishment_recommendations")):
        return {"Items to order": str(rr["total_recommendations"]),
                "Critical / high": f"{rr['by_priority']['critical']} / {rr['by_priority']['high']}",
                "Units to order": rr["total_units"], "Est. order value": _inr(rr["estimated_value"])}
    return {}


def _model_text(s: AgentSummary) -> str:
    """The model's own text, kept in the trace when it is rejected (for diagnosis; never shown as an answer)."""
    return " | ".join(x for x in [s.summary, *s.findings, *s.recommendations] if x)


def unsupported_figures(summary: AgentSummary, *sources: Any) -> list[str]:
    """Figures (numbers, dates) in an LLM explanation that appear in none of the evidence (or the question)."""
    return unsupported([summary.summary, *summary.findings, *summary.recommendations], *sources)


# ---------------------------------------------------------------- nodes


def _scope(ctx: dict, q: str) -> dict | None:
    lookup = ctx["make_db"]()
    try:
        return store_scope(lookup, q, T.store_id(lookup))
    except Exception:  # noqa: BLE001 - no scope means the selected store, as before
        return None
    finally:
        lookup.rollback()
        lookup.close()


def supervisor(state: State, config: RunnableConfig) -> dict:
    ctx, q = _ctx(config), state["question"]
    t0 = time.monotonic()
    scope = _scope(ctx, q) if "make_db" in ctx else None
    store_q = bool(scope and scope["transfer"])
    if ctx["llm"] is not None:
        try:
            r = structured(ctx["llm"], ctx["budget"], SUPERVISOR_PROMPT, q, Route)
            agents = normalise_route(r.agents + (["sales"] if ranking_basis(q) else [])
                                     + (["replenishment"] if is_supplier_question(q) or store_q else []))
            return {"route": agents, "route_reason": r.reason, "scope": scope,
                    "trace": [{"step": "supervisor", "mode": "llm", "agents": agents, "ms": _ms(t0)}]}
        except LLMError as e:
            fb = {"fallbacks": [f"supervisor: {e}"]}
    else:
        fb = {}
    r = keyword_route(q)
    if store_q and "replenishment" not in r.agents:
        r = Route(agents=["inventory", "sales", "replenishment"],
                  reason="Store transfer question: the Stock Replenishment Agent evaluates the receiving store")
    return {"route": normalise_route(r.agents), "route_reason": r.reason, "scope": scope, **fb,
            "trace": [{"step": "supervisor", "mode": "deterministic", "agents": r.agents, "ms": _ms(t0)}]}


def _ms(t0: float) -> int:
    return int((time.monotonic() - t0) * 1000)


def _run_plan(db, agent: str, plan: list[dict], trace: list, limitations: list) -> dict:
    """Run the planned read-only tool calls; denied/invalid/blocked calls are traced, not fatal."""
    data = {}
    for call in plan:
        t0 = time.monotonic()
        entry = {"step": f"{agent}_agent", "tool": call["name"], "args": call.get("args", {})}
        try:
            data[call["name"]] = T.run_tool(db, agent, call["name"], call.get("args", {}))
            entry["status"] = "ok"
        except T.ToolDenied as e:
            entry["status"] = "denied"
            limitations.append(str(e))
        except T.ReadOnlyViolation as e:
            entry["status"] = "blocked"
            limitations.append(str(e))
            db.rollback()
        except ValueError as e:
            entry["status"] = "invalid"
            limitations.append(str(e))
        except Exception as e:  # a failing tool must not sink the agent: report it, use no figures from it
            entry["status"] = "error"
            limitations.append(f"{agent} agent: {call['name']} failed ({type(e).__name__}); its figures are omitted")
            db.rollback()
        entry["ms"] = _ms(t0)
        trace.append(entry)
    return data


def finish_result(agent: str, summary: AgentSummary | None, data: dict, q: str, scope: dict | None, trace: list,
                  results: list[dict], basis: str | None, limitations: list) -> AgentResult:
    """One capability's result from its tool data: the explanation (the model's, or the built-in template when
    `summary` is None) with the calculated facts that always lead it. Shared by the four-agent graph and the unified
    assistant, so both state the same calculated facts. `results`: the inventory and sales results already made
    (the replenishment result cross-checks them); `limitations` is extended in place."""
    if summary is None:
        summary = TEMPLATES[agent](data)
    if basis:  # the calculated ranking (or why there is none) always leads the sales findings
        summary.findings = [product_ranking_statement(data, basis)] + summary.findings
    if agent == "inventory":
        # Threshold facts and advice always come from the filtered records, never from the model.
        summary.findings = low_stock_statement(data) + summary.findings
        summary.recommendations = TEMPLATES["inventory"](data).recommendations
    if agent == "replenishment":
        # Calculated facts are added whether the explanation came from the model or the built-in text.
        request = supplier_request_statement(q, data.get("supplier_options"), trace)
        lead = transfer_request_statement(scope, data, trace)
        transfer_q = bool((scope or {}).get("transfer"))
        summary.findings = ([lead] if lead else []) + ([request] if request else []) + (
            supplier_comparison_statement(data.get("supplier_options")) + transfer_admin_details(data)
            + transfer_option_lines(data, transfer_q) + _cross_check(data, results) + low_stock_without_order(data)
            + summary.findings)
        limitations += uncertainty_notes(data)
    if scope and scope["status"] != "selected":
        # Another store is named: these figures are the selected store's, and are labelled so (D5).
        summary.summary = f"Selected store ({scope['selected']['name']}): {summary.summary}"
    return AgentResult(agent=agent, key_figures=key_figures(agent, data), data=data,
                       summary=summary.summary, findings=dedupe(summary.findings)[:10],
                       recommendations=dedupe(summary.recommendations)[:6])


def make_agent(agent: str):
    def node(state: State, config: RunnableConfig) -> dict:
        ctx, q = _ctx(config), state["question"]
        trace, fallbacks, limitations = [], [], []
        max_calls = ctx["settings"].ai_max_tool_calls
        plan, mode = None, "deterministic"
        # Replenishment questions use fixed tool plans (the calculation is the source of truth); the LLM, if any,
        # only explains. This also keeps the four-agent run within the per-question LLM call limit.
        planning_route = "replenishment" in state.get("route", [])
        if ctx["llm"] is not None and not planning_route:
            try:
                tp = structured(ctx["llm"], ctx["budget"],
                                f"{AGENT_PROMPTS[agent]} Available tools:\n{T.describe_tools(agent)}\n"
                                f"Choose at most {max_calls} tool calls that answer the question.", q, ToolPlan)
                plan, mode = [c.model_dump() for c in tp.calls], "llm"
            except LLMError as e:
                fallbacks.append(f"{agent} agent planning: {e}")
        if plan is None:
            sku = None
            if sku_candidates(q):  # only a SKU that exists is used as a filter or for supplier_options
                lookup = ctx["make_db"]()
                try:
                    sku = resolve_sku(lookup, q)
                finally:
                    lookup.rollback()
                    lookup.close()
            plan = deterministic_plan(agent, q, state.get("route"), sku=sku, scope=state.get("scope"))
        basis = ranking_basis(q) if agent == "sales" else None
        if basis:  # product rankings come from the product records, whatever the model planned
            plan = ensure_ranking_call(plan, basis, period_days(q))
        if agent == "replenishment" and not any(c["name"] == "replenishment_recommendations" for c in plan):
            plan.insert(0, {"name": "replenishment_recommendations", "args": {"limit": 8}})  # source of truth
        if len(plan) > max_calls:
            limitations.append(f"{agent} agent: only the first {max_calls} tool calls were run")
            plan = plan[:max_calls]

        db = ctx["make_db"]()  # each agent runs in its own read-only session (agents may run in parallel)
        try:
            data = _run_plan(db, agent, plan, trace, limitations)
        finally:
            db.rollback()
            db.close()

        peers = {}
        if agent == "replenishment":  # collaboration through the shared state (results of the two specialists)
            got = {r["agent"]: r for r in state.get("results", [])}
            peers = {a: {k: got[a][k] for k in ("summary", "findings")} for a in SPECIALISTS if a in got}
            if missing := [a for a in SPECIALISTS if a not in got]:
                limitations.append(f"replenishment agent: no input from {', '.join(missing)} agent")
        summary, summary_mode, rejected = None, "deterministic", ""
        if mode == "llm" or (planning_route and ctx["llm"] is not None):
            try:
                summary = structured(
                    ctx["llm"], ctx["budget"],
                    f"{AGENT_PROMPTS[agent]} Write a short summary, findings and text-only recommendations from the "
                    "tool data." + (INVENTORY_RECS_NOTE if agent == "inventory" else "") + EVIDENCE_RULES,
                    f"Question: {q}\nTool data: {_compact(public(data))}"
                    + (f"\nSpecialist results: {_compact(peers)}" if peers else ""), AgentSummary)
                summary_mode = "llm"
                if agent == "inventory":
                    # Inventory advice always comes from the filtered records, so the model's recommendations are
                    # discarded before validation (text that is never shown cannot cause a fallback).
                    summary.recommendations = []
                peer_data = [r["data"] for r in state.get("results", [])] if agent == "replenishment" else []
                rejected = _model_text(summary)
                if bad := unsupported_figures(summary, data, peers, q, today_local().isoformat()):
                    summary, summary_mode = None, "deterministic"
                    fallbacks.append(f"{agent} agent summary: the explanation used figures that are not in the "
                                     f"calculation ({', '.join(bad[:5])}), so the built-in explanation is shown")
                elif wrong := Evidence.from_data(data, *peer_data).check(
                        summary.summary, *summary.findings, *summary.recommendations) + Evidence.from_data(
                        data).check_ranking(basis, summary.summary, *summary.findings):
                    summary, summary_mode = None, "deterministic"
                    fallbacks.append(f"{agent} agent summary contradicted the calculated evidence ({wrong[0]}), "
                                     "so the built-in explanation is shown")
                if summary is not None:
                    rejected = ""
            except LLMError as e:
                fallbacks.append(f"{agent} agent summary: {e}")
        result = finish_result(agent, summary, data, q, state.get("scope"), trace, state.get("results", []), basis,
                               limitations)
        trace.append({"step": f"{agent}_agent", "plan": mode, "summary": summary_mode}
                     | ({"rejected": rejected[:400]} if rejected else {}))
        return {"results": [result.model_dump()], "trace": trace, "fallbacks": fallbacks, "limitations": limitations}

    node.__name__ = NODE[agent]
    return node


def _cross_check(data: dict, results: list[dict]) -> list[str]:
    """What the specialists reported about the items being recommended (same calculation, same instant)."""
    recs = {r["sku"]: r for r in (data.get("replenishment_recommendations") or {}).get("recommendations", [])}
    got = {r["agent"]: r["data"] for r in results}
    out = []
    falling = [v["sku"] for v in got.get("sales", {}).get("demand_signals", {}).get("variants", [])
               if v["falling_demand"] and v["sku"] in recs]
    if falling:
        out.append(f"Sales Intelligence: demand is falling for {', '.join(falling[:4])}; the trend factor already "
                   "lowers those quantities.")
    incoming = [v for v in got.get("inventory", {}).get("inventory_position", {}).get("variants", [])
                if v["sku"] in recs and v["incoming_orders"]]
    if incoming:
        out.append("Inventory Intelligence: approved orders already counted for "
                   + ", ".join(f"{v['sku']} ({v['incoming']})" for v in incoming[:4]) + ".")
    return out


def _compact(data: Any, limit: int = 6000) -> str:
    import json
    text = json.dumps(data, separators=(",", ":"), default=str)
    return text if len(text) <= limit else text[:limit] + "…(truncated)"


def _recheck_specialists(results: list[dict]) -> tuple[list[dict], list[str]]:
    """The inventory and sales agents run before the supplier comparison exists, so their model text is checked
    again against every agent's data (e.g. "no supplier data available" while suppliers are listed)."""
    ev = Evidence.from_data(*(r["data"] for r in results))
    if ev.suppliers is None:
        return results, []
    out, notes = [], []
    for r in results:
        if r["agent"] != "replenishment" and (wrong := ev.check(r["summary"])):
            r = {**r, "summary": TEMPLATES[r["agent"]](r["data"]).summary}
            notes.append(f"{r['agent']} agent summary contradicted the supplier comparison ({wrong[0]}), so the "
                         "built-in explanation is shown")
        if r["agent"] != "replenishment" and (bad := [f for f in r["findings"] if ev.check(f)]):
            r = {**r, "findings": [f for f in r["findings"] if f not in bad]}
            notes.append(f"{r['agent']} agent: removed a finding that contradicted the supplier comparison "
                         f"({ev.check(bad[0])[0]})")
        out.append(r)
    return out, notes


def compose(results: list[dict], question: str, route: list[str], scope: dict | None, trace: list) -> dict:
    """The built-in answer from the capability results (deterministic): calculated statements first, the
    replenishment explanation leading, ordering advice dropped when the replenishment calculation ran, and every
    recommendation checked against the calculated evidence. Shared by the four-agent graph and the unified
    assistant."""
    results, recheck_notes = _recheck_specialists(sorted(results, key=lambda r: r["agent"]))
    figures, findings, recs = {}, [], []
    # The replenishment agent's explanation leads (it is what a replenishment question asks for).
    ordered = sorted(results, key=lambda r: r["agent"] != "replenishment")
    by_agent = {r["agent"]: r["data"] for r in results}
    # The replenishment calculation is the only source of order quantities; when it ran, other agents' general
    # ordering advice is dropped so the answer cannot suggest orders the calculation does not make.
    rr = by_agent.get("replenishment", {}).get("replenishment_recommendations")
    for r in ordered:
        figures |= r["key_figures"]
        findings += r["findings"]
        recs += [x for x in r["recommendations"] if rr is None or r["agent"] == "replenishment"
                 or not (x.startswith("Advice:") and ORDER_RE.search(NOT_ORDER_RE.sub(" ", x)))]
    # Supervisor-mediated collaboration: best sellers that are below their reorder level.
    top = {p["name"] for p in by_agent.get("sales", {}).get("top_products", {}).get("products", [])}
    low = by_agent.get("inventory", {}).get("low_stock_items", {}).get("items", [])
    clash = sorted({i["product"] for i in low if i["product"] in top})
    if clash:
        findings.insert(0, f"Best sellers below their reorder level: {', '.join(clash)}.")
        if rr is None:
            recs.insert(0, f"Advice: review restocking {', '.join(clash)} first — they sell fast and stock is at or "
                           "below the reorder level.")
    findings, recs = dedupe(findings), dedupe(recs)
    # Supervisor check: no recommendation may contradict the deterministic results of any agent.
    evidence = Evidence.from_data(*by_agent.values())
    if dropped := [x for x in recs if evidence.check(x)]:
        recs = [x for x in recs if x not in dropped]
        dropped_notes = [f"supervisor: removed a recommendation that contradicted the calculated evidence "
                         f"({evidence.check(x)[0]})" for x in dropped]
    else:
        dropped_notes = []
    statement = calculation_statement(rr)
    if statement and scope and scope["status"] != "selected":
        statement = f"Selected store ({scope['selected']['name']}): {statement}"
    if lead := transfer_request_statement(scope, by_agent.get("replenishment", {}), trace,
                                          "replenishment" in route):
        statement = f"{lead} {statement}" if statement else lead
    so_data = by_agent.get("replenishment", {}).get("supplier_options")
    if so_lines := supplier_comparison_statement(so_data):
        statement = " ".join(([statement] if statement else []) + so_lines)
    if request := supplier_request_statement(question, so_data, trace):
        statement = " ".join(([request] if request else []) + ([statement] if statement else []))
    basis = ranking_basis(question)
    if basis:  # product-ranking question: the calculated ranking leads
        rank = product_ranking_statement(by_agent.get("sales"), basis)
        statement = f"{statement} {rank}" if statement else rank
    tools_used = sorted({t["tool"] for t in trace if t.get("status") == "ok"})
    answer = " ".join(dedupe(([statement] if statement else []) + [r["summary"] for r in ordered]))
    return {"results": results, "recheck_notes": recheck_notes, "figures": figures, "findings": findings,
            "recs": recs, "dropped_notes": dropped_notes, "statement": statement, "by_agent": by_agent,
            "tools_used": tools_used, "answer": answer, "basis": basis}


def model_answer(ctx: dict, system: str, question: str, c: dict, n_route: int, trace: list, *,
                 rules: str = EVIDENCE_RULES, results_text: str | None = None) -> tuple[FinalAnswer, str]:
    """The model's answer, validated against the calculated evidence (raises LLMError with the rejected text kept
    on the exception as `rejected`). `c` is compose()'s result; `n_route` the number of capabilities used (a fact
    about the run the answer may state). Shared by the four-agent graph and the unified assistant: the unified
    assistant passes its own `rules` and `results_text` (how the results are shown to the model); the evidence the
    answer is checked against is the same either way."""
    statement, results, by_agent, tools_used = c["statement"], c["results"], c["by_agent"], c["tools_used"]
    if results_text is None:
        results_text = "Results: " + _compact([{k: r[k] for k in ('agent', 'summary', 'key_figures', 'findings')}
                                               for r in results])
    fa = structured(ctx["llm"], ctx["budget"], system + rules,
                    f"Question: {question}\n"
                    + (f"Calculated results (authoritative): {statement}\n" if statement else "")
                    + results_text,
                    FinalAnswer)
    as_summary = AgentSummary(summary=fa.answer, findings=[fa.reasoning_summary])
    # Counts of the run itself ("used 2 queries", "3 agents") are facts too, not invented figures.
    run_facts = f"{len(tools_used)} {n_route} {sum(1 for t in trace if t.get('tool'))}"
    # Evidence: the tool data, the calculation statement, the question, facts about this run, and the
    # specialists' results the model was shown (built-in text or model text that already passed these checks).
    verified = [{k: r[k] for k in ("summary", "key_figures", "findings", "recommendations")} for r in results]
    if bad := unsupported_figures(as_summary, public(by_agent), statement or "", question, run_facts,
                                  verified, today_local().isoformat()):
        e = LLMError(f"the final answer used figures that are not in the results ({', '.join(bad[:5])})")
        e.rejected = _model_text(as_summary)
        raise e
    ev = Evidence.from_data(*by_agent.values())
    if wrong := (ev.check(fa.answer, fa.reasoning_summary) + ev.check_ranking(c["basis"], fa.answer)
                 + ev.check_supplier_request(question, fa.answer)):
        e = LLMError(f"the final answer contradicted the calculated evidence ({wrong[0]})")
        e.rejected = _model_text(as_summary)
        raise e
    return fa, " ".join(dedupe(([statement] if statement else []) + [fa.answer]))


FINAL_PROMPT = ("You are the Retail Supervisor. Combine the specialists' results into one clear answer for "
                "the store manager. Recommendations are advice only; you cannot change any data. Use only "
                "figures shown in the Results or the replenishment calculation; do not count items "
                "yourself. State transfer options only as calculated; a transfer is a recommendation "
                "only.")


def finalize(state: State, config: RunnableConfig) -> dict:
    ctx = _ctx(config)
    c = compose(state.get("results", []), state["question"], state["route"], state.get("scope"),
                state.get("trace", []))
    results, recheck_notes, dropped_notes = c["results"], c["recheck_notes"], c["dropped_notes"]
    figures, findings, recs, answer = c["figures"], c["findings"], c["recs"], c["answer"]
    reasoning = (f"The supervisor sent this to the {' and '.join(state['route'])} agent(s): {state['route_reason']}. "
                 f"Figures come from read-only queries: {', '.join(c['tools_used']) or 'none'}.")
    if "replenishment" in state["route"]:
        reasoning += (" The Stock Replenishment Agent used the Sales and Inventory results and the deterministic "
                      "replenishment calculation; quantities are calculated, not generated, and nothing was ordered.")
    mode = "deterministic"
    if ctx["llm"] is not None:
        try:
            fa, answer = model_answer(ctx, FINAL_PROMPT, state["question"], c, len(state["route"]),
                                      state.get("trace", []))
            reasoning, mode = fa.reasoning_summary, "llm"
        except LLMError as e:
            final_rejected = getattr(e, "rejected", "")
            return {"answer": _answer(answer, reasoning, figures, findings, recs, results, state),
                    "fallbacks": recheck_notes + [f"supervisor summary: {e}"], "limitations": dropped_notes,
                    "trace": [{"step": "finalize", "mode": "deterministic"}
                              | ({"rejected": final_rejected[:400]} if final_rejected else {})]}
    return {"answer": _answer(answer, reasoning, figures, findings, recs, results, state),
            "limitations": dropped_notes, "trace": [{"step": "finalize", "mode": mode}]} | (
        {"fallbacks": recheck_notes} if recheck_notes else {})


def _answer(answer, reasoning, figures, findings, recs, results, state) -> dict:
    return {"answer": answer, "reasoning_summary": reasoning, "key_figures": figures,
            "findings": findings[:12], "recommendations": list(dict.fromkeys(recs))[:8],
            "agents_used": state["route"], "route_reason": state["route_reason"], "agent_results": results}


def _after_specialist(state: State) -> str:
    return NODE["replenishment"] if "replenishment" in state["route"] else "finalize"


def build_graph():
    g = StateGraph(State)
    g.add_node("supervisor", supervisor)
    for agent, node in NODE.items():
        g.add_node(node, make_agent(agent))
    for agent in SPECIALISTS:  # both specialists join at the replenishment agent (once) or at finalize
        g.add_conditional_edges(NODE[agent], _after_specialist, [NODE["replenishment"], "finalize"])
    g.add_edge(NODE["replenishment"], "finalize")
    g.add_node("finalize", finalize)
    g.add_edge(START, "supervisor")
    g.add_conditional_edges("supervisor", lambda s: [NODE[a] for a in s["route"] if a in SPECIALISTS],
                            [NODE[a] for a in SPECIALISTS])
    g.add_edge("finalize", END)
    return g.compile()


GRAPH = build_graph()
