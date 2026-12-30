"""Question interpretation for the unified assistant: capabilities, store scope, SKU and tool plans.

The capabilities and inventory tools come from what the question asks (`intent`): its exclusions ("do not include
sales") are honoured, and a clear question needs no model call for planning, which leaves the token budget for the
answer. Only a question with no clear topic is planned by the model, within the same rules as the four-agent graph:
a replenishment, supplier or store-transfer question always uses the fixed tool plans (the calculation is the source
of truth); a product-ranking question always calls `top_products`; the replenishment capability always calls
`replenishment_recommendations`; the model may choose only existing tools of the capabilities it chose, with valid
arguments."""

import json

from pydantic import ValidationError

from app.ai import tools as T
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
from app.ai.unified import intent as I
from app.ai.unified import registry
from app.ai.unified.prompts import PLAN_PROMPT
from app.ai.unified.state import CAPABILITIES, UnifiedPlan

# The model plans only when this many tokens are left for the question: below it, planning would leave too little
# for the answer (the answer is the call that matters), so the built-in plan is used instead.
PLAN_MIN_TOKENS = 3000


def _forced(q: str, scope: dict | None) -> list[str]:
    """Capabilities a question needs whatever the model chose (as in the four-agent supervisor)."""
    return (["sales"] if ranking_basis(q) else []) + (
        ["replenishment"] if is_supplier_question(q) or (scope and scope["transfer"]) else [])


def ordered(caps: list[str]) -> list[str]:
    return [c for c in CAPABILITIES if c in normalise_route(caps)]


def keyword_capabilities(q: str, scope: dict | None) -> tuple[list[str], str]:
    """The four-agent supervisor's keyword route and store-transfer rule (for a question with no clear topic)."""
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


def _invalid(cap: str, call: dict) -> str | None:
    """Why a model-chosen call's arguments are invalid (None = valid), checked before anything runs."""
    try:
        T.agent_tools(cap)[call["name"]].args.model_validate(call.get("args") or {})
    except ValidationError as e:
        return f"{call['name']}: {e.errors()[0]['msg']}"
    return None


def built_in_plan(cap: str, q: str, caps: list[str], sku, scope, it: I.Intent) -> list[dict]:
    if cap == "inventory" and caps == ["inventory"]:  # an inventory-only question: the tools for what it asks
        return I.inventory_plan(it, sku)
    plan = deterministic_plan(cap, q, caps, sku=sku, scope=scope)
    if cap == "inventory" and "replenishment" not in caps and not sku and not I.VARIANT_WORDS_RE.search(it.text):
        # the four-agent plan lists every variant for "each product" / "all products"; the assistant lists
        # variants only when the question asks for variants or SKUs
        plan = [c for c in plan if c["name"] != "variant_stock"]
    return plan


def make_plan(ctx: dict, q: str, scope: dict | None, lookup=None) -> dict:
    """{capabilities, reason, plans, denied, mode, fallbacks, limitations, intent}. `lookup`: a read-only session
    for the SKU lookup (only a SKU that exists is used as a filter or for supplier_options)."""
    max_calls = ctx["settings"].ai_max_tool_calls
    fallbacks, limitations, denied = [], [], []
    it = I.read(q, scope)
    chosen, mode = None, ("rules" if it.capabilities else "deterministic")
    budget = ctx.get("budget")
    room = (budget.max_tokens - budget.tokens) if budget is not None else PLAN_MIN_TOKENS
    if ctx["llm"] is not None and it.capabilities is None and room >= PLAN_MIN_TOKENS:
        try:
            up = structured(ctx["llm"], ctx["budget"],
                            PLAN_PROMPT.format(max_calls=max_calls, tools=registry.describe()), q, UnifiedPlan)
            chosen, mode = up, "llm"
        except LLMError as e:
            fallbacks.append(f"assistant planning: {e}")
    if it.capabilities:
        caps, reason = ordered(it.capabilities + _forced(q, scope)), it.reason
    elif chosen is not None:
        caps, reason = ordered(list(chosen.capabilities) + _forced(q, scope)), chosen.reason
    else:
        caps, reason = keyword_capabilities(q, scope)
    if it.exclude_sales and "sales" in caps and "replenishment" not in caps and not ranking_basis(q):
        caps = [c for c in caps if c != "sales"] or ["inventory"]  # asked to leave sales out
        reason += " (sales excluded as asked)"
    sku = resolve_sku(lookup, q) if lookup is not None and sku_candidates(q) else None
    fixed = "replenishment" in caps  # the calculation decides: every capability uses its fixed plan
    model_calls: dict[str, list[dict]] = {}
    if chosen is not None and not fixed:
        for c in chosen.calls:
            call = c.model_dump()
            if (cap := registry.owner(call["name"])) in caps:
                model_calls.setdefault(cap, []).append(call)
            else:  # an unknown tool, or one outside the chosen capabilities: never run
                denied.append(call)
    plans = {}
    for cap in caps:
        plan = model_calls.get(cap)
        if plan and (bad := [x for c in plan if (x := _invalid(cap, c))]):
            # e.g. sales_summary(days=0): the built-in plan answers instead of a call that would fail
            fallbacks.append(f"assistant planning: invalid arguments chosen by the model ({bad[0]}); the built-in "
                             f"{cap} plan was used")
            plan = None
        plans[cap] = finish(cap, plan or built_in_plan(cap, q, caps, sku, scope, it), q, max_calls, limitations)
    if chosen is not None and not fixed and not model_calls:
        mode = "llm-route"  # the model chose the capabilities; the tools are the built-in plans
    return {"capabilities": caps, "reason": reason, "plans": plans, "denied": denied, "mode": mode,
            "fallbacks": fallbacks, "limitations": limitations, "sku": sku, "intent": it}
