"""Supplier-comparison workflow, end to end: the SKU from the question reaches supplier_options, missing or unknown
SKUs are explained, incomplete supplier information (no quotation, no lead time, no MOQ) is stated, the cheapest
supplier is the calculated one, and excluded suppliers are never called eligible or cheapest. Fake models only."""
from datetime import timedelta

import pytest

from app.ai.evidence import Evidence, is_supplier_question
from app.ai.graph import supplier_request_statement
from app.services.queries import today_local
from tests.test_ai import snapshot
from tests.test_ai_supplier_comparison import (  # noqa: F401  (shop and model are fixtures)
    API,
    SKU,
    ask,
    cover_stock,
    model,
    options,
    patch_supplier,
    repl,
    shop,
)

NOT_FOUND = "SKU ABC9-XYZ-M was not found among active variants, so no supplier comparison was made"
NO_SKU = "No SKU was named, so no supplier comparison was made"


def tool_calls(d, name):
    return [t for t in d["trace"] if t.get("tool") == name]


# ---------- SKU extraction and tool arguments ----------
def test_sku_from_the_question_reaches_supplier_options(client, manager_h, shop, db):  # noqa: F811
    before = snapshot(db)
    d = ask(client, manager_h, f"Compare suppliers for SKU {SKU.lower()} over a 14-day window")
    assert [(t["args"], t["status"]) for t in tool_calls(d, "supplier_options")] == [({"sku": SKU}, "ok")]
    assert all(t["status"] == "ok" for t in d["trace"] if t.get("tool"))
    assert options(d)["sku"] == SKU
    assert snapshot(db) == before


def test_unknown_sku_is_explained_not_replaced(client, manager_h, shop):  # noqa: F811
    d = ask(client, manager_h, "Compare suppliers for SKU ABC9-XYZ-M and show the lowest price")
    assert tool_calls(d, "supplier_options") == []
    a = d["answer"]
    assert a["answer"].startswith(NOT_FOUND)
    assert repl(d)["findings"][0].startswith(NOT_FOUND)
    assert "ABC Fashion Traders" not in a["answer"]                       # no other SKU's suppliers shown


def test_missing_sku_is_explained(client, manager_h, shop):  # noqa: F811
    d = ask(client, manager_h, "Compare supplier prices and lead times")
    assert d["agents"] == ["inventory", "sales", "replenishment"]
    assert tool_calls(d, "supplier_options") == []
    assert d["answer"]["answer"].startswith(NO_SKU)


def test_supplier_question_routed_elsewhere_still_gets_replenishment(client, manager_h, shop, model):  # noqa: F811
    import json

    from app.api.ai import get_llm
    from tests.test_ai import ScriptedLLM

    def answer(messages):
        system = messages[0].content
        if '"agents"' in system:
            return {"agents": ["sales"], "reason": "x"}
        if '"calls"' in system:
            return {"calls": [{"name": "sales_summary", "args": {"days": 30}}]}
        if '"answer"' in system:
            return {"answer": "See the supplier comparison.", "reasoning_summary": "x"}
        return {"summary": "Summarised in the findings.", "findings": [], "recommendations": []}
    client.app.dependency_overrides[get_llm] = lambda: (ScriptedLLM(script=[lambda m: json.dumps(answer(m))] * 12,
                                                                    calls=[]), "")
    d = ask(client, manager_h, f"Which supplier is cheapest for {SKU}?")
    assert "replenishment" in d["agents"]
    assert [t["args"] for t in tool_calls(d, "supplier_options")] == [{"sku": SKU}]


def test_model_answer_inventing_suppliers_without_a_comparison_is_rejected(client, manager_h, shop, model):  # noqa: F811
    q = "Compare suppliers for SKU ABC9-XYZ-M"
    model({"summary": "Summarised in the findings.", "findings": [], "recommendations": []},
          {"answer": "ABC Fashion Traders is the cheapest supplier for it.", "reasoning_summary": "x"})
    d = ask(client, manager_h, q)
    assert d["mode"] == "fallback"
    assert any("asks for a supplier comparison, but none was made" in x for x in d["answer"]["limitations"])
    assert d["answer"]["answer"].startswith(NOT_FOUND)
    # An honest answer is kept.
    model({"summary": "Summarised in the findings.", "findings": [], "recommendations": []},
          {"answer": "That SKU was not found, so no supplier comparison was made.", "reasoning_summary": "x"})
    assert ask(client, manager_h, q)["mode"] == "llm"


def test_failed_lookup_is_explained():
    trace = [{"tool": "supplier_options", "args": {"sku": SKU}, "status": "error"}]
    assert supplier_request_statement(f"Compare suppliers for {SKU}", None, trace).startswith(
        f"The supplier comparison for {SKU} could not be retrieved (error)")
    assert supplier_request_statement("What should I restock?", None, []) is None   # not a supplier question
    assert supplier_request_statement(f"Compare suppliers for {SKU}", {"suppliers": []}, []) is None


@pytest.mark.parametrize("q,yes", [
    (f"Compare suppliers for SKU {SKU}", True),
    ("Which supplier is cheapest for KUR100-TEA-S?", True),
    ("Show supplier MOQ and lead time", True),
    ("What should I restock for the next two weeks?", False),
    ("Add a new supplier", False),
])
def test_supplier_questions_are_recognised(q, yes):
    assert is_supplier_question(q) is yes


