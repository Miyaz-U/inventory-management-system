"""The unified Trendz AI Assistant graph: plan → run the permitted read-only tools → collect the capability
results → one model explanation (validated against the calculated evidence) → final answer, with the built-in
answer whenever the model is absent, fails or contradicts the calculations.

It reuses the four-agent graph's functions (store scope, SKU lookup, fixed plans, templates, calculated
statements, evidence checks), so the figures are the same; it never invokes the four-agent graph."""

import re
import time
from decimal import Decimal

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph

from app.ai import tools as T
from app.ai.evidence import Evidence, ranking_basis
from app.ai.graph import (
    NO_LOW_STOCK,
    _compact,
    _inr,
    compose,
    finish_result,
    model_answer,
    product_ranking_statement,
    store_scope,
    variant_stock_statement,
)
from app.ai.llm import LLMError
from app.ai.unified import planner, registry
from app.ai.unified.intent import requested_count
from app.ai.unified.prompts import COMPLETE_RULES, FINAL_PROMPT, NUMBER_RULES, RANKING_RULES, SALES_RULES
from app.ai.unified.state import ASSISTANT, UnifiedState
from app.models import Store, User
from app.services.stores import store_ids_for

LABEL = {"inventory": "inventory", "sales": "sales", "replenishment": "stock replenishment"}


def _ms(t0: float) -> int:
    return int((time.monotonic() - t0) * 1000)


def store_context(db) -> dict:
    """The selected store's name, and whether the signed-in user can access another active store (so suggesting a
    switch makes sense). Only a count of the user's own stores is used: no other store is named or read."""
    sel = db.get(Store, T.store_id(db))
    uid = db.info.get("ai_user_id")
    user = db.get(User, uid) if uid is not None else None
    ids = store_ids_for(db, user) if user is not None else []
    others = [i for i in ids if i != sel.id and (st := db.get(Store, i)) is not None and st.is_active]
    return {"store_name": sel.name, "can_switch": bool(others)}


def plan(state: UnifiedState, config: RunnableConfig) -> dict:
    ctx, q = config["configurable"], state["question"]
    t0 = time.monotonic()
    lookup = ctx["make_db"]()  # read-only; the store and user come from the server-side session, never the model
    try:
        try:
            scope = store_scope(lookup, q, T.store_id(lookup))
        except Exception:  # noqa: BLE001 - no scope means the selected store, as in the four-agent graph
            lookup.rollback()
            scope = None
        p = planner.make_plan(ctx, q, scope, lookup)
        stores = store_context(lookup) if p["intent"].all_stores else {}
    finally:
        lookup.rollback()
        lookup.close()
    trace = [{"step": "assistant_plan", "mode": p["mode"], "agents": p["capabilities"], "ms": _ms(t0)}]
    for call in p["denied"]:  # traced, never run
        trace.append({"step": "assistant", "tool": call["name"], "args": call.get("args", {}), "status": "denied",
                      "ms": 0})
    limitations = p["limitations"] + [
        f"Tool '{c['name']}' is not part of this answer's plan, so it was not run" for c in p["denied"]]
    it = p["intent"]
    return {"capabilities": p["capabilities"], "reason": p["reason"], "scope": scope, "plans": p["plans"],
            "intent": {"exclude_sales": it.exclude_sales, "exclude_recommendations": it.exclude_recommendations,
                       "focused": it.focused, "all_stores": it.all_stores, **stores},
            "trace": trace, "fallbacks": p["fallbacks"], "limitations": limitations}


def execute(state: UnifiedState, config: RunnableConfig) -> dict:
    """Each capability's calls, in order (replenishment last: it cross-checks the other two), in one read-only
    session; then each capability's result with its calculated facts (built-in text)."""
    ctx, q, scope = config["configurable"], state["question"], state.get("scope")
    trace, limitations, results = [], [], []
    db = ctx["make_db"]()
    try:
        data = {cap: registry.run_calls(db, cap, state["plans"][cap], trace, limitations)
                for cap in state["capabilities"]}
    finally:
        db.rollback()
        db.close()
    seen = list(state.get("trace", [])) + trace
    for cap in state["capabilities"]:
        basis = ranking_basis(q) if cap == "sales" else None
        r = finish_result(cap, None, data[cap], q, scope, seen, results, basis, limitations)
        results.append(r.model_dump())
    return {"results": results, "trace": trace, "limitations": limitations}


