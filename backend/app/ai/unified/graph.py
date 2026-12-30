"""The unified Trendz AI Assistant graph: plan → run the permitted read-only tools → collect the capability
results → one model explanation (validated against the calculated evidence) → final answer, with the built-in
answer whenever the model is absent, fails or contradicts the calculations.

It reuses the four-agent graph's functions (store scope, SKU lookup, fixed plans, templates, calculated
statements, evidence checks), so the figures are the same; it never invokes the four-agent graph."""

import re
import time

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph

from app.ai import tools as T
from app.ai.evidence import ranking_basis
from app.ai.graph import NO_LOW_STOCK, compose, finish_result, model_answer, store_scope, variant_stock_statement
from app.ai.llm import LLMError
from app.ai.unified import planner, registry
from app.ai.unified.prompts import FINAL_PROMPT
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


ADVICE_RE = re.compile(r"\b(?:recommend\w*|advi[cs]e\w*|suggest\w*|should|consider\w*|we urge)\b", re.I)
# "All 57 variants are listed", "the complete list": a complete-list claim (checked when a list is partial)
COMPLETE_RE = re.compile(r"\b(?:all|every)\s+(?:the\s+)?(?:\d+\s+)?(?:active\s+)?(?:variants?|products?|items?|skus?)"
                         r"\s+(?:are|were|is|have\s+been)\s+(?:listed|shown|included)\b"
                         r"|\b(?:complete|full)\s+list\b", re.I)
SALES_RE = re.compile(r"\b(?:sales?|sold|revenue|best[- ]sell\w*|top[- ]sell\w*|bills?|payments?)\b", re.I)


def focus(c: dict, state: UnifiedState) -> list[str]:
    """Shape the answer to the question (unified only): a list asked for "only" is the answer, recommendations and
    sales left out when asked, truncated lists said to be partial. Returns notes to disclose."""
    it, by_cap = state.get("intent") or {}, {r["agent"]: r["data"] for r in c["results"]}
    inv, lead, notes = by_cap.get("inventory", {}), [], []
    if (ls := inv.get("low_stock_items")) is not None and (it.get("focused") or "stock_summary" not in inv):
        lead.append(low_stock_list(ls))
        c["figures"] = {"Below reorder level": str(ls["total_low"])} | c["figures"]
        if it.get("focused"):  # "list only": the list is the answer
            c["findings"] = []
            c["answer"] = ""
    if (vs := inv.get("variant_stock")) is not None and vs["truncated"]:
        lead.append(variant_stock_statement(vs))  # a partial list is never presented as complete
    if lead:
        c["statement"] = " ".join(lead + ([c["statement"]] if c["statement"] else []))
        c["answer"] = " ".join(x for x in (c["statement"], c["answer"]) if x)
    if it.get("exclude_recommendations"):
        c["recs"] = []
    if it.get("all_stores"):  # cross-store aggregation is not supported: said first, figures labelled
        name = it.get("store_name") or "the selected store"
        notice = (f"The AI Assistant cannot combine figures across stores (cross-store totals are not supported). "
                  f"The figures below are for the selected store, {name}, only; they are not all-store totals.")
        # first in both the built-in answer and the calculated statement a model answer follows
        c["statement"] = " ".join(x for x in (notice, c["statement"]) if x)
        c["answer"] = " ".join(x for x in (notice, c["answer"]) if x)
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
            fa, model_text = model_answer(ctx, FINAL_PROMPT, q, c, len(caps), trace)
            if it.get("exclude_recommendations") and ADVICE_RE.search(fa.answer):
                raise LLMError("the answer gave recommendations the question asked to leave out")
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
