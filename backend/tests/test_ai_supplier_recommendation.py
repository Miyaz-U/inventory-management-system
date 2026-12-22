"""Supplier eligibility vs recommendation in the assistant: only a current quotation (price list) can back a
recommended supplier; a lowest historical purchase price is shown for reference, never as the recommendation.
Missing MOQ and assumed lead time stay disclosed, and no agent may say "no supplier data" while suppliers are listed.
Fake models only; the replenishment and supplier calculations are unchanged."""
import json
from datetime import timedelta
from decimal import Decimal as D

import pytest

from app.ai.evidence import Evidence
from app.ai.graph import explain_recommendation
from app.api.ai import get_llm
from app.services.queries import today_local
from tests.test_ai import ScriptedLLM, snapshot
from tests.test_ai_supplier_comparison import (  # noqa: F401  (shop is a fixture)
    API,
    SKU,
    ask,
    cover_stock,
    options,
    patch_supplier,
    repl,
    row,
    set_stock,
    shop,
)

NO_CURRENT = ("No supplier can be recommended based on current pricing: historical supplier information is available "
              "for {names}, but current quotation data is missing.")


def price_list(client, h, sid, vid, price, moq=None):
    body = {"variant_id": vid, "unit_price": str(price), "valid_from": str(today_local() - timedelta(days=1))}
    if moq is not None:
        body["min_order_qty"] = str(moq)
    r = client.post(f"{API}/suppliers/{sid}/prices", headers=h, json=body)
    assert r.status_code == 201, r.text


def statement(so_name, f):
    return next(x for x in f if x.startswith(("Lowest price", so_name)))


# ---------- 1 and 6: historical prices only, no current quotation ----------
def test_historical_price_only_is_not_a_recommendation(client, manager_h, shop, db):  # noqa: F811
    before = snapshot(db)
    d = ask(client, manager_h)
    so = options(d)
    assert all(r["price_source"] == "purchase_history" for r in so["suppliers"] if r["eligible"])
    assert (so["recommended"], so["recommendation_basis"], so["lowest_current_quotation"]) == (None, None, None)
    assert so["lowest_price"] == "Sunrise Garments Pvt Ltd"           # still shown, labelled as reference only
    f = repl(d)["findings"]
    assert NO_CURRENT.format(names="Sunrise Garments Pvt Ltd, ABC Fashion Traders") in f
    assert any(x.startswith("Historical supplier information is available, but current quotation data is missing")
               for x in f)
    assert statement("Lowest price", f).startswith("Lowest price (historical purchase price, reference only): Sunrise")
    assert statement("Lowest price", f).endswith("recommended: none (price confirmation required).")
    assert "lowest current quotation: none" in statement("Lowest price", f)
    a = json.dumps(d["answer"])
    assert "recommended: Sunrise" not in a and "recommended: ABC" not in a
    assert "No supplier data" not in a
    assert snapshot(db) == before


def test_historical_only_single_supplier_reported_case(client, manager_h, shop):  # noqa: F811
    patch_supplier(client, manager_h, shop["sunrise"], "Sunrise Garments Pvt Ltd", is_active=False)
    d = ask(client, manager_h)
    so = options(d)
    abc = row(so, "ABC")
    assert abc["eligible"] is True and abc["price_type"].startswith("historical")   # eligible ...
    assert so["recommended"] is None                                                 # ... but not recommended
    assert NO_CURRENT.format(names="ABC Fashion Traders") in repl(d)["findings"]


# ---------- 2: one current quotation ----------
def test_one_current_quotation_is_recommended_even_if_history_is_cheaper(client, manager_h, shop):  # noqa: F811
    price_list(client, manager_h, shop["abc"], shop["variant"], 310)
    so = options(d := ask(client, manager_h))
    assert so["lowest_price"] == "Sunrise Garments Pvt Ltd"                   # ₹280 history < ₹310 price list
    assert so["lowest_current_quotation"] == so["recommended"] == "ABC Fashion Traders"
    assert so["recommendation_basis"].startswith("lowest current quotation (price list)")
    assert so["no_supplier_reason"] is None
    line = statement("Lowest price", repl(d)["findings"])
    assert line.startswith("Lowest price (historical purchase price, reference only): Sunrise Garments Pvt Ltd; "
                           "lowest current quotation: ABC Fashion Traders;")
    assert "recommended: ABC Fashion Traders (lowest current quotation (price list)" in line