def low_stock_list(ls: dict) -> str:
    """Every low-stock record the tool returned (stock < reorder level), and whether the list is complete."""
    if not ls["total_low"]:
        return NO_LOW_STOCK
    rows = "\n".join(f"- {i['sku']} ({i['product']}, {i['size']}/{i['color']}): stock {i['stock']}, reorder level "
                     f"{i['reorder_level']}" for i in ls["items"])
    more = (f"\nOnly the first {len(ls['items'])} of {ls['total_low']} are listed, so the list is incomplete."
            if ls["total_low"] > len(ls["items"]) else "")
    return (f"{ls['total_low']} product variant(s) are strictly below their reorder level (stock below the reorder "
            f"level; equal is not low):\n{rows}{more}")


# Advice, including stock advice ("keep X well stocked", "restock", "reorder", "stock up"); "reorder level" is a
# figure's name, not advice.
ADVICE_RE = re.compile(r"\b(?:recommend\w*|advi[cs]e\w*|suggest\w*|should|consider\w*|we urge)\b"
                       r"|\bkeep\b[^.]{0,60}?\b(?:well[- ])?stocked\b|\brestock\w*|\bre-?order(?!\s+levels?\b)\w*"
                       r"|\bstock\s+up\b|\breplenish\w*|\btop\s+up\b", re.I)
# "All 57 variants are listed", "the complete list": a complete-list claim (checked when a list is partial)
COMPLETE_RE = re.compile(r"\b(?:all|every)\s+(?:the\s+)?(?:\d+\s+)?(?:active\s+)?(?:variants?|products?|items?|skus?)"
                         r"\s+(?:are|were|is|have\s+been)\s+(?:listed|shown|included)\b"
                         r"|\b(?:complete|full)\s+list\b", re.I)
SALES_RE = re.compile(r"\b(?:sales?|sold|revenue|best[- ]sell\w*|top[- ]sell\w*|bills?|payments?)\b", re.I)


SENTENCE_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9₹])")


def _sentences(*texts: str) -> list[str]:
    """Sentences of the texts in order, each once."""
    seen, out = set(), []
    for t in texts:
        for x in SENTENCE_RE.split(t or ""):
            if (x := x.strip()) and x not in seen:
                seen.add(x)
                out.append(x)
    return out


def _lead(c: dict, parts: list[str]) -> None:
    """Put calculated sentences first in the statement (what a model answer follows) and in the built-in answer,
    without repeating a sentence either already has."""
    c["statement"] = " ".join(_sentences(*parts, c["statement"]))
    c["answer"] = " ".join(_sentences(c["statement"], c["answer"]))


def ranking_list(tp: dict, requested: int | None) -> str:
    """Every ranked product with its own figure, in the calculated order (the answer to "top N" questions)."""
    rows, days = tp.get("products", []), tp.get("days")
    if tp.get("ranked_by") == "revenue":
        items = "; ".join(f"{r['name']} ({_inr(r['revenue'])} net revenue from {r['quantity']} unit(s) sold)"
                          for r in rows)
        text = f"Top {len(rows)} products by net revenue in the last {days} day(s), highest first: {items}."
    else:
        items = "; ".join(f"{r['name']} ({r['quantity']} unit(s) sold)" for r in rows)
        text = f"Top {len(rows)} products by units sold in the last {days} day(s), highest first: {items}."
    if requested and requested > len(rows):
        text += f" Only {len(rows)} products are in the ranking, not {requested}."
    return text


def focus(c: dict, state: UnifiedState) -> list[str]:
    """Shape the answer to the question (unified only): a list asked for "only" is the answer, recommendations and
    sales left out when asked, truncated lists said to be partial. Returns notes to disclose."""
    it, by_cap = state.get("intent") or {}, {r["agent"]: r["data"] for r in c["results"]}
    inv, lead, notes = by_cap.get("inventory", {}), [], []
    q = state["question"]
    if (basis := ranking_basis(q)) and (tp := by_cap.get("sales", {}).get("top_products")) and tp.get("products"):
        # every requested product, not only the top one: replaces the one-product ranking statement
        top_only = product_ranking_statement(by_cap["sales"], basis)
        c["statement"] = " ".join(x for x in _sentences(c["statement"]) if x not in _sentences(top_only))
        c["answer"] = " ".join(x for x in _sentences(c["answer"]) if x not in _sentences(top_only))
        c["findings"] = [f for f in c["findings"] if f != top_only and not f.startswith("Best sellers: ")]
        lead.append(ranking_list(tp, requested_count(q)))
    if (ls := inv.get("low_stock_items")) is not None and (it.get("focused") or "stock_summary" not in inv):
        lead.append(low_stock_list(ls))
        c["figures"] = {"Below reorder level": str(ls["total_low"])} | c["figures"]
        if it.get("focused"):  # "list only": the list is the answer
            c["findings"] = []
            c["answer"] = ""
    if (vs := inv.get("variant_stock")) is not None and vs["truncated"]:
        lead.append(variant_stock_statement(vs))  # a partial list is never presented as complete
    c["complete"] = bool(lead) and bool(it.get("focused"))  # the calculated list is the whole answer
    if lead:
        _lead(c, lead)
    if it.get("exclude_recommendations"):
        c["recs"] = []
    if it.get("all_stores"):  # cross-store aggregation is not supported: said first, figures labelled
        name = it.get("store_name") or "the selected store"
        notice = (f"The AI Assistant cannot combine figures across stores (cross-store totals are not supported). "
                  f"The figures below are for the selected store, {name}, only; they are not all-store totals.")
        # first in both the built-in answer and the calculated statement a model answer follows
        _lead(c, [notice])
        c["figures"] = {"Figures for": f"{name} (selected store only)"} | c["figures"]
        notes.append(f"Figures are for the selected store ({name}) only; the AI Assistant does not combine stores."
                     + (" To see another store you can access, select it at the top of the page."
                        if it.get("can_switch") else ""))
    return notes


