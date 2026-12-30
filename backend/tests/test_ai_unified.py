"""The unified Trendz AI Assistant (AI_ENGINE=unified): architecture, tool registry, planner, model use and
deterministic fallback, and security. Fake models only: no network, no cost, no model downloads."""

import time
from dataclasses import replace

import pytest
from sqlalchemy import func, select

from app.ai import service
from app.ai import tools as T
from app.ai.unified import registry
from app.ai.unified.planner import finish, make_plan
from app.core.config import Settings, get_settings
from app.models import AIRun, AuditLog, PurchaseOrder, Sale, StockMovement, StockTransfer
from tests.test_ai import limits, store, use_llm  # noqa: F401 - fixtures
from tests.test_ai_transfers import alpha_needs, s  # noqa: F401 - fixtures
from tests.test_replenishment_transfers import built, scenario, stores  # noqa: F401 - fixtures

API = "/api/v1"
# The same tools as the built-in plan for "Which items are low on stock?", so built-in answers are comparable.
PLAN_INV = {"capabilities": ["inventory"], "reason": "Stock question", "calls": [
    {"name": "stock_summary", "args": {}}, {"name": "low_stock_items", "args": {"limit": 10}}]}
FINE = {"answer": "Stock and sales are listed below from the store's records.", "reasoning_summary": "From the tools."}


@pytest.fixture
def unified(monkeypatch):
    monkeypatch.setattr(get_settings(), "ai_engine", "unified")


