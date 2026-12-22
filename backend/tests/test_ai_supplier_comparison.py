"""Supplier comparison in the assistant's answers: the supplier evidence from supplier_options is always shown and
can never be contradicted. Historical purchase prices are labelled as such (never a current quotation), the
configured default lead time is labelled an assumption, and arrival date, required date, feasibility, MOQ and
exclusions are reported exactly as calculated. Fake models only; the calculations are unchanged."""
import json
import math
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.ai import tools as T
from app.ai.evidence import Evidence
from app.api.ai import get_llm
from app.models import ProductVariant, Supplier
from app.seed import seed_demo
from app.services.queries import today_local
from tests.test_ai import API, ScriptedLLM, snapshot

SKU = "TSH100-BLA-S"
Q = f"Compare suppliers for SKU {SKU} and show the lowest available price, MOQ, and lead time."
EXACT = (f"No supplier data is available for SKU {SKU}. Therefore no lowest available price, MOQ, or lead time can "
         "be determined.")  # the reported answer


@pytest.fixture
def shop(db, client, manager_h):
    """Demo data + 'ABC Fashion Traders', who sold TSH100-BLA-S at ₹300 three days ago (no price list, no lead
    time recorded). Sunrise Garments (demo) has purchase history at ₹280."""
    seed_demo(db)
    v = db.scalar(select(ProductVariant).where(ProductVariant.sku == SKU))
    abc = client.post(f"{API}/suppliers", headers=manager_h, json={"name": "ABC Fashion Traders"}).json()
    r = client.post(f"{API}/purchases", headers=manager_h, json={
        "supplier_id": abc["id"], "purchase_date": str(today_local() - timedelta(days=3)),
        "items": [{"variant_id": v.id, "quantity": "1", "unit_cost": "300"}]})
    assert r.status_code == 201, r.text
    sunrise = db.scalar(select(Supplier).where(Supplier.name.like("Sunrise%")))
    return {"variant": v.id, "product": v.product_id, "abc": abc["id"], "sunrise": sunrise.id}


def patch_supplier(client, h, sid, name, **kw):
    r = client.patch(f"{API}/suppliers/{sid}", headers=h, json={"name": name, **kw})
    assert r.status_code == 200, r.text


def set_stock(client, h, db, vid, left):
    db.expire_all()
    on_hand = db.get(ProductVariant, vid).stock_qty
    if on_hand > left:
        r = client.post(f"{API}/inventory/stock-out", headers=h,
                        json={"variant_id": vid, "quantity": str(on_hand - left), "reason": "other"})
        assert r.status_code == 200, r.text


def cover_stock(client, h, db, vid):
    """Raise stock above the calculated requirement, so that no order is needed whatever the demo data. The demo
    sales (and so the stock left) differ with the date the demo is seeded, so tests that need 'no order' must set it.
    Stock is added at the variant's current average cost (its cost is unchanged)."""
    f = client.get(f"{API}/replenishment/variants/{vid}/analysis", headers=h).json()["figures"]
    target = math.ceil(Decimal(f["window_demand"]) + Decimal(f["safety_stock"])) + 2
    db.expire_all()
    v = db.get(ProductVariant, vid)
    if v.stock_qty < target:
        r = client.post(f"{API}/inventory/stock-in", headers=h, json={
            "variant_id": vid, "quantity": str(target - v.stock_qty), "unit_cost": str(v.avg_cost)})
        assert r.status_code == 200, r.text
    f = client.get(f"{API}/replenishment/variants/{vid}/analysis", headers=h).json()["figures"]
    assert Decimal(f["recommended_qty"]) == 0 and Decimal(f["required_qty"]) == 0, f  # precondition: no order