# "Across all stores…", "combined stock", "company-wide total": the AI reads one store, so such a claim is false.
COMBINED_RE = re.compile(r"\b(?:across|for|in|at)\s+(?:all|every|each|both)\s+(?:of\s+)?(?:the\s+|our\s+|your\s+)?"
                         r"(?:stores|branches|shops|outlets)\b|\b(?:across|for)\s+(?:the\s+|our\s+|your\s+)?"
                         r"(?:stores|branches|shops|outlets)\b|\b(?:combined|company[- ]wide|business[- ]wide|"
                         r"chain[- ]wide|all[- ]stores?)\s+(?:stock|inventory|totals?|figures?|value|units)\b", re.I)
NEGATED_RE = re.compile(r"\b(?:not|cannot|can't|unable|only)\b", re.I)


def claims_combined(text: str) -> bool:
    """A sentence presenting figures as covering several stores; a sentence saying they do not is fine."""
    return any(COMBINED_RE.search(x) and not NEGATED_RE.search(x) for x in re.split(r"(?<=[.!?])\s+|\n", text))


def _plain(v) -> str:
    return format(Decimal(str(v)).normalize(), "f")


# Inventory tools whose records are shown to the model as labelled facts (the others keep their result text).
FACT_TOOLS = {"stock_summary", "low_stock_items", "variant_stock"}


def inventory_facts(data: dict) -> list[str]:
    """The inventory records as short labelled lines with exact values, so a small model can copy each figure with
    its meaning (stock value vs units vs variant counts) instead of reading it out of a sentence."""
    lines = []
    if st := data.get("stock_summary"):
        lines += [f"Stock value at cost: {_inr(st['stock_value'])} (exactly {_plain(st['stock_value'])} rupees)",
                  f"Units in stock: {_plain(st['units'])}", f"Active variants: {st['active_variants']}",
                  f"Low-stock variants (stock below the reorder level): {st['low_stock_variants']}",
                  f"Out-of-stock variants (no stock): {st['out_of_stock_variants']}"]
        if "in_transit_units" in st:
            lines.append(f"Units in transit to this store: {_plain(st['in_transit_units'])}")
    if (ls := data.get("low_stock_items")) is not None:
        lines.append(f"Variants below their reorder level: {ls['total_low']}" + (" (none)" if not ls["total_low"]
                                                                                 else ""))
        lines += [f"- {i['sku']} ({i['product']}, {i['size']}/{i['color']}): stock {i['stock']}, reorder level "
                  f"{i['reorder_level']}" for i in ls["items"]]
        if ls["total_low"] > len(ls["items"]):
            lines.append(f"Only the first {len(ls['items'])} are listed; the list is incomplete.")
    if (vs := data.get("variant_stock")) is not None:
        lines.append(f"Active variants matching the search: {vs['total']}; rows retrieved: {vs['listed']}"
                     + ("; the list is incomplete" if vs["truncated"] else "")
                     + " (the rows are shown to the manager in a table: do not list them)")
    return lines


RANKING_LINES = ("Best sellers: ", "Best-selling product", "Tied best-selling", "Highest revenue from a single",
                 "Tied for highest revenue")


def ranking_facts(tp: dict) -> list[str]:
    """The product ranking, in order, each product with its own figures."""
    by = "net revenue" if tp.get("ranked_by") == "revenue" else "units sold"
    return [f"Product ranking by {by}, last {tp.get('days')} days, highest first ({len(tp['products'])} products):"
            ] + [f"- {r['name']}: {r['quantity']} units sold, {_inr(r['revenue'])} net revenue"
                 for r in tp["products"]]


