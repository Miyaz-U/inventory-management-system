"""The assistant's stock-transfer recommendations (Stage 1: options already calculated are stated in every answer;
Stage 2: `transfer_evaluation` for one SKU at the selected store or another store named in the question).

Reuses the multi-store scenario of test_replenishment_transfers: each store's history is a built one ending today,
so every figure is hand-calculated. MAIN sells 10 a day with 100 on hand → needs 250 (28-day window: 280 + 70 − 100).
Alpha sells 2 a day with 300 → spare min(300, 300 − 120 − 14) = 166. Beta has no history (never a source).
Transfers arrive today + 2 days (the configurable assumption). Fake models only; nothing is written."""

from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app.ai import replenishment_tools as R
from app.ai import tools as T
from app.ai.evidence import Evidence
from app.ai.graph import store_scope
from app.models import (
    AuditLog,
    PurchaseOrder,
    ReplenishmentPlan,
    StockMovement,
    StockTransfer,
    StockTransferItem,
    Store,
    User,
)
from app.services import replenishment as svc
from app.services.queries import as_utc, today_local
from tests.rp_builder import Builder
from tests.test_ai_replenishment import Responder
from tests.test_replenishment_transfers import built, scenario, stores  # noqa: F401 - fixtures
from tests.test_stores import h

API = "/api/v1"


@pytest.fixture
def s(scenario, retail):  # noqa: F811
    sku = retail["variants"][0]["sku"]
    # The built histories label the variant by their own SKU ("SKU-1"); answers and tool data show that label.
    label = scenario["by_store"][scenario["stores"]["MAIN"].id].build().variants[scenario["vid"]].sku
    return scenario | {"sku": sku, "label": label, "retail": retail, "main_name": scenario["stores"]["MAIN"].name,
                       "admin_main": h(scenario["admin"], scenario["stores"]["MAIN"].id)}


@pytest.fixture
def llm(client):
    def install(replies):
        model = Responder(replies=replies, calls=[])
        from app.api.ai import get_llm
        client.app.dependency_overrides[get_llm] = lambda: (model, "")
        return model
    yield install
    from app.api.ai import get_llm
    client.app.dependency_overrides.pop(get_llm, None)