# ---------- 3: several current quotations at different prices ----------
def test_cheapest_current_quotation_is_recommended(client, manager_h, shop):  # noqa: F811
    price_list(client, manager_h, shop["abc"], shop["variant"], 295)
    price_list(client, manager_h, shop["sunrise"], shop["variant"], 285)
    so = options(d := ask(client, manager_h))
    assert {r["price_type"] for r in so["suppliers"]} == {"current price list"}
    assert so["lowest_price"] == so["lowest_current_quotation"] == so["recommended"] == "Sunrise Garments Pvt Ltd"
    line = statement("Lowest price", repl(d)["findings"])
    assert line.startswith("Lowest price: Sunrise Garments Pvt Ltd;")            # current price: no historical label
    assert "recommended: Sunrise Garments Pvt Ltd" in line


def test_cheaper_quotation_that_is_late_loses_to_one_that_meets_the_date(client, manager_h, shop, db):  # noqa: F811
    price_list(client, manager_h, shop["abc"], shop["variant"], 295)
    price_list(client, manager_h, shop["sunrise"], shop["variant"], 285)
    patch_supplier(client, manager_h, shop["sunrise"], "Sunrise Garments Pvt Ltd", lead_time_days=60)
    patch_supplier(client, manager_h, shop["abc"], "ABC Fashion Traders", lead_time_days=1)
    set_stock(client, manager_h, db, shop["variant"], 1)
    so = options(ask(client, manager_h))
    assert so["required_date"]
    assert (so["lowest_current_quotation"], so["lowest_feasible"], so["recommended"]) == (
        "Sunrise Garments Pvt Ltd", "ABC Fashion Traders", "ABC Fashion Traders")
    assert so["recommendation_basis"] == "lowest current quotation (price list) that can meet the required date"
    assert so["arrives_late"] is False


# ---------- 4 and 5: eligible supplier with missing MOQ and assumed lead time ----------
def test_missing_moq_and_assumed_lead_time_stay_disclosed(client, manager_h, shop):  # noqa: F811
    price_list(client, manager_h, shop["abc"], shop["variant"], 270)            # no MOQ given → engine default
    so = options(d := ask(client, manager_h))
    abc, sun = row(so, "ABC"), row(so, "Sunrise")
    assert so["recommended"] == "ABC Fashion Traders"
    assert abc["lead_time_source"] == "default" and abc["lead_time_note"] == "assumed (configured default)"
    assert sun["min_order_qty"] is None and sun["moq_source"] == "none recorded (purchase history)"
    f = repl(d)["findings"]
    assert ("No lead time is recorded for Sunrise Garments Pvt Ltd, ABC Fashion Traders; the configured default of "
            "14 days is assumed.") in f
    assert "No minimum order quantity is recorded for Sunrise Garments Pvt Ltd." in f
    line = next(x for x in f if x.startswith("ABC Fashion Traders: ₹270 current price list"))
    assert "lead time 14 days (assumed: configured default, not a supplier figure)" in line
    assert any(x.startswith("Lead time assumed (configured default) for") and "ABC Fashion Traders" in x
               for x in d["answer"]["limitations"])


# ---------- evidence: recommendation claims ----------
EV = Evidence(suppliers={
    "abc fashion traders": {"supplier": "ABC Fashion Traders", "eligible": True, "price_type":
                            "historical purchase price (not a current quotation)", "price_date": "2026-12-14",
                            "feasibility": "can't meet date", "arrival_date": "2026-12-31"},
    "sunrise garments pvt ltd": {"supplier": "Sunrise Garments Pvt Ltd", "eligible": True,
                                 "price_type": "current price list", "price_date": "2026-12-16",
                                 "feasibility": "can meet date", "arrival_date": "2026-12-24"}},
    lowest_price="ABC Fashion Traders")