def results_for_model(c: dict) -> str:
    """Inventory results as labelled facts when every inventory tool used has them; the product ranking as
    labelled facts; other results as before."""
    facts, rest = [], []
    for r in c["results"]:
        if r["agent"] == "inventory" and r["data"] and set(r["data"]) <= FACT_TOOLS:
            facts += inventory_facts(r["data"])
        else:
            shown = {k: r[k] for k in ("agent", "summary", "key_figures", "findings")}
            if r["agent"] == "sales" and (tp := r["data"].get("top_products")) and tp.get("products"):
                facts += ranking_facts(tp)  # the whole ranking replaces the one-product and summary lines
                shown["findings"] = [f for f in r["findings"] if not f.startswith(RANKING_LINES)]
            rest.append(shown)
    return ("Facts:\n" + "\n".join(facts) + "\n" if facts else "") + (
        "Results: " + _compact(rest) if rest else "")


def answer(state: UnifiedState, config: RunnableConfig) -> dict:
    ctx, q, caps = config["configurable"], state["question"], state["capabilities"]
    trace = state.get("trace", [])
    c = compose(state.get("results", []), q, caps, state.get("scope"), trace)
    notes = focus(c, state)
    inv = next((r["data"] for r in c["results"] if r["agent"] == "inventory"), {})
    partial = any((inv.get(t) or {}).get("truncated") for t in ("variant_stock",)) or (
        (ls := inv.get("low_stock_items")) is not None and ls["total_low"] > len(ls["items"]))
    it = state.get("intent") or {}
    reasoning = (f"The Trendz AI Assistant used its {' and '.join(LABEL[x] for x in caps)} capabilities: "
                 f"{state['reason']}. Figures come from read-only queries: {', '.join(c['tools_used']) or 'none'}.")
    if "replenishment" in caps:
        reasoning += (" Quantities come from the deterministic replenishment calculation, using the sales and "
                      "inventory results; they are calculated, not generated, and nothing was ordered.")
    text, mode, fallbacks, extra = c["answer"], "deterministic", list(c["recheck_notes"]), {}
    if ctx["llm"] is not None:
        try:
            if "replenishment" in caps:  # the four-agent rules and result text (replenishment and supplier rules)
                fa, model_text = model_answer(ctx, FINAL_PROMPT, q, c, len(caps), trace)
            else:
                rules = NUMBER_RULES + (SALES_RULES if "sales" in caps else "") + (
                    RANKING_RULES if c["basis"] else "") + (COMPLETE_RULES if c.get("complete") else "")
                fa, model_text = model_answer(ctx, FINAL_PROMPT, q, c, len(caps), trace, rules=rules,
                                              results_text=results_for_model(c))
            if it.get("exclude_recommendations") and ADVICE_RE.search(fa.answer):
                raise LLMError("the answer gave recommendations the question asked to leave out")
            if c["basis"] and (wrong := Evidence.from_data(*c["by_agent"].values()).check_ranking_list(
                    fa.answer, requested_count(q))):
                raise LLMError(f"the product ranking in the answer does not match the calculation ({wrong[0]})")
            if (it.get("all_stores") or "replenishment" not in caps) and claims_combined(fa.answer):
                raise LLMError("the answer presented the selected store's figures as combined across stores")
            if partial and COMPLETE_RE.search(fa.answer):
                raise LLMError("the answer called a partial list complete")
            if it.get("exclude_sales") and SALES_RE.search(fa.answer):
                raise LLMError("the answer included sales the question asked to leave out")
            text, reasoning, mode = model_text, fa.reasoning_summary, "llm"  # used only once every check passed
        except LLMError as e:
            fallbacks.append(f"assistant answer: {e}")
            if rejected := getattr(e, "rejected", ""):
                extra = {"rejected": rejected[:400]}
    out = {"answer": text, "reasoning_summary": reasoning, "key_figures": c["figures"],
           "findings": c["findings"][:12], "recommendations": list(dict.fromkeys(c["recs"]))[:8],
           "agents_used": [ASSISTANT], "route_reason": state["reason"], "agent_results": c["results"]}
    return {"answer": out, "limitations": c["dropped_notes"] + notes, "fallbacks": fallbacks,
            "trace": [{"step": "assistant_answer", "mode": mode} | extra]}


def build_graph():
    g = StateGraph(UnifiedState)
    g.add_node("plan", plan)
    g.add_node("execute", execute)
    g.add_node("answer", answer)
    g.add_edge(START, "plan")
    g.add_edge("plan", "execute")
    g.add_edge("execute", "answer")
    g.add_edge("answer", END)
    return g.compile()


UNIFIED_GRAPH = build_graph()
