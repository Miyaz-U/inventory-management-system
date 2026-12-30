"""Final answers and agent explanations must agree with the backend calculations (the authoritative source):
zero recommendations, low stock vs no order, missing forecast rates, duplicate findings and model text with
quantities or classifications the calculations do not support. Fake models only (no network, no cost)."""

import json

import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from sqlalchemy import func, select

from app.ai.evidence import Evidence, calculation_statement, dedupe, public
from app.ai.llm import make_llm
from app.api.ai import get_llm
from app.core.config import Settings
from app.models import AuditLog, ProductVariant, PurchaseOrder, ReplenishmentPlan, Sale, StockMovement
from app.seed import seed_demo

API = "/api/v1"
Q = "What should I restock for the next two weeks?"
LOW, HIGH = "SCF1-RED-FREE", "SCF1-BLU-FREE"


class Scripted(BaseChatModel):
    """Answers by prompt type; `replies[key]` may be a dict, a string or a function of the messages."""
    replies: dict
    calls: list = []

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        system = messages[0].content
        self.calls.append(system[:50])
        for key, reply in self.replies.items():
            if key in system:
                reply = reply(messages) if callable(reply) else reply
                text = reply if isinstance(reply, str) else json.dumps(reply)
                return ChatResult(generations=[ChatGeneration(message=AIMessage(
                    content=text, usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}))])
        raise RuntimeError(f"unexpected prompt: {system[:60]}")

    @property
    def _llm_type(self) -> str:
        return "scripted"


OK_SUMMARY = {"summary": "Summary of the tool data.", "findings": [], "recommendations": []}
ROUTE = {"Retail Supervisor of a single": {"agents": ["replenishment"], "reason": "Restocking question"}}


def model(final, **agents):
    """Supervisor routes to replenishment; agent summaries default to a neutral text; `final` is the answer."""
    replies = dict(ROUTE)
    for key, name in (("inventory", "Inventory Intelligence Agent"), ("sales", "Sales Intelligence Agent"),
                      ("replenishment", "Stock Replenishment Agent")):
        replies[name] = agents.get(key, OK_SUMMARY)
    replies["Combine the specialists"] = final
    return Scripted(replies=replies, calls=[])


@pytest.fixture
def use(client):
    def install(m):
        client.app.dependency_overrides[get_llm] = lambda: (m, "")
        return m
    yield install
    client.app.dependency_overrides.pop(get_llm, None)