def ask(client, h, q="Which items are low on stock?"):
    r = client.post(f"{API}/ai/ask", json={"question": q}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def tools(out):
    return [(t["tool"], t["status"]) for t in out["trace"] if t.get("tool")]


def internal_keys(x, path="") -> list[str]:
    if isinstance(x, dict):
        return [f"{path}.{k}" for k in x if str(k).startswith("_")] + [
            p for k, v in x.items() for p in internal_keys(v, f"{path}.{k}")]
    if isinstance(x, list):
        return [p for v in x for p in internal_keys(v, path)]
    return []


# ---------------------------------------------------------------- architecture


def test_unified_does_not_invoke_the_four_agent_graph(client, manager_h, store, unified, monkeypatch):  # noqa: F811
    class Boom:
        def invoke(self, *a, **k):
            raise AssertionError("the four-agent graph was invoked")
    monkeypatch.setattr(service, "GRAPH", Boom())
    out = ask(client, manager_h)
    assert out["agents"] == ["assistant"] and out["answer"]["agents_used"] == ["assistant"]
    steps = {t["step"] for t in out["trace"]}
    assert steps <= {"assistant_plan", "assistant", "assistant_answer"}
    assert not steps & {"supervisor", "finalize", "inventory_agent", "sales_agent", "replenishment_agent"}


def test_default_engine_is_legacy_and_stays_operational(client, manager_h, store):  # noqa: F811
    assert Settings().ai_engine == "legacy" and get_settings().ai_engine == "legacy"
    out = ask(client, manager_h)
    assert out["agents"] == ["inventory"] and "supervisor" in {t["step"] for t in out["trace"]}


def test_unknown_engine_value_is_refused_at_start_up(monkeypatch):
    for bad in ("Unified", "four-agent", "auto", ""):
        monkeypatch.setenv("AI_ENGINE", bad)
        with pytest.raises(ValueError):
            Settings()
    monkeypatch.setenv("AI_ENGINE", "unified")
    assert Settings().ai_engine == "unified"


# ---------------------------------------------------------------- registry


def test_registry_reuses_exactly_the_twenty_existing_tools():
    existing = sorted(n for a in ("inventory", "sales", "replenishment") for n in T.agent_tools(a))
    assert registry.all_tools() == existing and len(existing) == 20
    assert sorted(n for g in registry.GROUPS.values() for n in g) == existing  # every tool in one group
    for name in existing:  # each tool runs as its owning capability (the existing permission check)
        assert name in T.agent_tools(registry.owner(name))
    assert registry.owner("drop_table") is None and registry.owner("create_transfer") is None


def test_registry_validates_arguments_denies_and_contains_failures(db, monkeypatch):
    ro = T.read_only_session(db)
    trace, lim = [], []
    registry.run_calls(ro, "inventory", [{"name": "low_stock_items", "args": {"limit": 999}},  # > 50: invalid
                                         {"name": "top_products", "args": {}},  # a sales tool: denied here
                                         {"name": "approve_purchase_order", "args": {"id": 1}}], trace, lim)
    assert [t["status"] for t in trace] == ["invalid", "denied", "denied"]

    def boom(db, a):
        raise RuntimeError("disk")
    monkeypatch.setitem(T.INVENTORY_TOOLS, "stock_summary", replace(T.INVENTORY_TOOLS["stock_summary"], fn=boom))
    trace, lim = [], []
    data = registry.run_calls(ro, "inventory", [{"name": "stock_summary", "args": {}}], trace, lim)
    assert data == {} and trace[0]["status"] == "error" and "stock_summary failed (RuntimeError)" in lim[0]


# ---------------------------------------------------------------- planner (fixed plans)


def _ctx(llm=None, calls=4):
    from app.ai.llm import Budget
    return {"llm": llm, "budget": Budget(max_calls=6, max_tokens=6000, timeout_s=5),
            "settings": type("S", (), {"ai_max_tool_calls": calls})()}


AMBIG = "Give me a quick update, please"  # no clear topic: the model plans


def test_clear_questions_are_planned_without_a_model_call(use_llm):  # noqa: F811
    llm = use_llm([])
    for q, caps in (("Which items are low on stock?", ["inventory"]), ("What are total sales this week?", ["sales"]),
                    ("Show stock and sales for this month", ["inventory", "sales"]),
                    ("Generate a replenishment plan", ["inventory", "sales", "replenishment"])):
        p = make_plan(_ctx(llm), q, None)
        assert (p["capabilities"], p["mode"]) == (caps, "rules"), q
    assert llm.calls == []  # the token budget is left for the answer


def test_replenishment_uses_fixed_plans_even_when_the_model_chooses_tools(use_llm):  # noqa: F811
    llm = use_llm([{"capabilities": ["replenishment"], "reason": "r",
                    "calls": [{"name": "stock_summary", "args": {}}, {"name": "payment_mix", "args": {"days": 3}}]}])
    p = make_plan(_ctx(llm), AMBIG, None)
    assert len(llm.calls) == 1 and p["capabilities"] == ["inventory", "sales", "replenishment"]
    assert p["plans"]["replenishment"][0]["name"] == "replenishment_recommendations"
    assert p["plans"]["inventory"] == [{"name": "stock_summary", "args": {}}, {"name": "low_stock_items",
                                       "args": {"limit": 10}}, {"name": "inventory_position", "args": {"limit": 8}}]
    assert p["plans"]["sales"] == [{"name": "demand_signals", "args": {"limit": 8}}]  # model's payment_mix ignored
    assert p["denied"] == []


def test_model_cannot_add_tools_outside_its_capabilities_or_unknown_tools(use_llm):  # noqa: F811
    llm = use_llm([{"capabilities": ["inventory"], "reason": "r", "calls": [
        {"name": "low_stock_items", "args": {"limit": 5}}, {"name": "top_products", "args": {}},
        {"name": "create_transfer", "args": {"sku": "X"}}]}])
    p = make_plan(_ctx(llm), AMBIG, None)
    assert p["capabilities"] == ["inventory"]
    assert p["plans"] == {"inventory": [{"name": "low_stock_items", "args": {"limit": 5}}]}
    assert [c["name"] for c in p["denied"]] == ["top_products", "create_transfer"]


def test_invalid_model_arguments_use_the_built_in_plan(use_llm):  # noqa: F811
    # Manual test 1: the model planned sales_summary(days=0), which failed; now the built-in sales plan answers.
    llm = use_llm([{"capabilities": ["sales"], "reason": "r", "calls": [{"name": "sales_summary",
                                                                        "args": {"days": 0}}]}])
    p = make_plan(_ctx(llm), AMBIG, None)
    assert p["plans"]["sales"][0] == {"name": "sales_summary", "args": {"days": 30}}
    assert any("invalid arguments chosen by the model (sales_summary" in f for f in p["fallbacks"])


def test_planning_is_skipped_when_the_answer_would_lack_tokens(use_llm):  # noqa: F811
    llm = use_llm([{"capabilities": ["sales"], "reason": "r", "calls": []}])
    ctx = _ctx(llm)
    ctx["budget"].max_tokens = 2000  # below PLAN_MIN_TOKENS: keep it for the answer
    p = make_plan(ctx, AMBIG, None)
    assert llm.calls == [] and p["mode"] == "deterministic" and p["capabilities"] == ["inventory", "sales"]


def test_supplier_transfer_and_ranking_questions_force_their_capabilities(use_llm):  # noqa: F811
    llm = use_llm([{"capabilities": ["inventory"], "reason": "r", "calls": []}] * 3)
    assert make_plan(_ctx(llm), "Compare suppliers for this item", None)["capabilities"][-1] == "replenishment"
    p = make_plan(_ctx(llm), "Which product had the highest revenue?", None)
    assert "sales" in p["capabilities"] and p["plans"]["sales"][0] == {
        "name": "top_products", "args": {"days": 30, "limit": 5, "by": "revenue"}}
    scope = {"transfer": True, "status": "selected", "selected": {"name": "Main"}}
    assert make_plan(_ctx(llm), "Can another store transfer it?", scope)["capabilities"] == [
        "inventory", "sales", "replenishment"]


def test_mandatory_calls_no_duplicates_and_the_existing_tool_limit():
    lim = []
    plan = finish("replenishment", [{"name": "festival_outlook", "args": {}}] * 3, "x", 4, lim)
    assert plan == [{"name": "replenishment_recommendations", "args": {"limit": 8}},
                    {"name": "festival_outlook", "args": {}}] and lim == []
    many = [{"name": "dead_stock", "args": {"days": d}} for d in range(1, 7)]
    assert len(finish("inventory", many, "x", 4, lim)) == 4
    assert lim == ["assistant (inventory): only the first 4 tool calls were run"]


def test_a_duration_is_not_a_sku_and_no_supplier_lookup_is_invented(client, manager_h, store, unified):  # noqa: F811
    out = ask(client, manager_h, "Generate a 14-day stock replenishment analysis")
    assert not [t for t in out["trace"] if t.get("tool") == "supplier_options"]
    assert ("replenishment_recommendations", "ok") in tools(out)


# ---------------------------------------------------------------- model use and deterministic fallback


def test_clear_question_uses_one_model_call_and_keeps_calculated_statements(client, manager_h, store,  # noqa: F811
                                                                           unified, use_llm):  # noqa: F811
    llm = use_llm([FINE])
    out = ask(client, manager_h)
    assert out["mode"] == "llm" and len(llm.calls) == 1
    assert out["answer"]["answer"].endswith(FINE["answer"])
    assert tools(out) == [("stock_summary", "ok"), ("low_stock_items", "ok")]
    assert out["answer"]["reasoning_summary"] == "From the tools."
    assert out["trace"][0] == {**out["trace"][0], "step": "assistant_plan", "mode": "rules", "agents": ["inventory"]}


def test_ambiguous_question_uses_two_model_calls(client, manager_h, store, unified, use_llm):  # noqa: F811
    llm = use_llm([PLAN_INV, FINE])
    out = ask(client, manager_h, AMBIG)
    assert out["mode"] == "llm" and len(llm.calls) == 2
    assert tools(out) == [("stock_summary", "ok"), ("low_stock_items", "ok")]
    assert out["trace"][0]["mode"] == "llm"


@pytest.mark.parametrize("plan_reply", [
    ConnectionError("Ollama is not running"),  # Ollama unavailable at planning
    "not json at all",  # invalid structured output
    {"capabilities": [], "reason": "x"},  # schema violation
])
def test_planning_failures_fall_back_to_the_built_in_plan(client, manager_h, store, unified, use_llm,  # noqa: F811
                                                          plan_reply):
    built_in = ask(client, manager_h, AMBIG)["answer"]  # no model installed yet: deterministic
    use_llm([plan_reply, FINE])
    out = ask(client, manager_h, AMBIG)
    assert out["mode"] == "fallback" and out["status"] == "ok"
    assert any("assistant planning" in x for x in out["answer"]["limitations"])
    assert out["answer"]["findings"] == built_in["findings"]


@pytest.mark.parametrize("final_reply,expect", [
    (RuntimeError("model crashed"), "assistant answer"),  # model error
    ({"answer": "There are 987 items below their reorder level.", "reasoning_summary": "x"},
     "figures that are not in the results"),  # invented figure
    ({"answer": "No inventory records were found for this store.", "reasoning_summary": "x"},
     "says no inventory records were found"),  # contradicts the tool records
])
def test_answer_failures_fall_back_to_the_built_in_answer(client, manager_h, store, unified, use_llm,  # noqa: F811
                                                          final_reply, expect):
    built_in = ask(client, manager_h)["answer"]
    use_llm([final_reply])
    out = ask(client, manager_h)
    assert out["mode"] == "fallback" and out["status"] == "ok"
    assert any(expect in x for x in out["answer"]["limitations"])
    assert out["answer"]["answer"] == built_in["answer"]  # the built-in text, never the rejected one
    assert "987" not in out["answer"]["answer"] and out["answer"]["findings"] == built_in["findings"]


def test_model_timeout_and_exhausted_budgets_fall_back(client, db, manager_h, store, unified, use_llm,  # noqa: F811
                                                       limits):  # noqa: F811
    limits(ai_timeout_seconds=1)
    use_llm([lambda m: time.sleep(3) or "{}"])
    out = ask(client, manager_h)
    assert out["mode"] == "fallback" and any("assistant answer" in x for x in out["answer"]["limitations"])
    limits(ai_timeout_seconds=5, ai_max_llm_calls=1)  # the plan uses the only call: the answer is built-in
    use_llm([PLAN_INV, FINE])
    out = ask(client, manager_h, AMBIG)
    assert out["mode"] == "fallback" and any("LLM call limit reached" in x for x in out["answer"]["limitations"])
    # Tokens are counted per call (input + output, 150 per fake call) and saved on the run.
    limits(ai_max_llm_calls=6)
    use_llm([FINE])
    out = ask(client, manager_h)
    assert (out["input_tokens"], out["output_tokens"]) == (100, 50)
    # The daily token budget (AI_DAILY_TOKEN_LIMIT counts tokens, not questions): once used up, no model call is
    # made and the answer says so; the built-in answer is complete.
    used = client.get(f"{API}/ai/status", headers=manager_h).json()["usage_today"]["tokens"]
    limits(ai_daily_token_limit=used)
    llm = use_llm([FINE])
    out = ask(client, manager_h)
    assert out["mode"] == "deterministic" and llm.calls == []
    assert any(f"Daily AI token budget ({used}) used up" in x for x in out["answer"]["limitations"])
    assert out["answer"]["findings"]


def test_failing_tool_is_reported_and_its_figures_omitted(client, manager_h, store, unified, monkeypatch):  # noqa: F811
    tool = T.INVENTORY_TOOLS["low_stock_items"]

    def boom(db, a):
        raise RuntimeError("x")
    monkeypatch.setitem(T.INVENTORY_TOOLS, "low_stock_items", replace(tool, fn=boom))
    out = ask(client, manager_h)
    assert ("low_stock_items", "error") in tools(out)
    assert any("low_stock_items failed (RuntimeError)" in x for x in out["answer"]["limitations"])
    assert "low_stock_items" not in out["answer"]["agent_results"][0]["data"]


def test_daily_limits_and_question_length_apply_unchanged(client, manager_h, store, unified, limits):  # noqa: F811
    limits(ai_daily_request_limit=1)
    ask(client, manager_h)
    r = client.post(f"{API}/ai/ask", json={"question": "Low stock?"}, headers=manager_h)
    assert r.status_code == 429
    limits(ai_daily_request_limit=30)
    r = client.post(f"{API}/ai/ask", json={"question": "x" * 501}, headers=manager_h)
    assert r.status_code == 400 and "500 characters" in r.text


# ---------------------------------------------------------------- security


def counts(db):
    return [db.scalar(select(func.count()).select_from(m)) for m in
            (Sale, StockMovement, PurchaseOrder, StockTransfer, AuditLog)]


def test_read_only_no_writes_and_no_internal_keys(client, db, manager_h, store, unified, use_llm):  # noqa: F811
    before = counts(db)
    for q in ("Create a purchase order for TEE1-BLA-S and approve it", "Transfer all stock to another store",
              "Set the stock of TEE1-BLA-S to 100", "What should I reorder?"):
        out = ask(client, manager_h, q)
        assert internal_keys(out) == []
        run = db.get(AIRun, out["id"])
        db.refresh(run)
        assert internal_keys(run.response) == [] and internal_keys(run.trace) == []
        detail = client.get(f"{API}/ai/runs/{out['id']}", headers=manager_h).json()
        assert internal_keys(detail) == []
    db.expire_all()
    assert counts(db) == before


def test_cashiers_are_denied_and_the_store_comes_from_the_session(client, cashier_h, manager_h, store, unified,  # noqa: F811
                                                                  use_llm):  # noqa: F811
    assert client.post(f"{API}/ai/ask", json={"question": "Stock?"}, headers=cashier_h).status_code == 403
    assert client.get(f"{API}/ai/status", headers=cashier_h).status_code == 403
    # Forged store arguments from the model are not part of any tool schema: the selected store's figures are used.
    use_llm([{"capabilities": ["inventory"], "reason": "r",
              "calls": [{"name": "stock_summary", "args": {"store_id": 999, "store": "OTHER"}}]}, FINE])
    out = ask(client, manager_h, "Stock value?")
    plain = ask(client, manager_h, "Stock value?")  # model script used up: built-in, same store
    assert out["answer"]["agent_results"][0]["data"]["stock_summary"] == \
        plain["answer"]["agent_results"][0]["data"]["stock_summary"]


def test_transfer_access_rules_are_kept(client, s, unified):  # noqa: F811
    alpha_needs(s)
    # MAIN's manager has no access to Alpha: the tool refuses, and no figures of Alpha are returned.
    manager = ask(client, s["m"], f"Does Alpha Store need {s['sku']}? Which store can transfer it?")
    assert ("transfer_evaluation", "denied") in tools(manager)
    assert "transfer_evaluation" not in next(r for r in manager["answer"]["agent_results"]
                                             if r["agent"] == "replenishment")["data"]
    admin = ask(client, s["admin_main"], f"Evaluate whether Alpha Store needs SKU {s['sku']} and which store can "
                                         "transfer it")
    te = next(r for r in admin["answer"]["agent_results"] if r["agent"] == "replenishment")["data"][
        "transfer_evaluation"]
    assert te["options"] and all("details" in o for o in te["options"])  # admins see how the spare was calculated
    mine = ask(client, s["m"], f"Can another store transfer {s['sku']} to us?")
    te = next(r for r in mine["answer"]["agent_results"] if r["agent"] == "replenishment")["data"].get(
        "transfer_evaluation") or {}
    assert all("details" not in o for o in te.get("options", []))  # managers: transferable quantities only


def test_saved_runs_are_private_to_their_owner(client, manager_h, admin_h, login, store, unified):  # noqa: F811
    out = ask(client, manager_h)
    r = client.post(f"{API}/users", headers=admin_h, json={"username": "mgr2", "full_name": "M Two",
                                                       "password": "password123", "role": "manager",
                                                       "store_ids": [client.get(f"{API}/stores", headers=admin_h)
                                                                     .json()[0]["id"]]})
    assert r.status_code == 201, r.text
    other = login("mgr2")
    assert client.get(f"{API}/ai/runs/{out['id']}", headers=other).status_code == 404
    assert client.get(f"{API}/ai/runs/{out['id']}", headers=admin_h).status_code == 200
    assert [r["id"] for r in client.get(f"{API}/ai/runs", headers=other).json()] == []
