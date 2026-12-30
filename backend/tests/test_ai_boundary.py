"""AI data boundary (F1), forecast-accuracy store scope (F2) and the read-only session guard.

F1: internal evidence sets (keys starting with "_", e.g. `_skus`, `_stores`) are used by the checks inside the graph
only. They are never returned by /ai/ask, saved in `ai_runs` or returned by /ai/runs/{id} (also for runs saved
before this fix), and a manager never sees the name of an inactive store they cannot access.
F2: `forecast_accuracy` backtests the run's selected store (from /ai/ask), never the first store or a tool argument.
Reuses the multi-store scenario of test_ai_transfers (built histories, fake models only)."""

import json

import pytest
from sqlalchemy import func, select, text, update

from app.ai import replenishment_tools as R
from app.ai import tools as T
from app.models import AIRun, ProductVariant, SpikeDayClassification, Store, User
from app.services import replenishment as svc
from tests.test_ai_transfers import API, alpha_needs, ask, calls, records, repl, s  # noqa: F401 - fixtures
from tests.test_replenishment_transfers import built, scenario, stores  # noqa: F401 - fixtures
from tests.test_stores import h


def internal_keys(obj, path="") -> list[str]:
    """Every key starting with "_" anywhere in a JSON value."""
    if isinstance(obj, dict):
        return [p for k, v in obj.items() for p in ([f"{path}.{k}"] if str(k).startswith("_") else [])
                + internal_keys(v, f"{path}.{k}")]
    if isinstance(obj, list):
        return [p for i, v in enumerate(obj) for p in internal_keys(v, f"{path}[{i}]")]
    return []


@pytest.fixture
def gamma(db):
    """An inactive store that the manager (MAIN only) cannot access."""
    g = Store(code="GAM", name="Gamma Store", invoice_prefix="GAM", is_active=False)
    db.add(g)
    db.commit()
    return g


QUESTIONS = ("What should I restock for the next two weeks? Which items are low stock or dead stock?",
             "Which store can transfer {sku} to us?", "How accurate is the replenishment forecast?")


# ---------------------------------------------------------------- F1: internal keys never leave the graph


@pytest.mark.parametrize("q", QUESTIONS)
def test_internal_keys_are_not_returned_saved_or_served(client, db, s, gamma, q):  # noqa: F811
    out = ask(client, s["m"], q.format(sku=s["sku"]))
    assert internal_keys(out) == []
    run = db.get(AIRun, out["id"])
    db.refresh(run)
    assert internal_keys(run.response) == [] and internal_keys(run.trace) == []
    detail = client.get(f"{API}/ai/runs/{out['id']}", headers=s["m"])
    assert detail.status_code == 200 and internal_keys(detail.json()) == []
    listing = client.get(f"{API}/ai/runs", headers=s["m"])
    assert listing.status_code == 200 and internal_keys(listing.json()) == []
    # No store name the manager may not see: Gamma is inactive and not theirs (it was in `_stores` before).
    assert "Gamma Store" not in json.dumps(out) + json.dumps(detail.json())


def test_legitimate_supporting_data_is_still_returned(client, s):  # noqa: F811
    out = ask(client, s["m"], QUESTIONS[0])
    data = repl(out)["data"]
    rr = data["replenishment_recommendations"]
    assert rr["total_recommendations"] == 1 and rr["recommendations"][0]["transfer_options"]
    assert rr["recommendations"][0]["transfer_options"][0]["store"] == "Alpha Store"  # a donor (decision A)
    inv = next(r for r in out["answer"]["agent_results"] if r["agent"] == "inventory")["data"]
    assert {"stock_summary", "low_stock_items", "inventory_position"} <= set(inv)
    assert "items" in inv["low_stock_items"] and "total_low" in inv["low_stock_items"]


def test_the_checks_inside_the_graph_still_use_the_internal_sets(client, s, monkeypatch):  # noqa: F811
    """The model claims an order the calculation does not make: still rejected (it needs `_order_quantities_by_sku`
    and `_recommended_skus`, which are only inside the graph now)."""
    from app.api.ai import get_llm
    from tests.test_ai_replenishment import Responder
    reply = {"summary": f"Order 999 units of {s['label']}.", "findings": [], "recommendations": []}
    model = Responder(replies={"Route": {"agents": ["replenishment"], "reason": "r"}, "AgentSummary": reply,
                               "FinalAnswer": {"answer": f"Order 999 units of {s['label']}.",
                                               "reasoning_summary": "r"}}, calls=[])
    client.app.dependency_overrides[get_llm] = lambda: (model, "")
    try:
        out = ask(client, s["m"], QUESTIONS[0])
    finally:
        client.app.dependency_overrides.pop(get_llm, None)
    assert out["mode"] == "fallback" and "999" not in out["answer"]["answer"]
    assert internal_keys(out) == []


def test_runs_saved_before_the_fix_are_cleaned_when_served(client, db, s):  # noqa: F811
    out = ask(client, s["m"], QUESTIONS[0])
    run = db.get(AIRun, out["id"])
    resp = json.loads(json.dumps(run.response))
    resp["agent_results"][0]["data"]["replenishment_recommendations"] = {"_stores": ["Gamma Store"], "kept": 1}
    db.execute(update(AIRun).where(AIRun.id == run.id).values(
        response=resp, trace=run.trace + [{"step": "x", "_skus": ["A"]}]))
    db.commit()
    body = client.get(f"{API}/ai/runs/{run.id}", headers=s["m"]).json()
    assert internal_keys(body) == [] and "Gamma Store" not in json.dumps(body)
    assert body["answer"]["agent_results"][0]["data"]["replenishment_recommendations"] == {"kept": 1}