@pytest.mark.parametrize("recommended,text,ok", [
    (None, "ABC Fashion Traders is the recommended supplier.", False),
    (None, "We recommend ABC Fashion Traders.", False),
    (None, "You should order from ABC Fashion Traders.", False),
    (None, "ABC Fashion Traders has the lowest historical price but is not recommended.", True),
    (None, "No supplier can be recommended based on current pricing.", True),
    ("Sunrise Garments Pvt Ltd", "ABC Fashion Traders is the recommended supplier.", False),
    ("Sunrise Garments Pvt Ltd", "Sunrise Garments Pvt Ltd is the recommended supplier.", True),
    ("Sunrise Garments Pvt Ltd", "Historical supplier information is available, but current quotation data is "
                                 "missing for ABC Fashion Traders.", True),
])
def test_recommendation_claims_are_checked(recommended, text, ok):
    EV.recommended_supplier = recommended
    assert (EV.check(text) == []) is ok, EV.check(text)


# ---------- through the graph with a fake model ----------
@pytest.fixture
def scripted(client):
    def install(inventory_summary, repl_summary, final):
        def answer(messages):
            system = messages[0].content
            if '"agents"' in system:
                return {"agents": ["replenishment"], "reason": "supplier comparison"}
            if '"answer"' in system:
                return final
            if "Stock Replenishment" in system:
                return repl_summary
            if "Inventory Intelligence" in system:
                return inventory_summary
            return {"summary": "The data is summarised in the findings.", "findings": [], "recommendations": []}
        llm = ScriptedLLM(script=[lambda m: json.dumps(answer(m))] * 12, calls=[])
        client.app.dependency_overrides[get_llm] = lambda: (llm, "")
        return llm
    yield install
    client.app.dependency_overrides.pop(get_llm, None)


OK = {"summary": "Summarised in the findings.", "findings": [], "recommendations": []}


def test_model_calling_a_historical_supplier_recommended_falls_back(client, manager_h, shop, scripted):  # noqa: F811
    bad = {"summary": "ABC Fashion Traders is the recommended supplier.", "findings": [], "recommendations": []}
    scripted(OK, bad, {"answer": "ABC Fashion Traders is the recommended supplier.", "reasoning_summary": "x"})
    d = ask(client, manager_h)
    assert d["mode"] == "fallback"
    lim = " ".join(d["answer"]["limitations"])
    assert "described as the recommended supplier, but no supplier is recommended" in lim
    assert "ABC Fashion Traders is the recommended supplier" not in d["answer"]["answer"]
    assert repl(d)["summary"] != bad["summary"]


def test_specialist_saying_no_supplier_data_is_replaced(client, manager_h, shop, scripted):  # noqa: F811
    """The inventory agent runs before the supplier comparison exists; its "no supplier data" text is checked again
    by the supervisor against the comparison and replaced (the reported contradiction)."""
    claim = f"No supplier data available for {SKU}."
    scripted({"summary": claim, "findings": [claim], "recommendations": []}, OK,
             {"answer": "Historical supplier information is available, but current quotation data is missing.",
              "reasoning_summary": "x"})
    d = ask(client, manager_h)
    inv = next(r for r in d["answer"]["agent_results"] if r["agent"] == "inventory")
    assert claim not in inv["summary"] and claim not in inv["findings"]
    assert "No supplier data" not in json.dumps(d["answer"])
    lim = " ".join(d["answer"]["limitations"])
    assert "inventory agent summary contradicted the supplier comparison" in lim
    assert d["mode"] == "fallback"


def test_honest_model_answer_is_kept(client, manager_h, shop, scripted):  # noqa: F811
    text = ("Historical supplier information is available, but current quotation data is missing, so no supplier "
            "can be recommended based on current pricing.")
    scripted(OK, {"summary": text, "findings": [], "recommendations": []}, {"answer": text, "reasoning_summary": "x"})
    d = ask(client, manager_h)
    assert d["mode"] == "llm", d["answer"]["limitations"]
    assert text in d["answer"]["answer"]


