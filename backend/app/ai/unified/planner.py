"""Question interpretation for the unified assistant: capabilities, store scope, SKU and tool plans.

The same rules as the four-agent graph: a replenishment, supplier or store-transfer question always uses the fixed
tool plans (the calculation is the source of truth) for all three capabilities; a product-ranking question always
calls `top_products`; the replenishment capability always calls `replenishment_recommendations`. Only outside the
replenishment route may the model choose tools, and only the existing tools of a capability it chose."""

import json

from app.ai.evidence import is_supplier_question, ranking_basis
from app.ai.graph import (
    deterministic_plan,
    ensure_ranking_call,
    keyword_route,
    normalise_route,
    period_days,
    resolve_sku,
    sku_candidates,
)
from app.ai.llm import LLMError, structured
from app.ai.unified import registry
from app.ai.unified.prompts import PLAN_PROMPT
from app.ai.unified.state import CAPABILITIES, UnifiedPlan


def _forced(q: str, scope: dict | None) -> list[str]:
    """Capabilities a question needs whatever the model chose (as in the four-agent supervisor)."""
    return (["sales"] if ranking_basis(q) else []) + (
        ["replenishment"] if is_supplier_question(q) or (scope and scope["transfer"]) else [])


def ordered(caps: list[str]) -> list[str]:
    return [c for c in CAPABILITIES if c in normalise_route(caps)]


def keyword_capabilities(q: str, scope: dict | None) -> tuple[list[str], str]:
    """The built-in route (no model): the four-agent supervisor's keyword route and store-transfer rule."""
    r = keyword_route(q)
    if scope and scope["transfer"] and "replenishment" not in r.agents:
        return ordered(["replenishment"]), ("Store transfer question: the replenishment capability evaluates the "
                                            "receiving store")
    return ordered(r.agents), r.reason


def _key(call: dict) -> str:
    return json.dumps([call["name"], call.get("args") or {}], sort_keys=True, default=str)


def finish(cap: str, plan: list[dict], q: str, max_calls: int, limitations: list) -> list[dict]:
    """Mandatory calls first, no duplicate calls, within the existing per-capability tool-call limit."""
    basis = ranking_basis(q) if cap == "sales" else None
    if basis:  # product rankings come from the product records, whatever was planned
        plan = ensure_ranking_call(plan, basis, period_days(q))
    if cap == "replenishment" and not any(c["name"] == "replenishment_recommendations" for c in plan):
        plan = [{"name": "replenishment_recommendations", "args": {"limit": 8}}] + plan  # source of truth
    seen, out = set(), []
    for c in plan:
        if (k := _key(c)) not in seen:
            seen.add(k)
            out.append({"name": c["name"], "args": dict(c.get("args") or {})})
    if len(out) > max_calls:
        limitations.append(f"assistant ({cap}): only the first {max_calls} tool calls were run")
        out = out[:max_calls]
    return out


def make_plan(ctx: dict, q: str, scope: dict | None, lookup=None) -> dict:
    """{capabilities, reason, plans, denied, mode, fallbacks, limitations}. `lookup`: a read-only session for the
    SKU lookup (only a SKU that exists is used as a filter or for supplier_options)."""
    max_calls = ctx["settings"].ai_max_tool_calls
    fallbacks, limitations, denied = [], [], []
    chosen, mode = None, "deterministic"
    if ctx["llm"] is not None:
        try:
            up = structured(ctx["llm"], ctx["budget"],
                            PLAN_PROMPT.format(max_calls=max_calls, tools=registry.describe()), q, UnifiedPlan)
            chosen, mode = up, "llm"
        except LLMError as e:
            fallbacks.append(f"assistant planning: {e}")
    if chosen is not None:
        caps, reason = ordered(list(chosen.capabilities) + _forced(q, scope)), chosen.reason
    else:
        caps, reason = keyword_capabilities(q, scope)
    sku = resolve_sku(lookup, q) if lookup is not None and sku_candidates(q) else None
    fixed = "replenishment" in caps  # the calculation decides: every capability uses its fixed plan
    plans = {}
    model_calls: dict[str, list[dict]] = {}
    if chosen is not None and not fixed:
        for c in chosen.calls:
            call = c.model_dump()
            if (cap := registry.owner(call["name"])) in caps:
                model_calls.setdefault(cap, []).append(call)
            else:  # an unknown tool, or one outside the chosen capabilities: never run
                denied.append(call)
    for cap in caps:
        plan = model_calls.get(cap) or deterministic_plan(cap, q, caps, sku=sku, scope=scope)
        plans[cap] = finish(cap, plan, q, max_calls, limitations)
    if chosen is not None and not fixed and not model_calls:
        mode = "llm-route"  # the model chose the capabilities; the tools are the built-in plans
    return {"capabilities": caps, "reason": reason, "plans": plans, "denied": denied, "mode": mode,
            "fallbacks": fallbacks, "limitations": limitations, "sku": sku}
