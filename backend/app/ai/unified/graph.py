"""The unified Trendz AI Assistant graph: plan → run the permitted read-only tools → collect the capability
results → one model explanation (validated against the calculated evidence) → final answer, with the built-in
answer whenever the model is absent, fails or contradicts the calculations.

It reuses the four-agent graph's functions (store scope, SKU lookup, fixed plans, templates, calculated
statements, evidence checks), so the figures are the same; it never invokes the four-agent graph."""

import time

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph

from app.ai import tools as T
from app.ai.evidence import ranking_basis
from app.ai.graph import compose, finish_result, model_answer, store_scope
from app.ai.llm import LLMError
from app.ai.unified import planner, registry
from app.ai.unified.prompts import FINAL_PROMPT
from app.ai.unified.state import ASSISTANT, UnifiedState

LABEL = {"inventory": "inventory", "sales": "sales", "replenishment": "stock replenishment"}


def _ms(t0: float) -> int:
    return int((time.monotonic() - t0) * 1000)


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
    finally:
        lookup.rollback()
        lookup.close()
    trace = [{"step": "assistant_plan", "mode": p["mode"], "agents": p["capabilities"], "ms": _ms(t0)}]
    for call in p["denied"]:  # traced, never run
        trace.append({"step": "assistant", "tool": call["name"], "args": call.get("args", {}), "status": "denied",
                      "ms": 0})
    limitations = p["limitations"] + [
        f"Tool '{c['name']}' is not part of this answer's plan, so it was not run" for c in p["denied"]]
    return {"capabilities": p["capabilities"], "reason": p["reason"], "scope": scope, "plans": p["plans"],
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


def answer(state: UnifiedState, config: RunnableConfig) -> dict:
    ctx, q, caps = config["configurable"], state["question"], state["capabilities"]
    trace = state.get("trace", [])
    c = compose(state.get("results", []), q, caps, state.get("scope"), trace)
    reasoning = (f"The Trendz AI Assistant used its {' and '.join(LABEL[x] for x in caps)} capabilities: "
                 f"{state['reason']}. Figures come from read-only queries: {', '.join(c['tools_used']) or 'none'}.")
    if "replenishment" in caps:
        reasoning += (" Quantities come from the deterministic replenishment calculation, using the sales and "
                      "inventory results; they are calculated, not generated, and nothing was ordered.")
    text, mode, fallbacks, extra = c["answer"], "deterministic", list(c["recheck_notes"]), {}
    if ctx["llm"] is not None:
        try:
            fa, text = model_answer(ctx, FINAL_PROMPT, q, c, len(caps), trace)
            reasoning, mode = fa.reasoning_summary, "llm"
        except LLMError as e:
            fallbacks.append(f"assistant answer: {e}")
            if rejected := getattr(e, "rejected", ""):
                extra = {"rejected": rejected[:400]}
    out = {"answer": text, "reasoning_summary": reasoning, "key_figures": c["figures"],
           "findings": c["findings"][:12], "recommendations": list(dict.fromkeys(c["recs"]))[:8],
           "agents_used": [ASSISTANT], "route_reason": state["reason"], "agent_results": c["results"]}
    return {"answer": out, "limitations": c["dropped_notes"], "fallbacks": fallbacks,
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