def test_manager_never_gets_an_inactive_inaccessible_store_name(client, db, s, gamma):  # noqa: F811
    out = ask(client, s["m"], f"Does GAM need {s['sku']}? Which store can transfer it?")
    (call,) = calls(out, "transfer_evaluation")
    assert call["status"] == "denied"  # the tool's own access check still runs
    assert out["answer"]["answer"].startswith("You don't have access to GAM, so it was not evaluated")
    assert "Gamma Store" not in json.dumps(out) and "not active" not in out["answer"]["answer"]
    # the tool itself names it only as asked
    db.info |= {"ai_store_id": s["stores"]["MAIN"].id,
                "ai_user_id": db.scalar(select(User.id).where(User.username == "manager"))}
    with pytest.raises(T.ToolDenied, match="access to GAM,"):
        R.transfer_evaluation(db, R.TransferCheck(sku=s["sku"], store="GAM"))


def test_admin_still_sees_the_inactive_store_and_managers_see_active_names(client, s, gamma):  # noqa: F811
    out = ask(client, s["admin_main"], f"Does GAM need {s['sku']}? Which store can transfer it?")
    assert out["answer"]["answer"].startswith("Gamma Store is not active, so it was not evaluated")
    assert calls(out, "transfer_evaluation") == []
    # An active store the manager cannot access is still named (unchanged behaviour, decision A / D3).
    alpha_needs(s)
    out = ask(client, s["m"], f"Does Alpha Store need {s['sku']}? Which store can transfer it?")
    assert out["answer"]["answer"].startswith("You don't have access to Alpha Store, so it was not evaluated")


# ---------------------------------------------------------------- F2: forecast accuracy is the selected store's


def _accuracy(db, store_id: int, args: dict | None = None) -> dict:
    db.info |= {"ai_store_id": store_id}
    db.info.pop("ai_run", None)
    return T.run_tool(T.read_only_session(db), "replenishment", "forecast_accuracy", args or {})


def test_forecast_accuracy_uses_the_selected_store(db, s):  # noqa: F811
    st = s["stores"]
    main, beta = _accuracy(db, st["MAIN"].id), _accuracy(db, st["BET"].id)
    assert main["store"]["code"] == "MAIN" and beta["store"]["code"] == "BET"
    direct = {c: svc.backtest(db, now=svc.utcnow(), max_origins=4, persist=False, store=st[c]) for c in ("MAIN", "BET")}
    assert main["status"] == direct["MAIN"]["status"] and main["origins"] == direct["MAIN"]["origins"]
    assert beta["status"] == direct["BET"]["status"] and beta["origins"] == direct["BET"]["origins"]
    # MAIN has 120 days of sales, Beta none: before the fix Beta got MAIN's (the first store's) backtest.
    assert main["origins"] and not beta["origins"] and (main["status"], main["origins"]) != (beta["status"],
                                                                                            beta["origins"])


def test_tool_arguments_cannot_choose_another_store(client, db, s):  # noqa: F811
    st = s["stores"]
    beta = _accuracy(db, st["BET"].id)
    forged = _accuracy(db, st["BET"].id, {"store": "MAIN", "store_id": st["MAIN"].id})  # ignored: no such argument
    assert forged == beta and forged["store"]["code"] == "BET"
    # A manager cannot select another store for the assistant at all (store access is checked by /ai/ask).
    r = client.post(f"{API}/ai/ask", json={"question": QUESTIONS[2]}, headers=h(s["m"], st["ALP"].id))
    assert r.status_code == 403
    out = ask(client, s["m"], QUESTIONS[2])
    (call,) = calls(out, "forecast_accuracy")
    assert call["status"] == "ok" and repl(out)["data"]["forecast_accuracy"]["store"]["code"] == "MAIN"
    admin = ask(client, s["admin_main"], QUESTIONS[2])  # admin: the store they selected, as before
    assert repl(admin)["data"]["forecast_accuracy"]["store"]["code"] == "MAIN"
    admin_beta = client.post(f"{API}/ai/ask", json={"question": QUESTIONS[2]}, headers=h(s["admin"], st["BET"].id))
    assert admin_beta.status_code == 200
    assert repl(admin_beta.json())["data"]["forecast_accuracy"]["store"]["code"] == "BET"


def test_forecast_accuracy_saves_nothing(client, db, s):  # noqa: F811
    before = records(db) + [db.scalar(select(func.count()).select_from(SpikeDayClassification))]
    ask(client, s["m"], QUESTIONS[2])
    _accuracy(db, s["stores"]["ALP"].id)
    db.rollback()
    assert records(db) + [db.scalar(select(func.count()).select_from(SpikeDayClassification))] == before


# ---------------------------------------------------------------- read-only session guard


@pytest.mark.parametrize("stmt", [
    lambda: update(ProductVariant).values(reorder_level=999),
    lambda: text("UPDATE product_variants SET reorder_level = 999"),
    lambda: text("DELETE FROM ai_runs"),
])
def test_core_and_raw_sql_writes_are_refused(db, retail, stmt):
    ro = T.read_only_session(db)
    with pytest.raises(T.ReadOnlyViolation):
        ro.execute(stmt())
    ro.rollback()
    ro.info["read_only"] = False
    assert db.scalar(select(func.max(ProductVariant.reorder_level))) != 999


def test_selects_still_work_and_commit_is_refused(db, retail):
    ro = T.read_only_session(db)
    assert ro.scalar(select(func.count()).select_from(ProductVariant)) == 4
    with pytest.raises(T.ReadOnlyViolation):  # raw SQL is refused whatever it says (no AI code uses it)
        ro.execute(text("SELECT 1"))
    with pytest.raises(T.ReadOnlyViolation):
        ro.commit()
    ro.rollback()
    ro.info["read_only"] = False
