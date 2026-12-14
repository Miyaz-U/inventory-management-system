"""LangGraph supervisor workflow: supervisor → (inventory | sales | both) → finalize.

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

from app.ai import tools as T
from app.ai.llm import LLMError, structured
from app.ai.schemas import AgentResult, AgentSummary, FinalAnswer, Route, ToolPlan

NODE = {"inventory": "inventory_agent", "sales": "sales_agent"}

SUPERVISOR_PROMPT = (
    "You are the Retail Supervisor of a single fashion store. Decide which specialist(s) should answer: "
    "'inventory' (stock levels, low/out of stock, reorder, dead or slow stock, stock value, movements) and/or "
    "'sales' (revenue, bills, best sellers, trends, categories, sizes, colours, payment methods). "
    "Choose both for general or mixed questions."
)
AGENT_PROMPTS = {
    "inventory": "You are the Inventory Intelligence Agent. You analyse stock using read-only tools only.",
    "sales": "You are the Sales Intelligence Agent. You analyse sales using read-only tools only.",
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


def _ctx(config: RunnableConfig) -> dict:
    return config["configurable"]


def _inr(v: Any) -> str:
    d = Decimal(str(v)).quantize(Decimal("1"))
    sign, n = ("-" if d < 0 else ""), f"{abs(int(d)):d}"
    head, tail = n[:-3], n[-3:]
    head = re.sub(r"(\d)(?=(\d{2})+$)", r"\1,", head)
    return f"{sign}₹{head + ',' if head else ''}{tail}"


# ---------------------------------------------------------------- deterministic helpers

INV_WORDS = ("stock", "inventor", "reorder", "restock", "replenish", "low", "out of", "dead", "slow", "ageing",
             "aging", "movement", "available", "availability", "on hand", "shortage", "value")
SALES_WORDS = ("sale", "sell", "sold", "revenue", "bill", "best", "top", "trend", "payment", "upi", "cash", "card",
               "size", "colour", "color", "turnover", "earn", "income", "popular", "customer", "today", "week",
               "month", "growth", "perform")


GENERAL_WORDS = ("overview", "overall", "summary", "summarise", "summarize", "business", "store doing", "how are we",
                 "how is the store", "health")


def keyword_route(q: str) -> Route:
    text = q.lower()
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


def deterministic_plan(agent: str, q: str) -> list[dict]:
    text, days = q.lower(), period_days(q)
    if agent == "inventory":
        plan = [{"name": "stock_summary", "args": {}}]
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
        plan.append({"name": "top_products", "args": {"days": days, "limit": 5}})
    return plan


def inventory_summary(data: dict) -> AgentSummary:
    st = data.get("stock_summary", {})
    findings, recs = [], []
    summary = (f"Stock is worth {_inr(st.get('stock_value', 0))} at cost across {Decimal(st.get('units', '0')):.0f} "
               f"units in {st.get('active_variants', 0)} active variants. {st.get('low_stock_variants', 0)} variants "
               f"are at or below their reorder level ({st.get('out_of_stock_variants', 0)} out of stock).") if st else ""
    if low := data.get("low_stock_items", {}).get("items"):
        findings += [f"{i['product']} {i['size']}/{i['color']} ({i['sku']}): {i['stock']} left, reorder at "
                     f"{i['reorder_level']}" for i in low[:5]]
        recs.append(f"Raise a purchase for the {data['low_stock_items']['total_low']} low-stock variants, "
                    f"starting with {low[0]['sku']}.")
    if dead := data.get("dead_stock", {}):
        if dead["items"]:
            findings.append(f"{len(dead['items'])} in-stock variants had no sales in {dead['days']} days "
                            f"(worth {_inr(dead['listed_value'])} at cost), e.g. {dead['items'][0]['sku']}.")
            recs.append("Consider a markdown, bundle or better display for slow-moving variants.")
        else:
            findings.append(f"Every in-stock variant sold at least once in the last {dead['days']} days.")
    if cats := data.get("stock_by_category", {}).get("categories"):
        top = max(cats, key=lambda c: Decimal(c["value"]))
        findings.append(f"Largest stock value is in {top['category']} ({_inr(top['value'])}).")
    if mv := data.get("recent_movements", {}).get("by_type"):
        findings.append("Movements: " + ", ".join(f"{k} {v['count']}" for k, v in sorted(mv.items())) + ".")
    if hits := data.get("variant_stock", {}).get("variants"):
        findings += [f"{v['sku']}: {v['stock']} in stock" for v in hits[:5]]
    return AgentSummary(summary=summary or "No inventory data found.", findings=findings, recommendations=recs)


def sales_summary_text(data: dict) -> AgentSummary:
    ss = data.get("sales_summary", {})
    findings, recs = [], []
    summary = ""
    if ss:
        summary = (f"Net sales over the last {ss['days']} day(s) were {_inr(ss['net_sales'])} from {ss['bills']} "
                   f"bills (average {_inr(ss['avg_bill_value'])}); refunds were {_inr(ss['refunds'])}.")
        first, second = Decimal(ss["first_half_net"]), Decimal(ss["second_half_net"])
        if ss["days"] >= 7 and first > 0:
            change = (second - first) * 100 / first
            findings.append(f"Second half of the period is {abs(change):.0f}% {'up' if change >= 0 else 'down'} on "
                            "the first half.")
            if change < -10:
                recs.append("Sales are slowing: review window displays and consider a short promotion.")
    if top := data.get("top_products", {}).get("products"):
        findings.append("Best sellers: " + "; ".join(f"{p['name']} ({p['quantity']} sold)" for p in top[:5]) + ".")
        recs.append(f"Keep {top[0]['name']} well stocked in its popular sizes.")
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
    return AgentSummary(summary=summary or "No sales data found.", findings=findings, recommendations=recs)


TEMPLATES = {"inventory": inventory_summary, "sales": sales_summary_text}


def key_figures(agent: str, data: dict) -> dict[str, str]:
    if agent == "inventory" and (st := data.get("stock_summary")):
        return {"Stock value (cost)": _inr(st["stock_value"]), "Units in stock": f"{Decimal(st['units']):.0f}",
                "Low-stock variants": str(st["low_stock_variants"]), "Out of stock": str(st["out_of_stock_variants"])}
    if agent == "sales" and (ss := data.get("sales_summary")):
        return {f"Net sales ({ss['days']}d)": _inr(ss["net_sales"]), "Bills": str(ss["bills"]),
                "Average bill": _inr(ss["avg_bill_value"]), "Refunds": _inr(ss["refunds"])}
    return {}


# ---------------------------------------------------------------- nodes


def supervisor(state: State, config: RunnableConfig) -> dict:
    ctx, q = _ctx(config), state["question"]
    t0 = time.monotonic()
    if ctx["llm"] is not None:
        try:
            r = structured(ctx["llm"], ctx["budget"], SUPERVISOR_PROMPT, q, Route)
            agents = list(dict.fromkeys(r.agents))
            return {"route": agents, "route_reason": r.reason,
                    "trace": [{"step": "supervisor", "mode": "llm", "agents": agents, "ms": _ms(t0)}]}
        except LLMError as e:
            fb = {"fallbacks": [f"supervisor: {e}"]}
    else:
        fb = {}
    r = keyword_route(q)
    return {"route": r.agents, "route_reason": r.reason, **fb,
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
        entry["ms"] = _ms(t0)
        trace.append(entry)
    return data


def make_agent(agent: str):
    def node(state: State, config: RunnableConfig) -> dict:
        ctx, q = _ctx(config), state["question"]
        trace, fallbacks, limitations = [], [], []
        max_calls = ctx["settings"].ai_max_tool_calls
        plan, mode = None, "deterministic"
        if ctx["llm"] is not None:
            try:
                tp = structured(ctx["llm"], ctx["budget"],
                                f"{AGENT_PROMPTS[agent]} Available tools:\n{T.describe_tools(agent)}\n"
                                f"Choose at most {max_calls} tool calls that answer the question.", q, ToolPlan)
                plan, mode = [c.model_dump() for c in tp.calls], "llm"
            except LLMError as e:
                fallbacks.append(f"{agent} agent planning: {e}")
        if plan is None:
            plan = deterministic_plan(agent, q)
        if len(plan) > max_calls:
            limitations.append(f"{agent} agent: only the first {max_calls} tool calls were run")
            plan = plan[:max_calls]

        db = ctx["make_db"]()  # each agent runs in its own read-only session (agents may run in parallel)
        try:
            data = _run_plan(db, agent, plan, trace, limitations)
        finally:
            db.rollback()
            db.close()

        summary, summary_mode = None, "deterministic"
        if mode == "llm":
            try:
                summary = structured(
                    ctx["llm"], ctx["budget"],
                    f"{AGENT_PROMPTS[agent]} Write a short summary, findings and text-only recommendations using ONLY "
                    "the figures in the tool data. Never invent numbers. Amounts are in INR.",
                    f"Question: {q}\nTool data: {_compact(data)}", AgentSummary)
                summary_mode = "llm"
            except LLMError as e:
                fallbacks.append(f"{agent} agent summary: {e}")
        if summary is None:
            summary = TEMPLATES[agent](data)
        result = AgentResult(agent=agent, key_figures=key_figures(agent, data), data=data, **summary.model_dump())
        trace.append({"step": f"{agent}_agent", "plan": mode, "summary": summary_mode})
        return {"results": [result.model_dump()], "trace": trace, "fallbacks": fallbacks, "limitations": limitations}

    node.__name__ = NODE[agent]
    return node


def _compact(data: dict, limit: int = 6000) -> str:
    import json
    text = json.dumps(data, separators=(",", ":"), default=str)
    return text if len(text) <= limit else text[:limit] + "…(truncated)"


def finalize(state: State, config: RunnableConfig) -> dict:
    ctx = _ctx(config)
    results = sorted(state.get("results", []), key=lambda r: r["agent"])
    figures, findings, recs = {}, [], []
    for r in results:
        figures |= r["key_figures"]
        findings += r["findings"]
        recs += r["recommendations"]
    # Supervisor-mediated collaboration: best sellers that are running low on stock.
    by_agent = {r["agent"]: r["data"] for r in results}
    top = {p["name"] for p in by_agent.get("sales", {}).get("top_products", {}).get("products", [])}
    low = by_agent.get("inventory", {}).get("low_stock_items", {}).get("items", [])
    clash = sorted({i["product"] for i in low if i["product"] in top})
    if clash:
        findings.insert(0, f"Best sellers running low on stock: {', '.join(clash)}.")
        recs.insert(0, f"Reorder {', '.join(clash)} first — they sell fast and stock is low.")
    tools_used = sorted({t["tool"] for t in state.get("trace", []) if t.get("status") == "ok"})
    answer = " ".join(r["summary"] for r in results)
    reasoning = (f"The supervisor sent this to the {' and '.join(state['route'])} agent(s): {state['route_reason']}. "
                 f"Figures come from read-only queries: {', '.join(tools_used) or 'none'}.")
    mode = "deterministic"
    if ctx["llm"] is not None:
        try:
            fa = structured(ctx["llm"], ctx["budget"],
                            "You are the Retail Supervisor. Combine the specialists' results into one clear answer for "
                            "the store manager. Use only figures present in the results. Recommendations are advice "
                            "only; you cannot change any data.",
                            f"Question: {state['question']}\nResults: "
                            f"{_compact([{k: r[k] for k in ('agent', 'summary', 'key_figures', 'findings')} for r in results])}",
                            FinalAnswer)
            answer, reasoning, mode = fa.answer, fa.reasoning_summary, "llm"
        except LLMError as e:
            return {"answer": _answer(answer, reasoning, figures, findings, recs, results, state),
                    "fallbacks": [f"supervisor summary: {e}"],
                    "trace": [{"step": "finalize", "mode": "deterministic"}]}
    return {"answer": _answer(answer, reasoning, figures, findings, recs, results, state),
            "trace": [{"step": "finalize", "mode": mode}]}


def _answer(answer, reasoning, figures, findings, recs, results, state) -> dict:
    return {"answer": answer, "reasoning_summary": reasoning, "key_figures": figures,
            "findings": findings[:12], "recommendations": list(dict.fromkeys(recs))[:8],
            "agents_used": state["route"], "route_reason": state["route_reason"], "agent_results": results}


def build_graph():
    g = StateGraph(State)
    g.add_node("supervisor", supervisor)
    for agent, node in NODE.items():
        g.add_node(node, make_agent(agent))
        g.add_edge(node, "finalize")
    g.add_node("finalize", finalize)
    g.add_edge(START, "supervisor")
    g.add_conditional_edges("supervisor", lambda s: [NODE[a] for a in s["route"]], list(NODE.values()))
    g.add_edge("finalize", END)
    return g.compile()


GRAPH = build_graph()