def ask(client, headers, q):
    r = client.post(f"{API}/ai/ask", json={"question": q}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def repl(out):
    return next(r for r in out["answer"]["agent_results"] if r["agent"] == "replenishment")


def calls(out, tool):
    return [t for t in out["trace"] if t.get("tool") == tool]


def text(out):
    a = out["answer"]
    return " ".join([a["answer"], *a["findings"], *a["recommendations"]])


def alpha_needs(s, end=100):
    """Swap roles: Alpha needs stock (10 a day, `end` on hand), MAIN can spare 166 (2 a day, 300)."""
    st, vid, d0 = s["stores"], s["vid"], today_local()
    s["by_store"][st["ALP"].id] = built(st["ALP"].id, vid, 10, end, d0)
    s["by_store"][st["MAIN"].id] = built(st["MAIN"].id, vid, 2, 300, d0)


def records(db):
    return [db.scalar(select(func.count()).select_from(m)) for m in
            (StockTransfer, StockTransferItem, StockMovement, PurchaseOrder, ReplenishmentPlan, AuditLog)]


ARRIVAL = lambda: (today_local() + timedelta(days=2)).isoformat()  # noqa: E731
OPTION = "Alpha Store can transfer 166 (suggested 166; buy the remaining 84)"


# ---------------------------------------------------------------- Stage 1: options in every replenishment answer


def test_built_in_answer_states_the_calculated_transfer_option(client, s):
    out = ask(client, s["m"], "What should I restock for the next two weeks?")
    line = next(f for f in out["answer"]["findings"] if "transfer option" in f)
    assert line.startswith(f"{s['label']} transfer option (recommendation only): {OPTION}, arriving {ARRIVAL()}")
    assert "on time for the required date" in line and "assumed transfer time of 2 day(s)" in line
    opt = repl(out)["data"]["replenishment_recommendations"]["recommendations"][0]
    assert opt["transfer_status"] == "options" and "details" not in opt["transfer_options"][0]
    assert calls(out, "festival_outlook")  # not a transfer question: the usual plan


def test_no_eligible_donor_is_explained(client, s):
    st = s["stores"]
    s["by_store"][st["ALP"].id] = Builder(store_id=st["ALP"].id).variant(s["vid"])  # no history: no forecast
    out = ask(client, s["m"], "What should I restock for the next two weeks?")
    assert any(f.startswith(f"{s['label']}: no other store can spare stock") and "the calculated 250 is to be bought"
               in f for f in out["answer"]["findings"])


def test_model_text_with_the_calculated_transfer_figures_is_kept(client, s, llm):
    llm({"Retail Supervisor of a single": {"agents": ["replenishment"], "reason": "Restock"},
         "Inventory Intelligence Agent. You analyse stock": {"summary": "Stock is low.", "findings": []},
         "Sales Intelligence Agent. You analyse sales": {"summary": "Demand is steady.", "findings": []},
         "Stock Replenishment Agent": {"summary": f"Alpha Store can transfer 166 of {s['label']}; buy the remaining "
                                                  "84.", "findings": [], "recommendations": []},
         "Combine the specialists": {"answer": "Transfer first, then buy the rest.", "reasoning_summary": "Plan."}})
    out = ask(client, s["m"], "What should I restock for the next two weeks?")
    assert repl(out)["summary"].startswith("Alpha Store can transfer 166")
    assert {"step": "replenishment_agent", "plan": "deterministic", "summary": "llm"} in out["trace"]
    assert any(OPTION in f for f in out["answer"]["findings"])  # the calculated line is added either way


@pytest.mark.parametrize("bad", [
    "Beta Store can transfer 166 of {sku}.",  # not a donor
    "Alpha Store can transfer 84 of {sku}.",  # 84 is the quantity to buy, not a transfer quantity
])
def test_model_text_contradicting_the_transfer_options_is_replaced(client, s, llm, bad):
    llm({"Retail Supervisor of a single": {"agents": ["replenishment"], "reason": "Restock"},
         "Inventory Intelligence Agent. You analyse stock": {"summary": "Stock is low.", "findings": []},
         "Sales Intelligence Agent. You analyse sales": {"summary": "Demand is steady.", "findings": []},
         "Stock Replenishment Agent": {"summary": bad.format(sku=s["label"]), "findings": [], "recommendations": []},
         "Combine the specialists": {"answer": "See the plan.", "reasoning_summary": "Plan."}})
    out = ask(client, s["m"], "What should I restock for the next two weeks?")
    assert not repl(out)["summary"].startswith(bad.format(sku=s["label"])[:12])
    notes = out["answer"]["limitations"]
    assert any("contradicted the calculated evidence" in f for f in notes), notes
    assert any(OPTION in f for f in out["answer"]["findings"])


def test_evidence_rejects_unlisted_and_late_transfers_and_allows_negations():
    rr = {"recommendations": [{"sku": "TSH1-RED-M", "transfer_options": [
        {"store": "Alpha Store", "transferable_qty": "5", "suggested_qty": "5", "can_meet_date": False}]}],
        "_transfer_quantities_by_sku": ["TSH1-RED-M=5"], "_transfer_donors_by_sku": ["TSH1-RED-M=Alpha Store"],
        "_recommended_skus": ["TSH1-RED-M", "TSH1-BLU-L"], "_order_quantities_by_sku": ["TSH1-RED-M=9", "TSH1-BLU-L=4"],
        "_stores": ["Alpha Store", "Beta Store (simulated)"]}
    ev = Evidence.from_data({"replenishment_recommendations": rr})
    assert ev.check("Alpha Store can transfer 5 of TSH1-RED-M, arriving late.") == []
    assert ev.check("Alpha Store can transfer 5 of TSH1-RED-M, on time.")  # it arrives after the required date
    assert ev.check("Alpha Store can transfer 4 of TSH1-BLU-L.")  # TSH1-BLU-L has no transfer option
    assert ev.check("Alpha Store can transfer 7 of TSH1-RED-M.")  # not a calculated quantity
    assert ev.check("Beta Store can transfer 5 of TSH1-RED-M.")  # not its donor (bracketed text ignored)
    assert ev.check("No other store can transfer stock for TSH1-BLU-L.") == []


def _two_donors() -> Evidence:
    """SKU TSH1-RED-M needs 12 at MAIN: Alpha can transfer 7 (on time), Beta 5 (late). SKU TSH1-BLU-L: Alpha can transfer 3."""
    opt = lambda store, qty, on_time: {"store": store, "transferable_qty": qty, "suggested_qty": qty,  # noqa: E731
                                       "purchase_remaining_qty": "0", "can_meet_date": on_time}
    rr = {"store": {"name": "Main Store"}, "_stores": ["Main Store", "Alpha Store", "Beta Store", "Gamma Store"],
          "recommendations": [{"sku": "TSH1-RED-M", "transfer_options": [opt("Alpha Store", "7", True),
                                                                  opt("Beta Store", "5", False)]},
                              {"sku": "TSH1-BLU-L", "transfer_options": [opt("Alpha Store", "3", True)]}],
          "_transfer_quantities_by_sku": ["TSH1-RED-M=5", "TSH1-RED-M=7", "TSH1-BLU-L=3"],
          "_transfer_donors_by_sku": ["TSH1-RED-M=Alpha Store", "TSH1-RED-M=Beta Store", "TSH1-BLU-L=Alpha Store"],
          "_recommended_skus": ["TSH1-RED-M", "TSH1-BLU-L"], "_order_quantities_by_sku": ["TSH1-RED-M=12", "TSH1-BLU-L=3"]}
    return Evidence.from_data({"replenishment_recommendations": rr})


@pytest.mark.parametrize("claim,ok", [
    ("Alpha Store can transfer 7 of TSH1-RED-M, arriving on time.", True),  # 1. right donor, right quantity
    ("Beta Store can transfer 5 of TSH1-RED-M, arriving late.", True),
    ("Alpha Store can transfer 6 of TSH1-RED-M.", False),  # 2. right donor, wrong quantity
    ("Alpha Store can transfer 5 of TSH1-RED-M.", False),  # 3. 5 is Beta's quantity, not Alpha's
    ("Beta Store can transfer 7 of TSH1-RED-M.", False),  # 3. 7 is Alpha's quantity, not Beta's
    ("Gamma Store can transfer 7 of TSH1-RED-M.", False),  # not a donor at all
    ("Alpha Store can transfer 7 of TSH1-BLU-L.", False),  # 4. 7 is TSH1-RED-M's quantity; TSH1-BLU-L's is 3
    ("Alpha Store can transfer 3 of TSH1-GRN-S.", False),  # 4. TSH1-GRN-S has no transfer option
    ("Beta Store can transfer 5 of TSH1-RED-M, arriving on time.", False),  # 5. Beta's transfer is late
    ("Alpha Store can transfer 7 of TSH1-RED-M, arriving late.", False),  # 5. Alpha's transfer is on time
    # 6. several donors in one sentence: each quantity and timing belongs to the donor named before it
    ("TSH1-RED-M: Alpha Store can transfer 7, on time; Beta Store can transfer 5, after the required date (late).", True),
    ("TSH1-RED-M: Alpha Store can transfer 5, on time; Beta Store can transfer 7, late.", False),
    ("TSH1-RED-M: Alpha Store can transfer 7, late; Beta Store can transfer 5, on time.", False),
])
def test_evidence_checks_each_donor_with_its_own_quantity_and_timing(claim, ok):
    assert (_two_donors().check(claim) == []) is ok, _two_donors().check(claim)


def test_wrong_donor_quantity_from_a_model_falls_back_to_the_built_in_answer(client, s, llm):
    """Alpha can spare 166, Beta 133 (1 a day, 200): a model giving Alpha Beta's 133 is rejected."""
    st = s["stores"]
    s["by_store"][st["BET"].id] = built(st["BET"].id, s["vid"], 1, 200, today_local())
    llm({"Retail Supervisor of a single": {"agents": ["replenishment"], "reason": "Restock"},
         "Inventory Intelligence Agent. You analyse stock": {"summary": "Stock is low.", "findings": []},
         "Sales Intelligence Agent. You analyse sales": {"summary": "Demand is steady.", "findings": []},
         "Stock Replenishment Agent": {"summary": f"Alpha Store can transfer 133 of {s['label']}.", "findings": [],
                                       "recommendations": []},
         "Combine the specialists": {"answer": "See the plan.", "reasoning_summary": "Plan."}})
    out = ask(client, s["m"], "What should I restock for the next two weeks?")
    assert not repl(out)["summary"].startswith("Alpha Store can transfer 133")
    assert any("that donor's transfer quantities are 166" in n for n in out["answer"]["limitations"])
    assert any("Alpha Store can transfer 166" in f and "Beta Store can transfer 133" in f
               for f in out["answer"]["findings"])


# ---------------------------------------------------------------- Stage 2: transfer_evaluation


def test_named_store_is_evaluated_not_the_selected_one(client, db, s):
    """Admin at MAIN asks about Alpha. MAIN has no purchase line for the SKU (it is the donor); Alpha's shortage is
    250 and MAIN can spare 166."""
    alpha_needs(s)
    out = ask(client, s["admin_main"], f"Evaluate whether Alpha Store needs SKU {s['sku']} and identify a suitable "
                                       "donor store. Only recommend; do not create a transfer.")
    (call,) = calls(out, "transfer_evaluation")
    assert call["args"] == {"sku": s["sku"], "store": "ALP"} and call["status"] == "ok"
    assert not calls(out, "festival_outlook") and not calls(out, "latest_saved_plan")  # D1
    data = repl(out)["data"]
    assert data["replenishment_recommendations"]["total_recommendations"] == 0  # MAIN: no purchase line
    te = data["transfer_evaluation"]
    assert te["status"] == "shortage" and te["receiving_store"]["code"] == "ALP"
    assert te["receiving"]["recommended_qty"] == "250"
    (o,) = te["options"]
    assert (o["store"], o["transferable_qty"], o["suggested_qty"], o["purchase_remaining_qty"]) == (
        s["main_name"], "166", "166", "84")
    a = out["answer"]["answer"]
    assert a.startswith(f"Transfer evaluation for {s['label']} at Alpha Store (receiving store")
    assert f"{s['main_name']} can transfer 166 (suggested 166; buy the remaining 84), arriving {ARRIVAL()}" in a
    assert "Recommendation only: no transfer was created." in a
    assert f"The other figures in this answer are for the selected store, {s['main_name']}." in a
    inv = next(r for r in out["answer"]["agent_results"] if r["agent"] == "inventory")
    assert inv["summary"].startswith(f"Selected store ({s['main_name']}): ")  # D5


def test_admin_gets_donor_details_and_managers_do_not(client, s):
    admin = ask(client, s["admin_main"], f"Can another store transfer {s['sku']} to us?")
    te = repl(admin)["data"]["transfer_evaluation"]
    d = te["options"][0]["details"]
    assert (d["on_hand"], d["lookahead_demand"], d["safety_stock"]) == ("300", "120", "14")
    assert any(f.startswith("Admin detail, Alpha Store: on hand 300") for f in admin["answer"]["findings"])
    mgr = ask(client, s["m"], f"Can another store transfer {s['sku']} to us?")
    te = repl(mgr)["data"]["transfer_evaluation"]
    assert te["status"] == "shortage" and "details" not in te["options"][0]
    assert not any("Admin detail" in f for f in mgr["answer"]["findings"])
    assert OPTION in mgr["answer"]["answer"]


def test_manager_cannot_evaluate_a_store_they_cannot_access(client, db, s, monkeypatch):
    alpha_needs(s)
    out = ask(client, s["m"], f"Does Alpha Store need {s['sku']}? Which store can transfer it?")
    (call,) = calls(out, "transfer_evaluation")
    assert call["status"] == "denied" and "transfer_evaluation" not in repl(out)["data"]
    a = out["answer"]["answer"]
    assert a.startswith("You don't have access to Alpha Store, so it was not evaluated and no transfer is suggested.")
    assert "250" not in a  # none of Alpha's figures
    # Access is checked before anything is calculated, for the signed-in user, whatever store the call names.
    built_for = []
    monkeypatch.setattr(svc, "build_context", lambda *a, **k: built_for.append(k.get("store")) or 1 / 0)
    db.info |= {"ai_store_id": s["stores"]["MAIN"].id,
                "ai_user_id": db.scalar(select(User.id).where(User.username == "manager"))}
    with pytest.raises(T.ToolDenied):
        R.transfer_evaluation(db, R.TransferCheck(sku=s["sku"], store="ALP"))
    db.info.pop("ai_user_id")
    with pytest.raises(T.ToolDenied):  # no signed-in user: never another store
        R.transfer_evaluation(db, R.TransferCheck(sku=s["sku"], store="alp"))
    assert built_for == []


def test_unknown_or_inactive_store_is_never_replaced_by_the_selected_one(client, db, s):
    st = s["stores"]
    db.info |= {"ai_store_id": st["MAIN"].id, "ai_user_id": db.scalar(select(User.id).where(User.username == "admin"))}
    with pytest.raises(ValueError, match="not found"):
        R.transfer_evaluation(db, R.TransferCheck(sku=s["sku"], store="NOPE"))
    db.get(Store, st["BET"].id).is_active = False
    db.flush()
    with pytest.raises(ValueError, match="not active"):
        R.transfer_evaluation(db, R.TransferCheck(sku=s["sku"], store="BET"))


@pytest.mark.parametrize("case,expected", [
    ("covered", "no transfer is suggested: the calculation shows no purchase requirement (stock position 300"),
    ("no_history", "too little sales history for a forecast, so a shortage cannot be calculated"),
    ("no_donor", "No other store can spare it"),
])
def test_sku_without_a_shortage_or_donor_is_explained(client, s, case, expected):
    st, vid, d0 = s["stores"], s["vid"], today_local()
    if case == "covered":
        s["by_store"][st["MAIN"].id] = built(st["MAIN"].id, vid, 2, 300, d0)
    elif case == "no_history":
        s["by_store"][st["MAIN"].id] = Builder(store_id=st["MAIN"].id).variant(vid).stock(vid, d0 - timedelta(days=3),
                                                                                         40)
    else:
        s["by_store"][st["ALP"].id] = Builder(store_id=st["ALP"].id).variant(vid)
    out = ask(client, s["m"], f"Can another store transfer {s['sku']} to us?")
    te = repl(out)["data"]["transfer_evaluation"]
    assert te["options"] == []
    assert expected in out["answer"]["answer"]
    assert "can transfer" not in out["answer"]["answer"]


def test_single_store_has_no_donor(client, db, s):
    for c in ("ALP", "BET"):
        db.get(Store, s["stores"][c].id).is_active = False
    db.commit()
    out = ask(client, s["admin_main"], f"Can another store transfer {s['sku']} to us?")
    assert repl(out)["data"]["transfer_evaluation"]["no_option_reason"] == "single_store"
    assert "There is no other active store to transfer from" in out["answer"]["answer"]


def test_several_donors_keep_the_engine_ranking(client, s):
    """Beta: 1 a day, 200 on hand → spare min(200, 200 − 60 − 7) = 133. Neither covers 250: larger spare first."""
    st = s["stores"]
    s["by_store"][st["BET"].id] = built(st["BET"].id, s["vid"], 1, 200, today_local())
    out = ask(client, s["m"], f"Can another store transfer {s['sku']} to us?")
    opts = repl(out)["data"]["transfer_evaluation"]["options"]
    assert [(o["store"], o["transferable_qty"], o["purchase_remaining_qty"]) for o in opts] == [
        ("Alpha Store", "166", "84"), ("Beta Store", "133", "117")]
    assert "Beta Store can transfer 133 (suggested 133; buy the remaining 117)" in out["answer"]["answer"]


def test_approved_orders_and_transfers_are_counted(client, s):
    """Alpha: an approved order for 100 → spare min(300, 400 − 134) = 266, suggested 250 (all of MAIN's need).
    Then instead an approved, undispatched transfer of 40 from Alpha to MAIN: MAIN needs 210; Alpha's available
    260 → spare min(260, 260 − 134) = 126."""
    st, vid, d0 = s["stores"], s["vid"], today_local()
    sup = s["retail"]["suppliers"][0]["id"]
    approved = as_utc(svc.utcnow()) - timedelta(hours=1)
    b = built(st["ALP"].id, vid, 2, 300, d0)
    s["by_store"][st["ALP"].id] = b.supplier(sup, "Supplier").order(9001, sup, {vid: (100, 0)}, approved=approved)
    te = repl(ask(client, s["m"], f"Can another store transfer {s['sku']} to us?"))["data"]["transfer_evaluation"]
    assert [(o["transferable_qty"], o["suggested_qty"], o["purchase_remaining_qty"]) for o in te["options"]] == [
        ("266", "250", "0")]
    tr = {"tid": 9002, "frm": st["ALP"].id, "to": st["MAIN"].id, "items": {vid: 40}, "approved": approved}
    s["by_store"][st["ALP"].id] = built(st["ALP"].id, vid, 2, 300, d0).transfer(**tr)
    s["by_store"][st["MAIN"].id] = built(st["MAIN"].id, vid, 10, 100, d0).transfer(**tr)
    te = repl(ask(client, s["m"], f"Can another store transfer {s['sku']} to us?"))["data"]["transfer_evaluation"]
    assert te["receiving"]["recommended_qty"] == "210"
    assert [(o["transferable_qty"], o["suggested_qty"]) for o in te["options"]] == [("126", "126")]


def test_late_arrival_is_stated_as_late(client, s):
    """MAIN with 15 on hand selling 10 a day runs out tomorrow: a transfer arriving in 2 days is late."""
    s["by_store"][s["stores"]["MAIN"].id] = built(s["stores"]["MAIN"].id, s["vid"], 10, 15, today_local())
    out = ask(client, s["m"], f"Can another store transfer {s['sku']} to us?")
    (o,) = repl(out)["data"]["transfer_evaluation"]["options"]
    assert o["can_meet_date"] is False
    assert f"arriving {ARRIVAL()}, after the required date {o['required_arrival']} (late)" in out["answer"]["answer"]


def test_store_questions_without_a_sku_or_with_two_stores_ask_for_clarification(client, s):
    out = ask(client, s["admin_main"], "Does Alpha Store need any stock transferred?")
    assert not calls(out, "transfer_evaluation")
    assert out["answer"]["answer"].startswith("Name the SKU to evaluate for Alpha Store: a SKU is required")
    out = ask(client, s["admin_main"], f"Should Alpha Store or Beta Store get {s['sku']} by transfer?")
    assert not calls(out, "transfer_evaluation")
    assert out["answer"]["answer"].startswith("The question names Alpha Store, Beta Store, but which store gives and "
                                              "which receives is not clear: say which store should receive the stock")


def test_donor_named_after_from_and_other_questions_naming_a_store(client, s):
    out = ask(client, s["m"], f"Can stock of {s['sku']} be transferred from Alpha Store to MAIN?")
    (call,) = calls(out, "transfer_evaluation")
    assert call["args"] == {"sku": s["sku"]}  # MAIN receives; Alpha is the donor
    out = ask(client, s["m"], "What were the best sellers at Alpha Store this week?")
    assert "replenishment" not in out["answer"]["agents_used"]
    assert out["answer"]["answer"].startswith(f"This answer covers the selected store, {s['main_name']}, only: "
                                              "Alpha Store is named in the question but was not analysed")


def test_store_names_match_exactly_ignoring_bracketed_text(client, db, admin_h):
    r = client.post(f"{API}/stores", headers=admin_h, json={"code": "BR2", "name": "Branch Two (simulated)",
                                                            "invoice_prefix": "BR2"})
    assert r.status_code == 201, r.text
    main = db.scalar(select(Store.id).where(Store.code == "MAIN"))
    assert store_scope(db, "Does Branch Two need stock?", main)["named"]["code"] == "BR2"
    assert store_scope(db, "Does BR2 need stock?", main)["status"] == "named"
    fuzzy = store_scope(db, "Does branch 2 need stock? br2?", main)  # no fuzzy match: reported, not guessed
    assert (fuzzy["status"], fuzzy["named"], fuzzy["unknown"]) == ("unknown", None, ["branch 2"])


def test_named_store_with_a_model_routes_to_replenishment(client, s, llm):
    alpha_needs(s)
    llm({"Retail Supervisor of a single": {"agents": ["inventory"], "reason": "Stock question"},
         "Inventory Intelligence Agent. You analyse stock": {"summary": "Stock is fine.", "findings": []},
         "Sales Intelligence Agent. You analyse sales": {"summary": "Demand is steady.", "findings": []},
         "Stock Replenishment Agent": {"summary": f"{s['main_name']} can transfer 166 of {s['label']} to Alpha Store.",
                                       "findings": [], "recommendations": []},
         "Combine the specialists": {"answer": "Transfer 166 from the main store.", "reasoning_summary": "Plan."}})
    out = ask(client, s["admin_main"], f"Can a donor store transfer {s['sku']} to Alpha Store?")
    assert "replenishment" in out["answer"]["agents_used"]
    assert calls(out, "transfer_evaluation")[0]["args"] == {"sku": s["sku"], "store": "ALP"}
    assert out["answer"]["answer"].startswith(f"Transfer evaluation for {s['label']} at Alpha Store")


def test_without_a_model_the_same_figures_are_given(client, s, llm):
    llm({})  # every model call fails: the built-in answer is used throughout
    out = ask(client, s["m"], f"Can another store transfer {s['sku']} to us?")
    assert out["answer"]["answer"].startswith(f"Transfer evaluation for {s['label']} at {s['main_name']}")
    assert OPTION in out["answer"]["answer"]
    assert {"step": "finalize", "mode": "deterministic"} in out["trace"]


def test_transfer_questions_write_nothing(client, db, s):
    before = records(db)
    for headers, q in ((s["m"], f"Can another store transfer {s['sku']} to us?"),
                       (s["admin_main"], f"Does Alpha Store need {s['sku']}? Which store can transfer it?"),
                       (s["m"], f"Does Alpha Store need {s['sku']}? Which store can transfer it?"),
                       (s["m"], "What should I restock for the next two weeks?")):
        ask(client, headers, q)
    db.expire_all()
    assert records(db) == before  # transfers, transfer lines, movements, purchase orders, plans, audit entries


# ---------------------------------------------------------------- receiving store, donor store and unknown stores


@pytest.fixture
def scoped(db, stores):  # noqa: F811
    """MAIN (selected), Alpha, Beta, and an inactive Gamma; store_scope only reads them."""
    g = Store(code="GAM", name="Gamma Store", invoice_prefix="GAM", is_active=False)
    db.add(g)
    db.flush()
    return lambda q: store_scope(db, q, stores["MAIN"].id)


@pytest.mark.parametrize("q,status,receiving,donor", [
    # Issue 1: named, unknown, inactive and no store named
    ("Does Alpha Store need SKU1-RED-M?", "named", "ALP", None),
    ("Does Branch Three need SKU1-RED-M?", "unknown", None, None),
    ("Can Delta Store spare SKU1-RED-M for us?", "unknown", None, None),  # an unknown donor is not guessed either
    ("Does Gamma Store need SKU1-RED-M?", "inactive", "GAM", None),
    ("Can another store transfer SKU1-RED-M to our store?", "selected", None, None),
    ("What should I restock for the next two weeks?", "selected", None, None),
    # Issue 2: who gives and who receives
    ("Can stock of SKU1-RED-M be transferred from Alpha Store to us?", "selected", None, "ALP"),
    ("Transfer SKU1-RED-M to Alpha Store from MAIN.", "named", "ALP", "MAIN"),
    # only the donor named: the receiving store is asked for, never assumed
    ("Can Alpha Store transfer SKU1-RED-M?", "no_destination", None, "ALP"),
    ("Can stock of SKU1-RED-M come from Alpha Store?", "no_destination", None, "ALP"),
    ("Transfer SKU1-RED-M from Alpha Store.", "no_destination", None, "ALP"),
    ("Transfer SKU1-RED-M from Alpha Store to our store.", "selected", None, "ALP"),  # "our store" names it
    ("Transfer SKU1-RED-M from Alpha Store for us.", "selected", None, "ALP"),
    ("Evaluate whether Alpha Store needs SKU1-RED-M and identify a donor store.", "named", "ALP", None),
    ("Transfer SKU1-RED-M to Alpha Store.", "named", "ALP", None),  # only the receiving store
    ("Transfer SKU1-RED-M from Alpha Store to Beta Store.", "named", "BET", "ALP"),
    ("Transfer SKU1-RED-M between Alpha Store and Beta Store.", "ambiguous", None, None),  # direction unclear
    ("Transfer SKU1-RED-M from Alpha Store to Alpha Store.", "ambiguous", None, None),
    ("Should Alpha Store or Beta Store get SKU1-RED-M?", "ambiguous", None, None),
])
def test_store_scope_finds_the_receiving_and_donor_stores(scoped, q, status, receiving, donor):
    sc = scoped(q)
    assert sc["status"] == status, sc
    assert (sc["named"] or {}).get("code") == receiving, sc
    assert (sc["donor"] or {}).get("code") == donor, sc


def test_unknown_or_inactive_named_store_is_not_replaced_by_the_selected_one(client, db, s):
    for q, start in ((f"Does Branch Three need {s['sku']}? Which store can transfer it?",
                      'The question names a store that could not be identified ("Branch Three": no store has that '
                      "exact code or name), so no store was evaluated in its place and no transfer is suggested."),
                     (f"Can Delta Store transfer {s['sku']} to us?", 'The question names a store that could not be '
                                                                      'identified ("Delta Store"')):
        out = ask(client, s["admin_main"], q)
        assert not calls(out, "transfer_evaluation"), q
        assert out["answer"]["answer"].startswith(start), out["answer"]["answer"]
        assert "can transfer" not in out["answer"]["answer"]
    db.get(Store, s["stores"]["BET"].id).is_active = False
    db.commit()
    out = ask(client, s["admin_main"], f"Does Beta Store need {s['sku']}? Which store can transfer it?")
    assert not calls(out, "transfer_evaluation")
    assert out["answer"]["answer"].startswith("Beta Store is not active, so it was not evaluated")


def test_donor_named_with_from_us_evaluates_the_selected_store(client, s):
    out = ask(client, s["m"], f"Can stock of {s['sku']} be transferred from Alpha Store to us?")
    (call,) = calls(out, "transfer_evaluation")
    assert call["args"] == {"sku": s["sku"]}  # the selected store receives; Alpha is the donor
    a = out["answer"]["answer"]
    assert a.startswith(f"Transfer evaluation for {s['label']} at {s['main_name']}") and OPTION in a
    assert "The source named in the question, Alpha Store, is one of these options." in a


def test_named_donor_that_cannot_spare_is_said_so(client, s):
    out = ask(client, s["m"], f"Can Beta Store transfer {s['sku']} to us?")  # Beta has no history: not a donor
    assert calls(out, "transfer_evaluation")[0]["args"] == {"sku": s["sku"]}
    assert "The source named in the question, Beta Store, is not a calculated donor" in out["answer"]["answer"]


@pytest.mark.parametrize("q", ["Can Alpha Store transfer {sku}?", "Can stock of {sku} be transferred from Alpha Store?"])
def test_only_a_donor_named_asks_for_the_receiving_store(client, s, q):
    out = ask(client, s["m"], q.format(sku=s["sku"]))
    assert not calls(out, "transfer_evaluation")  # nothing evaluated, the selected store is not assumed
    a = out["answer"]["answer"]
    assert a.startswith("The question names Alpha Store as the source but not the store that should receive the "
                        'stock: say which store receives it (for example "from Alpha Store to us"')
    assert "can transfer" not in a and "Transfer evaluation" not in a


def test_receiving_store_named_after_to_with_donor_after_from(client, s):
    alpha_needs(s)
    out = ask(client, s["admin_main"], f"Transfer {s['sku']} to Alpha Store from MAIN?")
    (call,) = calls(out, "transfer_evaluation")
    assert call["args"] == {"sku": s["sku"], "store": "ALP"}
    a = out["answer"]["answer"]
    assert a.startswith(f"Transfer evaluation for {s['label']} at Alpha Store")
    assert f"The source named in the question, {s['main_name']}, is one of these options." in a


def test_ambiguous_direction_evaluates_nothing(client, s):
    out = ask(client, s["admin_main"], f"Transfer {s['sku']} between Alpha Store and Beta Store.")
    assert not calls(out, "transfer_evaluation")
    assert "which store gives and which receives is not clear" in out["answer"]["answer"]


# ---------------------------------------------------------------- several SKUs in one answer


def _two_skus() -> Evidence:
    """SHR100-WHI-M: Alpha can transfer 7 (on time), Beta 4 (late). KUR100-TEA-XL: Alpha 5 (late), Beta 9 (on time)."""
    opt = lambda store, qty, on_time: {"store": store, "transferable_qty": qty, "suggested_qty": qty,  # noqa: E731
                                       "purchase_remaining_qty": "0", "can_meet_date": on_time}
    rr = {"store": {"name": "Main Store"}, "_stores": ["Main Store", "Alpha Store", "Beta Store"],
          "recommendations": [
              {"sku": "SHR100-WHI-M", "transfer_options": [opt("Alpha Store", "7", True), opt("Beta Store", "4", False)]},
              {"sku": "KUR100-TEA-XL", "transfer_options": [opt("Alpha Store", "5", False), opt("Beta Store", "9", True)]}],
          "_transfer_quantities_by_sku": ["SHR100-WHI-M=7", "SHR100-WHI-M=4", "KUR100-TEA-XL=5", "KUR100-TEA-XL=9"],
          "_transfer_donors_by_sku": ["SHR100-WHI-M=Alpha Store", "SHR100-WHI-M=Beta Store",
                                      "KUR100-TEA-XL=Alpha Store", "KUR100-TEA-XL=Beta Store"],
          "_recommended_skus": ["SHR100-WHI-M", "KUR100-TEA-XL"],
          "_order_quantities_by_sku": ["SHR100-WHI-M=11", "KUR100-TEA-XL=14"]}
    return Evidence.from_data({"replenishment_recommendations": rr})


@pytest.mark.parametrize("claim,ok", [
    # 1. each SKU with its own quantity
    ("Alpha Store can transfer 7 units of SHR100-WHI-M.", True),
    ("Alpha Store can transfer 5 units of KUR100-TEA-XL.", True),
    # 2. one SKU's quantity claimed for the other
    ("Alpha Store can transfer 5 units of SHR100-WHI-M.", False),
    ("Alpha Store can transfer 7 units of KUR100-TEA-XL.", False),
    ("KUR100-TEA-XL: Alpha Store can transfer 7.", False),
    # 3. two donors, same SKU
    ("SHR100-WHI-M: Alpha Store can transfer 7; Beta Store can transfer 4.", True),
    ("SHR100-WHI-M: Alpha Store can transfer 4; Beta Store can transfer 7.", False),
    # 4. several donors across several SKUs
    ("Alpha Store can transfer 7 units of SHR100-WHI-M and Beta Store can transfer 9 units of KUR100-TEA-XL.", True),
    ("Alpha Store can transfer 7 units of SHR100-WHI-M and Beta Store can transfer 4 units of KUR100-TEA-XL.", False),
    ("Beta Store can transfer 5 units of KUR100-TEA-XL.", False),  # 5 is Alpha's quantity for that SKU
    # 5. on time / late tied to the SKU it is said for
    ("SHR100-WHI-M: Alpha Store can transfer 7, on time; KUR100-TEA-XL: Alpha Store can transfer 5, late.", True),
    ("SHR100-WHI-M: Alpha Store can transfer 7, late; KUR100-TEA-XL: Alpha Store can transfer 5, on time.", False),
    ("KUR100-TEA-XL: Alpha Store can transfer 5, on time.", False),  # Alpha's SHR100-WHI-M transfer is the on-time one
    ("Beta Store can transfer 9 units of KUR100-TEA-XL, arriving late.", False),
    # 6. a valid multi-SKU sentence, and one with the quantities swapped
    ("Alpha Store can transfer 7 units of SHR100-WHI-M and 5 units of KUR100-TEA-XL.", True),
    ("Alpha Store can transfer 5 units of SHR100-WHI-M and 7 units of KUR100-TEA-XL.", False),
    # ambiguous: one quantity for two SKUs, or no SKU while two SKUs have options
    ("Alpha Store can transfer 7 for SHR100-WHI-M and KUR100-TEA-XL.", False),
    ("Alpha Store can transfer 7.", False),
])
def test_evidence_ties_each_transfer_claim_to_its_own_sku(claim, ok):
    assert (_two_skus().check(claim) == []) is ok, _two_skus().check(claim)


def test_a_sku_named_in_an_earlier_sentence_carries_to_the_next():
    ev = _two_skus()
    assert ev.check("SHR100-WHI-M can come from another store. Alpha Store can transfer 7.") == []
    assert ev.check("KUR100-TEA-XL can come from another store. Alpha Store can transfer 7.")  # 7 is SHR100-WHI-M's


@pytest.fixture
def two_skus(s):
    """A second variant: MAIN sells 10 a day with 150 on hand (needs 200); Alpha sells 1 a day with 200 (spare
    200 − 60 − 7 = 133). The first variant stays as before: Alpha can transfer 166."""
    v2 = s["retail"]["variants"][1]["id"]
    d0, n = today_local(), 120
    start = d0 - timedelta(days=n)
    for code, rate, end in (("MAIN", 10, 150), ("ALP", 1, 200)):
        b = s["by_store"][s["stores"][code].id].variant(v2)
        b.stock(v2, start - timedelta(days=1), n * rate + end, hour=6)
        b.daily(v2, start, n, rate)
    s["by_store"][s["stores"]["BET"].id].variant(v2)  # every store's history lists every variant; Beta has no sales
    hist = s["by_store"][s["stores"]["MAIN"].id].build()
    return s | {"label2": hist.variants[v2].sku}


def _model_says(llm, text):
    llm({"Retail Supervisor of a single": {"agents": ["replenishment"], "reason": "Restock"},
         "Inventory Intelligence Agent. You analyse stock": {"summary": "Stock is low.", "findings": []},
         "Sales Intelligence Agent. You analyse sales": {"summary": "Demand is steady.", "findings": []},
         "Stock Replenishment Agent": {"summary": text, "findings": [], "recommendations": []},
         "Combine the specialists": {"answer": "See the plan.", "reasoning_summary": "Plan."}})


def test_multi_sku_model_answer_is_kept_when_each_quantity_matches_its_sku(client, s, two_skus, llm):
    t = two_skus
    out = ask(client, t["m"], "What should I restock for the next two weeks?")  # built-in answer first
    lines = out["answer"]["findings"]
    assert any(f.startswith(f"{t['label']} transfer option") and "Alpha Store can transfer 166" in f for f in lines)
    assert any(f.startswith(f"{t['label2']} transfer option") and "Alpha Store can transfer 133" in f for f in lines)
    text = f"Alpha Store can transfer 166 units of {t['label']} and 133 units of {t['label2']}."
    _model_says(llm, text)
    out = ask(client, t["m"], "What should I restock for the next two weeks?")
    assert repl(out)["summary"] == text
    assert not any("transfer" in n for n in out["answer"]["limitations"])


def test_multi_sku_model_answer_with_swapped_quantities_falls_back(client, s, two_skus, llm):
    t = two_skus
    _model_says(llm, f"Alpha Store can transfer 133 units of {t['label']} and 166 units of {t['label2']}.")
    out = ask(client, t["m"], "What should I restock for the next two weeks?")
    assert "can transfer 133 units" not in repl(out)["summary"]  # the built-in answer replaces the model's
    notes = " ".join(out["answer"]["limitations"])
    assert f"a transfer of 133 is stated for {t['label']}, but that donor's transfer quantities are 166" in notes
    assert any(f.startswith(f"{t['label']} transfer option") and "Alpha Store can transfer 166" in f
               for f in out["answer"]["findings"])


# ---------------------------------------------------------------- negated clauses do not hide positive claims


@pytest.mark.parametrize("claim,ok", [
    # a purely negative statement is not a claim
    ("No other store can transfer SHR100-WHI-M.", True),
    ("Beta Store cannot transfer 999 units of SHR100-WHI-M.", True),
    # a negative claim, then an invalid or a valid positive one (the reported example)
    ("Alpha Store cannot transfer 7 units of SHR100-WHI-M, but Beta Store can transfer 999 units of KUR100-TEA-XL.",
     False),
    ("Alpha Store cannot transfer 7 units of SHR100-WHI-M, but Beta Store can transfer 9 units of KUR100-TEA-XL.",
     True),
    ("Alpha Store can transfer 999 units of SHR100-WHI-M, so no purchase is needed.", False),  # "no" elsewhere
    ("Alpha Store can transfer 7 units of SHR100-WHI-M, so no purchase is needed.", True),
    # several SKUs, positive and negative claims mixed
    ("Beta Store will not transfer KUR100-TEA-XL, but Alpha Store can transfer 7 units of SHR100-WHI-M and "
     "5 units of KUR100-TEA-XL.", True),
    ("Beta Store will not transfer KUR100-TEA-XL, but Alpha Store can transfer 5 units of SHR100-WHI-M and "
     "7 units of KUR100-TEA-XL.", False),
    ("Alpha Store can transfer 7 units of SHR100-WHI-M, while Alpha Store cannot transfer 999 units of "
     "KUR100-TEA-XL.", True),
    # a negated store is not a claimed donor; a positive donor still has to be one
    ("Gamma Store cannot transfer SHR100-WHI-M, but Alpha Store can transfer 7 units of SHR100-WHI-M.", True),
    # negative timing statement beside a separate positive timing claim
    ("SHR100-WHI-M: Beta Store's transfer will not arrive on time, but Alpha Store can transfer 7, on time.", True),
    ("SHR100-WHI-M: Alpha Store's transfer is not late, but Beta Store can transfer 4, on time.", False),  # Beta: late
    ("KUR100-TEA-XL: Beta Store's transfer is not late, but Alpha Store can transfer 5, arriving late.", True),
])
def test_negated_clause_is_skipped_but_positive_claims_are_checked(claim, ok):
    assert (_two_skus().check(claim) == []) is ok, _two_skus().check(claim)


def test_model_hiding_a_wrong_quantity_behind_a_negation_falls_back(client, s, two_skus, llm):
    t = two_skus
    # 166 is a real figure (the first SKU's), so only the transfer check, not the figure check, can catch it
    _model_says(llm, f"Beta Store cannot transfer {t['label']}, but Alpha Store can transfer 166 units of "
                     f"{t['label2']}.")
    out = ask(client, t["m"], "What should I restock for the next two weeks?")
    assert "166 units" not in repl(out)["summary"]  # the built-in answer replaces the model's
    notes = " ".join(out["answer"]["limitations"])
    assert f"a transfer of 166 is stated for {t['label2']}, but that donor's transfer quantities are 133" in notes
    text = f"Beta Store cannot transfer {t['label']}, but Alpha Store can transfer 133 units of {t['label2']}."
    _model_says(llm, text)
    assert repl(ask(client, t["m"], "What should I restock for the next two weeks?"))["summary"] == text


@pytest.mark.parametrize("joiner", [", or", " or", " yet", " so", " although", " unless", " otherwise", " instead",
                                    " because", " since", " whereas", " while", ", but", " but", " and"])
def test_any_conjunction_ends_the_negated_clause(joiner):
    """The negative Alpha claim is ignored whatever joins it to the Beta claim; the Beta claim is still checked
    (KUR100-TEA-XL: Beta can transfer 9, so 166 is wrong)."""
    neg = "Alpha Store cannot transfer 7 units of SHR100-WHI-M"
    assert _two_skus().check(f"{neg}{joiner} Beta Store can transfer 166 units of KUR100-TEA-XL.")
    assert _two_skus().check(f"{neg}{joiner} Beta Store can transfer 9 units of KUR100-TEA-XL.") == []


@pytest.mark.parametrize("claim,ok", [
    # "or": the reported example, without and with its comma
    ("Alpha Store cannot transfer 7 units of SHR100-WHI-M or Beta Store can transfer 166 units of KUR100-TEA-XL.",
     False),
    ("Alpha Store cannot transfer 7 units of SHR100-WHI-M, or Beta Store can transfer 166 units of KUR100-TEA-XL.",
     False),
    ("Alpha Store cannot transfer 7 units of SHR100-WHI-M or Beta Store can transfer 9 units of KUR100-TEA-XL.", True),
    # several SKUs, negative and positive claims mixed with "or"
    ("Beta Store cannot transfer SHR100-WHI-M or KUR100-TEA-XL, or Alpha Store can transfer 7 units of SHR100-WHI-M "
     "and 5 units of KUR100-TEA-XL.", True),
    ("Beta Store cannot transfer SHR100-WHI-M or KUR100-TEA-XL, or Alpha Store can transfer 5 units of SHR100-WHI-M "
     "and 7 units of KUR100-TEA-XL.", False),
    # "nor" and "neither" are negations: the clause after "nor" is not a claim
    ("Alpha Store cannot transfer 7 units of SHR100-WHI-M, nor can Beta Store transfer 166 units of KUR100-TEA-XL.",
     True),
    ("Neither Alpha Store nor Beta Store can transfer 166 units of KUR100-TEA-XL.", True),
    # one SKU's quantity for a list of SKUs joined by "or" is still ambiguous
    ("Alpha Store can transfer 7 for SHR100-WHI-M or KUR100-TEA-XL.", False),
])
def test_or_and_nor_clauses(claim, ok):
    assert (_two_skus().check(claim) == []) is ok, _two_skus().check(claim)


def test_model_hiding_a_wrong_quantity_behind_or_falls_back(client, s, two_skus, llm):
    t = two_skus
    _model_says(llm, f"Beta Store cannot transfer {t['label']} or Alpha Store can transfer 166 units of "
                     f"{t['label2']}.")
    out = ask(client, t["m"], "What should I restock for the next two weeks?")
    assert "166 units" not in repl(out)["summary"]  # the built-in answer replaces the model's
    notes = " ".join(out["answer"]["limitations"])
    assert f"a transfer of 166 is stated for {t['label2']}, but that donor's transfer quantities are 133" in notes
    text = f"Beta Store cannot transfer {t['label']} or Alpha Store can transfer 133 units of {t['label2']}."
    _model_says(llm, text)
    assert repl(ask(client, t["m"], "What should I restock for the next two weeks?"))["summary"] == text