# ---------- order charges, MOQ wording, order line consistency (Option A) ----------
def test_order_charge_and_total_cost_are_shown_only_when_recorded(client, manager_h, shop, db):  # noqa: F811
    price_list(client, manager_h, shop["abc"], shop["variant"], 270)
    patch_supplier(client, manager_h, shop["abc"], "ABC Fashion Traders", order_charge="150")
    set_stock(client, manager_h, db, shop["variant"], 1)
    so = options(d := ask(client, manager_h))
    abc, sun = row(so, "ABC"), row(so, "Sunrise")
    assert abc["order_charge"] == "150" and sun["order_charge"] is None
    assert abc["total_cost"] is None and so["total_cost_note"].endswith("order charge missing for Sunrise Garments "
                                                                        "Pvt Ltd")
    f = repl(d)["findings"]
    assert "order charge ₹150" in next(x for x in f if x.startswith("ABC Fashion Traders:"))
    assert "order charge not recorded" in next(x for x in f if x.startswith("Sunrise Garments Pvt Ltd:"))
    patch_supplier(client, manager_h, shop["sunrise"], "Sunrise Garments Pvt Ltd", order_charge="0")
    so = options(d := ask(client, manager_h))
    abc = row(so, "ABC")
    assert abc["total_cost"] and D(abc["total_cost"]) == D(abc["goods_cost"]) + 150   # comparable: totals shown
    assert f"(total ₹{D(abc['total_cost']):,.0f}" in next(
        x for x in repl(d)["findings"] if x.startswith("ABC Fashion Traders:")).replace(".00", "")


def test_price_list_minimum_of_one_is_not_a_recorded_minimum(client, manager_h, shop, db):  # noqa: F811
    cover_stock(client, manager_h, db, shop["variant"])  # no order needed: the minimums are shown as recorded
    price_list(client, manager_h, shop["abc"], shop["variant"], 270)                # default minimum 1
    price_list(client, manager_h, shop["sunrise"], shop["variant"], 275, moq=50)
    so = options(d := ask(client, manager_h))
    assert so["order_needed"] is False
    assert row(so, "ABC")["moq_source"] == "no minimum (price list minimum 1)"
    assert row(so, "Sunrise")["moq_source"] == "price list"
    f = repl(d)["findings"]
    assert "no minimum order (price list minimum 1)" in next(x for x in f if x.startswith("ABC Fashion Traders:"))
    assert "minimum order 50 (price list)" in next(x for x in f if x.startswith("Sunrise Garments Pvt Ltd:"))


def test_order_line_never_names_a_supplier_without_a_quotation(client, manager_h, shop, db):  # noqa: F811
    set_stock(client, manager_h, db, shop["variant"], 1)
    d = ask(client, manager_h)
    rr = repl(d)["data"]["replenishment_recommendations"]
    item = next(i for i in rr["recommendations"] if i["sku"] == SKU)
    assert item["supplier"] is None and item["price_confirmation_required"] is True
    a = d["answer"]
    assert not any(r.startswith(f"Calculated: order {item['recommended_qty']} × {SKU} from") for r in
                   a["recommendations"])
    assert (f"Price confirmation required: choose a supplier and confirm the unit price for "
            f"{item['recommended_qty']} × {SKU} on the Replenishment page (no current quotation).") in \
        a["recommendations"]
    line = explain_recommendation(item)  # the sentence the replenishment agent writes for this item
    assert "no supplier assigned: price confirmation required" in line and " from ABC" not in line


def test_order_line_supplier_equals_the_comparison_recommendation(client, manager_h, shop, db):  # noqa: F811
    price_list(client, manager_h, shop["abc"], shop["variant"], 310)
    set_stock(client, manager_h, db, shop["variant"], 1)
    d = ask(client, manager_h)
    so = options(d)
    item = next(i for i in repl(d)["data"]["replenishment_recommendations"]["recommendations"] if i["sku"] == SKU)
    assert so["recommended"] == item["supplier"]["name"] == "ABC Fashion Traders"
    assert item["supplier"]["price_source"] == "price_list_variant" and item["supplier"]["unit_price"] == "310"
    assert so["lowest_price"] == "Sunrise Garments Pvt Ltd"          # cheaper historical price: reference only