def ask(client, h, q=Q):
    r = client.post(f"{API}/ai/ask", json={"question": q}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def agent(d, name):
    return next(r for r in d["answer"]["agent_results"] if r["agent"] == name)


def shown_text(d) -> str:
    a = d["answer"]
    return json.dumps([a["answer"], a["findings"], a["recommendations"], a["reasoning_summary"],
                       [[r["summary"], r["findings"], r["recommendations"]] for r in a["agent_results"]]])


def counts(db):
    db.expire_all()
    return tuple(db.scalar(select(func.count()).select_from(m)) for m in (
        ReplenishmentPlan, PurchaseOrder, AuditLog, StockMovement, Sale)) + (
        tuple(db.scalars(select(ProductVariant.stock_qty).order_by(ProductVariant.id))),)


@pytest.fixture
def new_store(client, manager_h):
    """A store with no sales history: one variant below its reorder level (2 < 5), one well stocked (25)."""
    c = client.post(f"{API}/categories", json={"name": "Scarves"}, headers=manager_h).json()
    p = client.post(f"{API}/products", headers=manager_h, json={
        "style_code": "SCF1", "name": "Silk Scarf", "mrp": "500", "selling_price": "450", "category_id": c["id"]}).json()
    vs = client.post(f"{API}/products/{p['id']}/variants", headers=manager_h,
                     json={"sizes": ["Free"], "colors": ["Red", "Blue"], "reorder_level": "5"}).json()
    for v in vs:
        qty = "2" if v["sku"] == LOW else "25"
        assert client.post(f"{API}/inventory/stock-in", headers=manager_h,
                           json={"variant_id": v["id"], "quantity": qty, "unit_cost": "200"}).status_code == 200
    return {v["sku"]: v["id"] for v in vs}


# ---------- zero recommendations, low stock without an order, missing forecast rates ----------


def test_zero_recommendations_are_stated_and_low_stock_is_explained(client, manager_h, new_store):
    d = ask(client, manager_h)
    assert d["mode"] == "deterministic"
    rr = agent(d, "replenishment")["data"]["replenishment_recommendations"]
    assert rr["total_recommendations"] == 0 and rr["no_forecast"] == 2
    a = d["answer"]
    assert a["answer"].startswith("Calculated result: the replenishment calculation currently recommends no orders "
                                  "(0 of 2 variants analysed")
    assert "too little sales history" in a["answer"] and "not treated as zero demand" in a["answer"]
    # Low stock is a configured threshold; the calculation explains why it recommends no order for it.
    low = agent(d, "inventory")["data"]["low_stock_items"]
    assert [i["sku"] for i in low["items"]] == [LOW] and low["total_low"] == 1
    assert rr["low_stock_not_recommended"] == [{
        "sku": LOW, "item": rr["low_stock_not_recommended"][0]["item"], "on_hand": "2", "reorder_level": "5",
        "incoming": "0", "reason": "insufficient sales history: no forecast, so no quantity is calculated"}]
    assert any(f.startswith("1 variant(s) are below their reorder level but the calculation recommends no "
                            f"order: {LOW} (2 on hand, reorder level 5") for f in a["findings"])
    # No ordering advice anywhere in the answer when the calculation recommends nothing.
    assert not any("order" in r.lower() and "replenishment page" not in r.lower() for r in a["recommendations"])
    assert Evidence.from_data(*[r["data"] for r in a["agent_results"]]).check(
        a["answer"], *a["findings"], *a["recommendations"]) == []


def test_missing_forecast_rates_are_unknown_not_zero_or_falling(client, manager_h, new_store):
    d = ask(client, manager_h)
    ds = agent(d, "sales")["data"]["demand_signals"]
    assert ds["insufficient_history_total"] == 2 and ds["falling_demand_total"] == 0
    for v in ds["variants"]:
        assert v["units_per_day"] is None and v["recent_rate"] is None and v["long_rate"] is None
        assert v["forecast_status"] == "insufficient sales history (no rate; not zero)"
        assert v["falling_demand"] is False
    sales = agent(d, "sales")
    assert all("not enough sales history" in f for f in sales["findings"] if f.startswith("SCF1"))
    assert "0 a day" not in shown_text(d) and "about 0" not in shown_text(d)


def test_model_quantity_is_rejected_when_the_calculation_recommends_no_orders(client, manager_h, new_store, use, db):
    before = counts(db)
    # 999 appears nowhere in the data: rejected by the figure check.
    use(model({"answer": f"Restock 999 units of {LOW} now.", "reasoning_summary": "It is low."}))
    d = ask(client, manager_h)
    assert d["mode"] == "fallback" and "Restock 999 units" not in shown_text(d)
    assert any("final answer used figures that are not in the results (999)" in x for x in d["answer"]["limitations"])
    # 25 is a real figure (on hand of another variant) but not a calculated order quantity: rejected by evidence.
    use(model({"answer": f"Restock 25 units of {LOW} now.", "reasoning_summary": "It is low."}))
    d = ask(client, manager_h)
    assert d["mode"] == "fallback" and "Restock 25 units" not in shown_text(d)
    assert any("final answer contradicted the calculated evidence" in x for x in d["answer"]["limitations"])
    # The calculated explanation of low stock without an order is shown even though the model wrote the
    # replenishment summary.
    assert next(t for t in d["trace"] if t.get("step") == "replenishment_agent" and "summary" in t)["summary"] == "llm"
    assert any(f.startswith("1 variant(s) are below their reorder level but the calculation recommends no "
                            f"order: {LOW}") for f in d["answer"]["findings"])
    assert d["answer"]["answer"].startswith("Calculated result: the replenishment calculation currently recommends "
                                            "no orders")
    assert counts(db) == before  # nothing written by the agents


def test_generic_restock_advice_is_rejected_when_nothing_is_recommended(client, manager_h, new_store, use):
    use(model({"answer": "Restock the low items before the weekend.", "reasoning_summary": "Advice."}))
    d = ask(client, manager_h)
    assert d["mode"] == "fallback" and "Restock the low items" not in d["answer"]["answer"]
    assert any("recommends no orders" in x for x in d["answer"]["limitations"])


def test_a_correct_model_answer_is_kept_with_the_calculated_result_first(client, manager_h, new_store, use):
    use(model({"answer": f"No order is recommended now; {LOW} is low stock but has no sales history yet.",
               "reasoning_summary": "From the calculation."}))
    d = ask(client, manager_h)
    assert d["mode"] == "llm", d["answer"]["limitations"]
    assert d["answer"]["answer"] == (
        calculation_statement(agent(d, "replenishment")["data"]["replenishment_recommendations"])
        + f" No order is recommended now; {LOW} is low stock but has no sales history yet.")


# ---------- conflicting inventory and replenishment evidence ----------


def test_inventory_model_cannot_call_a_well_stocked_variant_low(client, manager_h, new_store, use):
    use(model({"answer": "See the details below.", "reasoning_summary": "x"},
              inventory={"summary": f"{HIGH} is low stock.", "findings": [f"{HIGH} has 25 units on hand."],
                         "recommendations": []}))
    d = ask(client, manager_h)
    inv = agent(d, "inventory")
    assert f"{HIGH} is low stock" not in shown_text(d)
    assert any("inventory agent summary contradicted the calculated evidence" in x
               and f"'{HIGH}' is described as low stock" in x for x in d["answer"]["limitations"])
    assert next(t for t in d["trace"] if t.get("step") == "inventory_agent" and "summary" in t)["summary"] == \
        "deterministic"
    assert inv["key_figures"]["Low-stock variants"] == "1"


def test_inventory_model_cannot_invent_figures(client, manager_h, new_store, use):
    use(model({"answer": "ok", "reasoning_summary": "ok"},
              inventory={"summary": "Stock is worth 999999.", "findings": [], "recommendations": []}))
    d = ask(client, manager_h)
    assert "999999" not in shown_text(d)
    assert any("inventory agent summary: the explanation used figures" in x for x in d["answer"]["limitations"])


# ---------- with recommendations (demo data): quantities must be calculated ones ----------


@pytest.fixture
def demo(db):
    seed_demo(db)
    return db


def internal_data(db, d) -> dict[str, dict]:
    """Each agent's tool results with their internal evidence sets (keys starting with "_"). Those sets stay inside
    the graph and are never returned by the API, so they are rebuilt here by re-running the same read-only tool
    calls (same arguments, from the trace) on the same data."""
    from app.ai import tools as T
    from app.ai.replenishment_tools import RunContext
    assert not any(str(k).startswith("_") for r in d["answer"]["agent_results"] for t in r["data"].values()
                   for k in t)  # the public answer never carries them
    db.info["ai_run"] = RunContext()
    try:
        out = {}
        for t in d["trace"]:
            if t.get("tool") and t.get("status") == "ok":
                a = t["step"].removesuffix("_agent")
                out.setdefault(a, {})[t["tool"]] = T.run_tool(db, a, t["tool"], t["args"])
        return out
    finally:
        db.info.pop("ai_run", None)
        db.rollback()


def _first_rec(client, h, use, db=None):
    use(model({"answer": "ok", "reasoning_summary": "ok"}))
    d = ask(client, h)
    rr = agent(d, "replenishment")["data"]["replenishment_recommendations"]
    if db is not None:  # with the internal evidence sets
        rr = internal_data(db, d)["replenishment"]["replenishment_recommendations"]
    assert rr["total_recommendations"] > 0
    return rr, rr["recommendations"][0]


def test_unsupported_model_quantity_is_rejected_and_calculated_one_accepted(client, manager_h, demo, use):
    rr, top = _first_rec(client, manager_h, use)
    wrong = str(int(float(top["recommended_qty"])) + 7)
    use(model({"answer": f"Order {wrong} units of {top['sku']} this week.", "reasoning_summary": "x"}))
    d = ask(client, manager_h)
    assert d["mode"] == "fallback" and f"Order {wrong} units" not in shown_text(d)
    assert any(f"order quantity {wrong} for '{top['sku']}' is not its calculated quantity" in x
               or "figures that are not in the results" in x for x in d["answer"]["limitations"])

    use(model({"answer": f"Order {top['recommended_qty']} units of {top['sku']} first.", "reasoning_summary": "Plan."}))
    d = ask(client, manager_h)
    assert d["mode"] == "llm", d["answer"]["limitations"]
    assert d["answer"]["answer"].endswith(f"Order {top['recommended_qty']} units of {top['sku']} first.")
    assert d["answer"]["answer"].startswith("Calculated result: the replenishment calculation recommends ordering "
                                            f"{rr['total_units']} units")


def test_model_cannot_advise_ordering_an_item_the_calculation_does_not_recommend(client, manager_h, demo, use):
    rr, _ = _first_rec(client, manager_h, use, demo)
    not_recommended = next(v.sku for v in demo.scalars(select(ProductVariant).order_by(ProductVariant.sku))
                           if v.sku not in set(rr["_recommended_skus"]))
    use(model({"answer": f"Reorder {not_recommended} as well.", "reasoning_summary": "x"},
              replenishment={"summary": f"Also order {not_recommended}.", "findings": [], "recommendations": []}))
    d = ask(client, manager_h)
    assert f"order {not_recommended}" not in shown_text(d).lower()
    assert any("replenishment agent summary contradicted" in x for x in d["answer"]["limitations"])
    assert any("final answer contradicted" in x for x in d["answer"]["limitations"])


def test_answer_evidence_is_consistent_and_findings_are_not_repeated(client, manager_h, demo):
    d = ask(client, manager_h)
    a = d["answer"]
    datas = list(internal_data(demo, d).values())
    assert Evidence.from_data(*datas).check(a["answer"], *a["findings"], *a["recommendations"]) == []
    for lst in (a["findings"], a["recommendations"]):
        keys = [x.strip().rstrip(".").lower() for x in lst]
        assert len(keys) == len(set(keys))
    # Every quantity in a calculated recommendation is the calculation's own figure.
    rr = agent(d, "replenishment")["data"]["replenishment_recommendations"]
    qty = {r["sku"]: r["recommended_qty"] for r in rr["recommendations"]}
    for rec in a["recommendations"]:
        if rec.startswith("Calculated: order "):
            n, sku = rec.split(" ")[2], rec.split(" ")[4]
            assert qty[sku] == n
    # General advice is labelled as advice, and ordering advice from other agents is dropped.
    assert all(r.startswith(("Calculated:", "Advice:", "Review and approve", "Generate and review",
                             "Price confirmation required:"))
               for r in a["recommendations"])
    # An item with no current quotation is never "ordered from" a supplier; it asks for price confirmation.
    for rec in a["recommendations"]:
        if rec.startswith("Price confirmation required:"):
            n, sku = rec.split(" ")[12], rec.split(" ")[14]
            assert qty[sku] == n
    assert not any(r.startswith("Advice:") and "reorder level" in r for r in a["recommendations"])


def test_dedupe_ignores_case_spacing_and_full_stop():
    assert dedupe(["Stock is fine.", "stock  is fine", "Other", "other."]) == ["Stock is fine.", "Other"]


def test_internal_evidence_sets_are_not_sent_to_the_model():
    assert public({"t": {"_skus": ["A-1"], "items": [{"sku": "A-1", "_x": 1}]}}) == {"t": {"items": [{"sku": "A-1"}]}}


@pytest.mark.parametrize("text,problem", [
    ("Restock 10 units of AB-1 now.", "order quantity 10"),
    ("Order 10 of AB-1.", "order quantity 10"),
    ("AB-2 is low stock with 25 units on hand.", "'AB-2' is described as low stock"),
    ("AB-2 shows falling demand.", "'AB-2' is described as falling demand"),
    ("AB-2 is dead stock.", "'AB-2' is described as dead stock"),
    ("Restock AB-2 soon.", "'AB-2' is advised for ordering"),
])
def test_claim_checks(text, problem):
    ev = Evidence(low={"AB-1"}, dead=set(), falling=set(), order={"AB-1"}, quantities={"12"},
                  sku_quantities={"AB-1": {"12"}}, total_recommendations=1)
    assert any(problem in p for p in ev.check(text))


@pytest.mark.parametrize("text", [
    "Order 12 units of AB-1.", "AB-1 is low stock.", "AB-2 is not low stock.", "Do not reorder AB-2.",
    "AB-2 has 25 units on hand.", "Review purchase orders on the Replenishment page.", "Keep 7 days of safety stock.",
])
def test_supported_claims_pass(text):
    ev = Evidence(low={"AB-1"}, dead=set(), falling=set(), order={"AB-1"}, quantities={"12"},
                  sku_quantities={"AB-1": {"12"}}, total_recommendations=1)
    assert ev.check(text) == []


# ---------- Ollama unavailable ----------


def test_ollama_unavailable_falls_back_with_the_same_calculated_result(client, manager_h, new_store, use):
    llm, _ = make_llm(Settings(llm_provider="ollama", llm_model="llama3.2:3b", llm_base_url="http://127.0.0.1:9"))
    use(llm)
    d = ask(client, manager_h)
    assert d["mode"] == "fallback"
    assert any("Ollama is not running" in x for x in d["answer"]["limitations"])
    assert d["answer"]["answer"].startswith("Calculated result: the replenishment calculation currently recommends "
                                            "no orders")


# ---------- quantities belong to their own SKU ----------


TWO = Evidence(order={"SKU-A", "SKU-B"}, quantities={"10", "25", "35"},
               sku_quantities={"SKU-A": {"10"}, "SKU-B": {"25", "30"}}, total_recommendations=2)  # 30: SKU-B's MOQ


@pytest.mark.parametrize("text", [
    "Order 10 units of SKU-A.",
    "Order 25 units of SKU-B.",
    "Order 30 units of SKU-B to meet the supplier minimum.",
    "Order 10 units of SKU-A and 25 units of SKU-B.",
    "Order 10 units of SKU-A, then 25 of SKU-B.",
    "Calculated: order 25 × SKU-B from Acme by 2026-12-20.",
    "SKU-A: order 10 units now.",
    "Order 35 units in total.",
])
def test_correct_sku_quantity_pairs_pass(text):
    assert TWO.check(text) == []


@pytest.mark.parametrize("text,problems", [
    ("Order 25 units of SKU-A.",
     ["order quantity 25 for 'SKU-A' is not its calculated quantity (10); 25 is the quantity calculated for SKU-B"]),
    ("Order 25 units of SKU-A and 10 units of SKU-B.",
     ["order quantity 25 for 'SKU-A' is not its calculated quantity (10); 25 is the quantity calculated for SKU-B",
      "order quantity 10 for 'SKU-B' is not its calculated quantity (25, 30); 10 is the quantity calculated for "
      "SKU-A"]),
    ("Order 10 units of SKU-A, then 10 of SKU-B.",
     ["order quantity 10 for 'SKU-B' is not its calculated quantity (25, 30); 10 is the quantity calculated for "
      "SKU-A"]),
    ("Order 40 units of SKU-B.", ["order quantity 40 for 'SKU-B' is not its calculated quantity (25, 30)"]),
    ("Order 1,000 units of SKU-A.", ["order quantity 1,000 for 'SKU-A' is not its calculated quantity (10)"]),
    ("Order 40 units in total.", ["order quantity 40 is not a quantity from the replenishment calculation"]),
])
def test_swapped_and_unsupported_quantities_are_rejected(text, problems):
    assert TWO.check(text) == problems


def test_product_names_pair_with_their_own_quantities():
    ev = Evidence(order={"SCF1-RED-FREE", "TEE1-BLA-S"}, quantities={"4", "9"},
                  sku_quantities={"SCF1-RED-FREE": {"4"}, "TEE1-BLA-S": {"9"}}, total_recommendations=2,
                  names={"silk scarf": {"SCF1-RED-FREE"}, "classic tee": {"TEE1-BLA-S"}})
    assert ev.check("Order 4 units of Silk Scarf and 9 units of Classic Tee.") == []
    assert ev.check("Order 9 units of Silk Scarf.") == [
        "order quantity 9 for 'silk scarf' is not its calculated quantity (4); 9 is the quantity calculated for "
        "TEE1-BLA-S"]


def test_sku_quantity_map_matches_the_calculation(client, manager_h, demo, use):
    rr, _ = _first_rec(client, manager_h, use, demo)
    pairs = dict(p.rsplit("=", 1) for p in rr["_order_quantities_by_sku"])
    assert set(pairs) == set(rr["_recommended_skus"]) and len(rr["_recommended_skus"]) == rr["total_recommendations"]
    for item in rr["recommendations"]:
        assert f"{item['sku']}={item['recommended_qty']}" in rr["_order_quantities_by_sku"]


def test_model_answer_with_swapped_quantities_falls_back(client, manager_h, demo, use):
    rr, _ = _first_rec(client, manager_h, use)
    recs = rr["recommendations"]
    a, b = next((x, y) for x in recs for y in recs if x["recommended_qty"] != y["recommended_qty"])
    swapped = f"Order {b['recommended_qty']} units of {a['sku']} and {a['recommended_qty']} units of {b['sku']}."
    use(model({"answer": swapped, "reasoning_summary": "Plan."}))
    d = ask(client, manager_h)
    assert d["mode"] == "fallback" and swapped not in shown_text(d)
    assert any(f"order quantity {b['recommended_qty']} for '{a['sku']}' is not its calculated quantity" in x
               for x in d["answer"]["limitations"])

    correct = f"Order {a['recommended_qty']} units of {a['sku']} and {b['recommended_qty']} units of {b['sku']}."
    use(model({"answer": correct, "reasoning_summary": "Plan."}))
    d = ask(client, manager_h)
    assert d["mode"] == "llm", d["answer"]["limitations"]
    assert d["answer"]["answer"].endswith(correct)