# ---------- completeness of supplier information ----------
def test_historical_prices_only_and_missing_lead_time_and_moq_are_stated(client, manager_h, shop):  # noqa: F811
    d = ask(client, manager_h, f"Compare suppliers for SKU {SKU}")
    f = repl(d)["findings"]
    assert ("Historical supplier information is available, but current quotation data is missing: no supplier has "
            "a current quotation (price list), so every price shown is a historical purchase price, for reference "
            "only, not an available offer.") in f
    assert ("No lead time is recorded for Sunrise Garments Pvt Ltd, ABC Fashion Traders; the configured default of "
            "14 days is assumed.") in f
    assert "No minimum order quantity is recorded for Sunrise Garments Pvt Ltd, ABC Fashion Traders." in f
    assert any(x.startswith("Lowest price (historical purchase price, reference only): Sunrise Garments Pvt Ltd")
               for x in f)
    so = options(d)
    assert {r["price_type"] for r in so["suppliers"]} == {"historical purchase price (not a current quotation)"}
    assert all(r["min_order_qty"] is None for r in so["suppliers"])


def test_current_quotation_vs_history_is_not_like_for_like(client, manager_h, shop, db):  # noqa: F811
    cover_stock(client, manager_h, db, shop["variant"])  # no order needed: the minimum is shown as recorded
    r = client.post(f"{API}/suppliers/{shop['abc']}/prices", headers=manager_h, json={
        "variant_id": shop["variant"], "unit_price": "270", "min_order_qty": "5",
        "valid_from": str(today_local() - timedelta(days=2))})
    assert r.status_code == 201, r.text
    patch_supplier(client, manager_h, shop["abc"], "ABC Fashion Traders", lead_time_days=5)
    d = ask(client, manager_h, f"Compare suppliers for SKU {SKU}")
    so = options(d)
    assert so["order_needed"] is False
    abc = next(x for x in so["suppliers"] if x["supplier"] == "ABC Fashion Traders")
    assert (abc["price_type"], abc["unit_price"], abc["min_order_qty"], abc["lead_time_source"]) == (
        "current price list", "270", "5", "supplier")
    assert so["lowest_price"] == "ABC Fashion Traders"                   # ₹270 < ₹280
    f = repl(d)["findings"]
    assert ("Prices are not like-for-like: ABC Fashion Traders have current price lists; Sunrise Garments Pvt Ltd "
            "only historical purchase prices.") in f
    assert "No lead time is recorded for Sunrise Garments Pvt Ltd; the configured default of 14 days is assumed." in f
    assert "No minimum order quantity is recorded for Sunrise Garments Pvt Ltd." in f
    assert any(x.startswith("Lowest price: ABC Fashion Traders") for x in f)   # current price: no historical label
    assert any(x.startswith("ABC Fashion Traders: ₹270 current price list") and "lead time 5 days (recorded)" in x
               and "minimum order 5 (price list)" in x for x in f)


def test_no_eligible_suppliers(client, manager_h, shop):  # noqa: F811
    patch_supplier(client, manager_h, shop["abc"], "ABC Fashion Traders", is_active=False)
    patch_supplier(client, manager_h, shop["sunrise"], "Sunrise Garments Pvt Ltd", is_active=False)
    d = ask(client, manager_h, f"Compare suppliers for SKU {SKU}")
    so = options(d)
    assert not any(r["eligible"] for r in so["suppliers"]) and so["lowest_price"] is None
    f = repl(d)["findings"]
    assert "ABC Fashion Traders: excluded (supplier inactive)." in f
    assert any(x.startswith("No supplier can be recommended: ") for x in f)
    assert not any(x.startswith(("Lowest price", "Historical supplier information")) for x in f)


# ---------- claims about the cheapest / eligible supplier ----------
EV = {"supplier_options": {"sku": SKU, "lowest_price": "Sunrise Garments Pvt Ltd", "suppliers": [
    {"supplier": "ABC Fashion Traders", "eligible": True, "price_type": "historical purchase price (not a current "
     "quotation)", "price_date": "2026-12-14", "feasibility": "can meet date", "arrival_date": "2026-12-31"},
    {"supplier": "Sunrise Garments Pvt Ltd", "eligible": True, "price_type": "historical purchase price (not a "
     "current quotation)", "price_date": "2026-11-17", "feasibility": "can meet date", "arrival_date": "2026-12-31"},
    {"supplier": "Old Purchase Ltd", "eligible": False, "exclusion_reasons": ["purchase history too old"]}]}}


@pytest.mark.parametrize("text,ok", [
    ("Sunrise Garments Pvt Ltd has the lowest price, a historical purchase price.", True),
    ("ABC Fashion Traders is the cheapest supplier.", False),
    ("ABC Fashion Traders has the lowest price.", False),
    ("ABC Fashion Traders is not the cheapest supplier.", True),
    ("Old Purchase Ltd is eligible.", False),
    ("Old Purchase Ltd is the cheapest supplier.", False),
    ("Old Purchase Ltd is excluded because its purchase history is too old.", True),
])
def test_cheapest_and_eligible_claims_are_checked(text, ok):
    assert (Evidence.from_data(EV).check(text) == []) is ok


def test_cheapest_claim_through_the_graph_falls_back(client, manager_h, shop, model):  # noqa: F811
    model({"summary": "Summarised in the findings.", "findings": [], "recommendations": []},
          {"answer": "ABC Fashion Traders is the cheapest supplier.", "reasoning_summary": "x"})
    d = ask(client, manager_h, f"Compare suppliers for SKU {SKU}")
    assert d["mode"] == "fallback"
    assert any("described as the cheapest supplier" in x for x in d["answer"]["limitations"])
    assert "ABC Fashion Traders is the cheapest" not in d["answer"]["answer"]