def ask(client, h, q=Q):
    r = client.post(f"{API}/ai/ask", json={"question": q}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def repl(d):
    return next(r for r in d["answer"]["agent_results"] if r["agent"] == "replenishment")


def options(d):
    return repl(d)["data"]["supplier_options"]


def row(so, name):
    return next(r for r in so["suppliers"] if r["supplier"].startswith(name))


@pytest.fixture
def model(client):
    def install(repl_summary, final):
        def answer(messages):
            system = messages[0].content
            if '"agents"' in system:
                return {"agents": ["replenishment"], "reason": "supplier comparison"}
            if '"answer"' in system:
                return final
            if "Stock Replenishment" in system:
                return repl_summary
            return {"summary": "The data is summarised in the findings.", "findings": [], "recommendations": []}
        llm = ScriptedLLM(script=[lambda m: json.dumps(answer(m))] * 12, calls=[])
        client.app.dependency_overrides[get_llm] = lambda: (llm, "")
        return llm
    yield install
    client.app.dependency_overrides.pop(get_llm, None)


# ---------- the reported scenario ----------
def test_reported_case_historical_price_default_lead_time_cannot_meet_date(client, manager_h, shop, db):
    """ABC is the only eligible supplier (Sunrise inactive), price from purchase history, default lead time, and the
    stock runs out before the assumed 14-day delivery."""
    patch_supplier(client, manager_h, shop["sunrise"], "Sunrise Garments Pvt Ltd", is_active=False)
    set_stock(client, manager_h, db, shop["variant"], 0)
    before = snapshot(db)
    d = ask(client, manager_h)
    so = options(d)
    abc = row(so, "ABC")
    assert (abc["eligible"], abc["price_source"], abc["lead_time_source"]) == (True, "purchase_history", "default")
    assert abc["price_type"] == "historical purchase price (not a current quotation)"
    assert abc["min_order_qty"] is None and abc["moq_source"] == "none recorded (purchase history)"
    assert abc["feasibility"] == "can't meet date" and so["required_date"]
    # A historical price alone backs no recommendation (no current quotation), so nothing "arrives late" either.
    assert (so["recommended"], so["recommendation_basis"], so["arrives_late"]) == (None, None, False)
    assert row(so, "Sunrise")["exclusion_reasons"] == ["supplier inactive"]

    a = d["answer"]
    findings = repl(d)["findings"]
    pdate = str(today_local() - timedelta(days=3))
    line = next(f for f in findings if f.startswith("ABC Fashion Traders:"))
    assert f"₹300 historical purchase price from {pdate} (not a current quotation)" in line
    assert "lead time 14 days (assumed: configured default, not a supplier figure)" in line
    assert f"arrives {abc['arrival_date']}, cannot meet the required date {so['required_date']}" in line
    assert "minimum order none recorded (purchase history)" in line and "on-time record insufficient evidence" in line
    assert findings[0].startswith(f"Supplier comparison for {SKU}: required arrival by {so['required_date']}")
    assert "Sunrise Garments Pvt Ltd: excluded (supplier inactive)." in findings
    assert ("Lowest price (historical purchase price, reference only): ABC Fashion Traders; lowest current "
            "quotation: none; lowest that can meet the date: none; recommended: none (price confirmation "
            "required).") in findings
    assert ("No supplier can be recommended based on current pricing: historical supplier information is available "
            "for ABC Fashion Traders, but current quotation data is missing.") in findings
    assert "recommended: ABC" not in json.dumps(a)
    assert line in a["answer"]                                             # the answer itself shows the comparison
    assert "No supplier data" not in json.dumps(a)
    assert any("Lead time assumed (configured default) for ABC Fashion Traders" in x for x in a["limitations"])
    assert snapshot(db) == before


def test_no_order_needed_is_stated_and_suppliers_still_shown(client, manager_h, shop, db):
    cover_stock(client, manager_h, db, shop["variant"])
    so = options(d := ask(client, manager_h))
    assert so["order_needed"] is False and so["recommended_qty"] == "0"
    head = repl(d)["findings"][0]
    assert "no order is currently needed (calculated quantity 0)" in head
    assert sum(f.startswith(("ABC Fashion Traders:", "Sunrise Garments Pvt Ltd:")) for f in repl(d)["findings"]) == 2
    assert "Lowest price (historical purchase price, reference only): Sunrise Garments Pvt Ltd" in d["answer"]["answer"]
    assert so["recommended"] is None


@pytest.mark.parametrize("where", ["summary", "final"])
def test_exact_reported_sentence_is_rejected(client, manager_h, shop, model, db, where):
    before = snapshot(db)
    good_repl = {"summary": "ABC Fashion Traders has a historical purchase price, not a current quotation.",
                 "findings": [], "recommendations": []}
    good_final = {"answer": "Both suppliers are listed in the supplier comparison.", "reasoning_summary": "x"}
    model({"summary": EXACT, "findings": [], "recommendations": []} if where == "summary" else good_repl,
          {"answer": EXACT, "reasoning_summary": "x"} if where == "final" else good_final)
    d = ask(client, manager_h)
    a = d["answer"]
    assert d["mode"] == "fallback"
    step = "replenishment agent summary" if where == "summary" else "supervisor summary"
    assert any(step in x and "no supplier data" in x for x in a["limitations"]), a["limitations"]
    assert "No supplier data" not in a["answer"] and repl(d)["summary"] != EXACT
    assert any(f.startswith("ABC Fashion Traders:") for f in repl(d)["findings"])
    assert snapshot(db) == before


def test_historical_price_called_current_is_rejected_and_correct_answer_kept(client, manager_h, shop, model):
    model({"summary": "ABC Fashion Traders currently offers TSH100-BLA-S at ₹300.", "findings": [],
           "recommendations": []},
          {"answer": "ABC Fashion Traders quoted ₹300.", "reasoning_summary": "x"})
    d = ask(client, manager_h)
    assert d["mode"] == "fallback"
    assert sum("described as a current price or quotation" in x for x in d["answer"]["limitations"]) >= 1
    assert "currently offers" not in d["answer"]["answer"] and "quoted" not in d["answer"]["answer"]
    # A model answer that labels the price correctly is kept.
    text = ("ABC Fashion Traders: ₹300 historical purchase price, not a current quotation; its lead time is an "
            "assumed default.")
    model({"summary": text, "findings": [], "recommendations": []}, {"answer": text, "reasoning_summary": "x"})
    d = ask(client, manager_h)
    assert d["mode"] == "llm", d["answer"]["limitations"]
    assert repl(d)["summary"] == text and text in d["answer"]["answer"]
    assert any(f.startswith("ABC Fashion Traders:") for f in repl(d)["findings"])   # evidence still shown


# ---------- lowest price vs lowest feasible ----------
def test_cheaper_supplier_that_is_late_is_shown_separately(client, manager_h, shop, db):
    patch_supplier(client, manager_h, shop["sunrise"], "Sunrise Garments Pvt Ltd", lead_time_days=60)
    patch_supplier(client, manager_h, shop["abc"], "ABC Fashion Traders", lead_time_days=1)
    set_stock(client, manager_h, db, shop["variant"], 1)
    d = ask(client, manager_h)
    so = options(d)
    assert so["required_date"], so                        # a stock-out is projected inside the look-ahead window
    sun, abc = row(so, "Sunrise"), row(so, "ABC")
    assert (sun["feasibility"], abc["feasibility"]) == ("can't meet date", "can meet date")
    # Both prices are historical: the cheapest and the one that can meet the date are reported separately, and
    # neither is recommended (no current quotation).
    assert (so["lowest_price"], so["lowest_feasible"], so["recommended"]) == (
        "Sunrise Garments Pvt Ltd", "ABC Fashion Traders", None)
    f = repl(d)["findings"]
    assert any(x.startswith("Sunrise Garments Pvt Ltd: ₹280") and "lead time 60 days (recorded)" in x
               and "cannot meet the required date" in x for x in f)
    assert any(x.startswith("ABC Fashion Traders: ₹300") and "lead time 1 days (recorded)" in x
               and "can meet the required date" in x for x in f)
    assert ("Lowest price (historical purchase price, reference only): Sunrise Garments Pvt Ltd; lowest current "
            "quotation: none; lowest that can meet the date: ABC Fashion Traders (historical price); recommended: "
            "none (price confirmation required).") in f


# ---------- price list vs history, MOQ, exclusions ----------
def test_price_list_takes_precedence_and_both_sources_are_shown_with_moq(client, manager_h, shop, db):
    r = client.post(f"{API}/suppliers/{shop['abc']}/prices", headers=manager_h, json={
        "variant_id": shop["variant"], "unit_price": "310", "min_order_qty": "50",
        "valid_from": str(today_local() - timedelta(days=1))})
    assert r.status_code == 201, r.text
    set_stock(client, manager_h, db, shop["variant"], 0)                  # an order is needed
    d = ask(client, manager_h)
    abc = row(options(d), "ABC")
    assert (abc["price_source"], abc["unit_price"], abc["price_type"]) == ("price_list_variant", "310",
                                                                         "current price list")
    assert abc["purchase_history_price"]["unit_price"] == "300" and abc["min_order_qty"] == "50"
    assert abc["moq"] and abc["moq"]["min_order_qty"] == "50"
    line = next(x for x in repl(d)["findings"] if x.startswith("ABC Fashion Traders:"))
    assert f"₹310 current price list (variant, valid from {today_local() - timedelta(days=1)})" in line
    assert "also ₹300 historical purchase price" in line and "not used" in line
    assert f"minimum order 50: ordering 50 adds {abc['moq']['extra_units']} units" in line and "a manager decides" in line


def test_expired_price_list_and_old_purchase_are_excluded_with_reasons(client, manager_h, shop):
    exp = client.post(f"{API}/suppliers", headers=manager_h, json={"name": "Expired Lists Co"}).json()
    client.post(f"{API}/suppliers/{exp['id']}/prices", headers=manager_h, json={
        "variant_id": shop["variant"], "unit_price": "250",
        "valid_from": str(today_local() - timedelta(days=60)), "valid_until": str(today_local() - timedelta(days=1))})
    old = client.post(f"{API}/suppliers", headers=manager_h, json={"name": "Old Purchase Ltd"}).json()
    r = client.post(f"{API}/purchases", headers=manager_h, json={
        "supplier_id": old["id"], "purchase_date": str(today_local() - timedelta(days=200)),
        "items": [{"variant_id": shop["variant"], "quantity": "1", "unit_cost": "260"}]})
    assert r.status_code == 201, r.text
    d = ask(client, manager_h)
    so = options(d)
    assert not row(so, "Expired")["eligible"] and "expired" in row(so, "Expired")["exclusion_reasons"][0]
    assert not row(so, "Old Purchase")["eligible"] and "days old (max 180)" in row(so, "Old Purchase")[
        "exclusion_reasons"][0]
    f = repl(d)["findings"]
    assert any(x.startswith("Expired Lists Co: excluded (variant price list expired") for x in f)
    assert any(x.startswith("Old Purchase Ltd: excluded (purchase history from") for x in f)
    assert "Unit price" not in json.dumps(row(so, "Expired"))              # no price invented for excluded rows


def test_no_price_information_at_all(client, manager_h, shop, db, model):
    p = client.post(f"{API}/products", headers=manager_h, json={
        "style_code": "NEW-1", "name": "New Kurta", "mrp": "999", "selling_price": "999", "cost_price": "400"}).json()
    sku = client.post(f"{API}/products/{p['id']}/variants", headers=manager_h,
                      json={"sizes": ["M"], "colors": ["Blue"]}).json()[0]["sku"]
    q = f"Compare suppliers for SKU {sku}"
    d = ask(client, manager_h, q)
    assert options(d)["suppliers"] == []
    assert repl(d)["findings"][0] == (f"Supplier comparison for {sku}: No supplier can be recommended: no price "
                                      "information for this item.")
    # Saying so honestly is accepted.
    honest = f"No supplier data is available for {sku}: no supplier has a price for it."
    model({"summary": honest, "findings": [], "recommendations": []}, {"answer": honest, "reasoning_summary": "x"})
    d = ask(client, manager_h, q)
    assert d["mode"] == "llm", d["answer"]["limitations"]


def test_supplier_options_reads_only(db, shop):
    before = snapshot(db)
    so = T.run_tool(db, "replenishment", "supplier_options", {"sku": SKU})
    assert {r["supplier"] for r in so["suppliers"]} == {"ABC Fashion Traders", "Sunrise Garments Pvt Ltd"}
    assert snapshot(db) == before


# ---------- evidence unit checks ----------
EV = {"supplier_options": {"sku": SKU, "suppliers": [
    {"supplier": "ABC Fashion Traders", "eligible": True, "price_type": "historical purchase price (not a current "
     "quotation)", "price_date": "2026-12-14", "feasibility": "can't meet date", "arrival_date": "2026-12-31"},
    {"supplier": "Sunrise Garments Pvt Ltd", "eligible": True, "price_type": "current price list",
     "price_date": "2026-12-01", "feasibility": "can meet date", "arrival_date": "2026-12-20"},
    {"supplier": "Old Purchase Ltd", "eligible": False, "exclusion_reasons": ["too old"]}]}}


@pytest.mark.parametrize("text,ok", [
    (EXACT, False),
    ("No suppliers are available for this SKU.", False),
    ("The lowest price cannot be determined.", False),
    ("ABC Fashion Traders currently offers ₹300.", False),
    ("ABC Fashion Traders quoted ₹300 last week.", False),
    ("ABC Fashion Traders: ₹300 historical purchase price, not a current quotation.", True),
    ("Sunrise Garments Pvt Ltd offers a current price list price.", True),          # it does have a price list
    ("ABC Fashion Traders can meet the required date.", False),
    ("ABC Fashion Traders cannot meet the required date.", True),
    ("Sunrise Garments Pvt Ltd cannot deliver in time.", False),
    ("Sunrise Garments Pvt Ltd can meet the date, while ABC Fashion Traders arrives too late.", True),
    ("The 14-day lead time is an assumption.", True),
    ("No supplier can be recommended for the order.", True),                         # not a "no data" claim
])
def test_supplier_claims_are_checked(text, ok):
    assert (Evidence.from_data(EV).check(text) == []) is ok


def test_supplier_checks_do_not_apply_without_supplier_rows():
    empty = Evidence.from_data({"supplier_options": {"sku": SKU, "suppliers": []}})
    assert empty.check(EXACT) == []
    assert Evidence.from_data({}).check(EXACT) == []
