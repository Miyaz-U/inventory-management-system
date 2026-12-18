"""Product-level sales accuracy: product-ranking questions are answered from the top_products records, store-wide
totals (sales_summary) are never attributed to a product, and missing product data is reported as unverifiable.
Fake models only.

Store fixture (tests.test_ai.store): Classic Tee sold 5 units for ₹3,495; Bomber Jacket sold 1 unit for ₹3,999.
So the top product by revenue (Bomber Jacket) differs from the top product by units (Classic Tee). Store-wide:
gross ₹7,494, 3 bills, 6 items."""
import json

import pytest
from sqlalchemy import select

from app.ai import tools as T
from app.ai.evidence import Evidence, ranking_basis
from app.ai.graph import product_ranking_statement
from app.api.ai import get_llm
from app.models import SaleItem
from app.services import queries
from tests.test_ai import API, ScriptedLLM, ask, snapshot, store  # noqa: F401  (store is a fixture)

REV_Q = "Which product generated the highest sales revenue in the last 30 days?"
QTY_Q = "What are the best selling products in the last 30 days?"
TOP_REVENUE = ("Highest revenue from a single product in the last 30 day(s): Bomber Jacket (₹3,999 revenue from 1 "
               "unit(s) sold).")
FULL_REVENUE = (f"{TOP_REVENUE} Product revenue is net revenue: the value of its bill lines after discounts, minus "
                "refunds processed in the period; store-wide totals are reported separately.")
XYZ = "Product XYZ, ₹7,494, 6, 3"  # the reported failure: aggregate figures presented as a product's


@pytest.fixture
def model(client):
    def install(fn):
        llm = ScriptedLLM(script=[fn] * 12, calls=[])
        client.app.dependency_overrides[get_llm] = lambda: (llm, "")
        return llm
    yield install
    client.app.dependency_overrides.pop(get_llm, None)


def fake(route=("sales",), plan=None, sales=None, final=None):
    """Fake model answering by the requested schema."""
    def answer(messages):
        system = messages[0].content
        if '"agents"' in system:
            return {"agents": list(route), "reason": "test route"}
        if '"calls"' in system:
            return {"calls": plan if plan is not None else [{"name": "sales_summary", "args": {"days": 30}}]}
        if '"answer"' in system:
            return final or {"answer": XYZ, "reasoning_summary": "From the sales data."}
        if "Sales Intelligence" in system:
            return sales or {"summary": XYZ, "findings": [], "recommendations": []}
        return {"summary": "Stock is summarised in the findings.", "findings": [], "recommendations": []}
    return lambda m: json.dumps(answer(m))


def sales_calls(d):
    return [t for t in d["trace"] if t.get("tool") and t["step"] == "sales_agent"]


def agent(a, name):
    return next(r for r in a["agent_results"] if r["agent"] == name)


# ---------- the tool and its database query ----------
def test_top_products_ranks_by_quantity_or_revenue_from_the_database(db, store):  # noqa: F811
    by_qty = T.run_tool(db, "sales", "top_products", {"days": 30})
    by_rev = T.run_tool(db, "sales", "top_products", {"days": 30, "by": "revenue"})
    assert by_qty["ranked_by"] == "quantity" and by_rev["ranked_by"] == "revenue"
    assert [(p["name"], p["quantity"], p["revenue"]) for p in by_qty["products"]] == [
        ("Classic Tee", "5", "3495.00"), ("Bomber Jacket", "1", "3999.00")]
    assert [p["name"] for p in by_rev["products"]] == ["Bomber Jacket", "Classic Tee"]
    assert "minus refunds processed in the period" in by_rev["revenue_basis"]
    with pytest.raises(ValueError):
        T.run_tool(db, "sales", "top_products", {"by": "margin"})
    # The dashboard / report ranking (default) is unchanged: by units.
    assert [r["name"] for r in queries.top_products(db, queries.today_local(), queries.today_local())] == [
        "Classic Tee", "Bomber Jacket"]


@pytest.mark.parametrize("q,basis", [
    (REV_Q, "revenue"),
    ("Top 5 products by sales this month", "revenue"),
    ("Which item earned the most?", "revenue"),
    (QTY_Q, "quantity"),
    ("Which product sold the most units?", "quantity"),
    ("Show our best sellers", "quantity"),
    ("How are sales this month?", None),
    ("Which products are low on stock?", None),
    ("Which variants have the lowest stock?", None),
])
def test_product_ranking_questions_are_recognised(q, basis):
    assert ranking_basis(q) == basis


# ---------- deterministic path (no model) ----------
def test_revenue_ranking_question_uses_top_products_by_revenue(client, manager_h, store, db):  # noqa: F811
    before = snapshot(db)
    d = ask(client, manager_h, REV_Q).json()
    a = d["answer"]
    assert d["mode"] == "deterministic"
    tp = [t for t in sales_calls(d) if t["tool"] == "top_products"]
    assert tp and tp[0]["args"]["by"] == "revenue" and tp[0]["status"] == "ok"
    assert a["answer"].startswith(TOP_REVENUE)                      # the ranking answers the question first
    assert agent(a, "sales")["findings"][0] == FULL_REVENUE
    # Store-wide totals are labelled as such, separately from the product ranking.
    assert "Store-wide over the last 30 day(s): gross sales ₹7,494, refunds ₹0, net sales (gross minus refunds) " \
           "₹7,494, from 3 bills and 6 items sold before returns" in a["answer"]
    assert snapshot(db) == before


def test_quantity_ranking_question_uses_units(client, manager_h, store):  # noqa: F811
    d = ask(client, manager_h, QTY_Q).json()
    assert [t["args"].get("by") for t in sales_calls(d) if t["tool"] == "top_products"] == ["quantity"]
    assert d["answer"]["answer"].startswith(
        "Best-selling product by units in the last 30 day(s): Classic Tee (5 unit(s) sold, ₹3,495 revenue).")


def test_non_ranking_sales_question_is_unchanged(client, manager_h, store):  # noqa: F811
    d = ask(client, manager_h, "How are sales this month?").json()
    tp = [t for t in sales_calls(d) if t["tool"] == "top_products"]
    assert tp and "by" not in tp[0]["args"]                         # same plan as before
    assert not any(x.startswith(("Highest revenue", "Best-selling product")) for x in d["answer"]["findings"])


def test_no_product_sales_gives_no_ranking(client, manager_h):
    p = client.post(f"{API}/products", headers=manager_h, json={
        "style_code": "TEE-9", "name": "Plain Tee", "mrp": "499", "selling_price": "499", "cost_price": "200"}).json()
    client.post(f"{API}/products/{p['id']}/variants", headers=manager_h, json={"sizes": ["M"], "colors": ["White"]})
    a = ask(client, manager_h, REV_Q).json()["answer"]
    assert a["answer"].startswith("No product sales were recorded in the last 30 day(s), so there is no product "
                                  "ranking.")
    assert "Plain Tee" not in a["answer"]


def test_missing_product_data_is_reported_as_unverifiable(client, manager_h, store, monkeypatch):  # noqa: F811
    def boom(*a, **k):
        raise RuntimeError("product query unavailable")
    monkeypatch.setattr(queries, "top_products", boom)
    d = ask(client, manager_h, REV_Q).json()
    a = d["answer"]
    assert [t["status"] for t in sales_calls(d) if t["tool"] == "top_products"] == ["error"]
    assert a["answer"].startswith("Product-level sales data is not available, so the requested product ranking "
                                  "cannot be verified.")
    assert not any(n in a["answer"] for n in ("Classic Tee", "Bomber Jacket"))
    assert any("top_products failed" in x for x in a["limitations"])


# ---------- with a fake model ----------
def test_model_plan_without_top_products_gets_it_and_xyz_answer_is_rejected(client, manager_h, store, model, db):  # noqa: F811,E501
    """The reported case: the model planned only sales_summary and answered with the store-wide totals."""
    before = snapshot(db)
    model(fake())
    d = ask(client, manager_h, REV_Q).json()
    a = d["answer"]
    names = [t["tool"] for t in sales_calls(d)]
    assert names == ["top_products", "sales_summary"]                    # added, first, ranked by revenue
    assert sales_calls(d)[0]["args"]["by"] == "revenue"
    assert d["mode"] == "fallback"
    assert any("sales agent summary" in x and "names no product" in x for x in a["limitations"]), a["limitations"]
    assert any("supervisor summary" in x for x in a["limitations"])
    text = json.dumps(a)
    assert "Product XYZ" not in text
    assert a["answer"].startswith(TOP_REVENUE)
    assert snapshot(db) == before


@pytest.mark.parametrize("final,reason", [
    # Store-wide totals attributed to the right product.
    ({"answer": "Bomber Jacket generated the highest revenue: ₹7,494 from 3 bills.", "reasoning_summary": "x"},
     "not that product's own quantity or revenue"),
    # The product's own figures, but it is not the top product by revenue.
    ({"answer": "Classic Tee generated the highest revenue, ₹3,495 from 5 units.", "reasoning_summary": "x"},
     "top product by revenue"),
    # A ranking with no product from the records.
    ({"answer": "The top product generated ₹3,999 in sales.", "reasoning_summary": "x"},
     "without naming a product"),
])
def test_final_answer_contradicting_product_records_falls_back(client, manager_h, store, model, final, reason):  # noqa: F811,E501
    model(fake(plan=[{"name": "sales_summary", "args": {"days": 30}},
                     {"name": "top_products", "args": {"days": 30, "limit": 5, "by": "revenue"}}],
               sales={"summary": "Bomber Jacket earned ₹3,999 from 1 unit sold.", "findings": [],
                      "recommendations": []},
               final=final))
    d = ask(client, manager_h, REV_Q).json()
    a = d["answer"]
    assert d["mode"] == "fallback"
    assert any("supervisor summary" in x and reason in x for x in a["limitations"]), a["limitations"]
    assert a["answer"].startswith(TOP_REVENUE) and final["answer"] not in a["answer"]


def test_valid_model_answer_from_product_records_is_kept(client, manager_h, store, model):  # noqa: F811
    sales = {"summary": "Bomber Jacket earned ₹3,999 from 1 unit sold; Classic Tee sold 5 units for ₹3,495.",
             "findings": ["Store-wide net sales were ₹7,494 from 3 bills."], "recommendations": []}
    final = {"answer": "Bomber Jacket generated the highest revenue in the last 30 days: ₹3,999 from 1 unit sold. "
                       "Store-wide net sales were ₹7,494 from 3 bills.",
             "reasoning_summary": "The sales agent ranked products by revenue."}
    model(fake(sales=sales, final=final))
    d = ask(client, manager_h, REV_Q).json()
    a = d["answer"]
    assert d["mode"] == "llm", a["limitations"]
    assert agent(a, "sales")["summary"] == sales["summary"]
    assert agent(a, "sales")["findings"][0] == FULL_REVENUE               # calculated statement still leads
    assert a["answer"] == f"{FULL_REVENUE} {final['answer']}"


def test_ranking_question_routed_only_to_inventory_still_gets_sales(client, manager_h, store, model):  # noqa: F811
    model(fake(route=("inventory",)))
    d = ask(client, manager_h, REV_Q).json()
    assert "sales" in d["agents"]
    assert d["answer"]["answer"].startswith(TOP_REVENUE)


def test_model_cannot_rank_when_product_data_is_missing(client, manager_h, store, model, monkeypatch):  # noqa: F811
    monkeypatch.setattr(queries, "top_products", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    model(fake())
    a = ask(client, manager_h, REV_Q).json()["answer"]
    assert "Product XYZ" not in json.dumps(a)
    assert a["answer"].startswith("Product-level sales data is not available, so the requested product ranking "
                                  "cannot be verified.")
    # An honest model answer (no product named, says it cannot be verified) is accepted.
    model(fake(sales={"summary": "The product ranking cannot be verified: product-level data is unavailable.",
                      "findings": [], "recommendations": []},
               final={"answer": "The product ranking cannot be verified because product-level sales data is not "
                                "available. Store-wide net sales were ₹7,494.", "reasoning_summary": "x"}))
    d = ask(client, manager_h, REV_Q).json()
    assert d["mode"] == "llm", d["answer"]["limitations"]


# ---------- evidence unit checks ----------
TP = {"top_products": {"days": 30, "ranked_by": "revenue", "products": [
    {"name": "Bomber Jacket", "quantity": "1", "revenue": "3999.00"},
    {"name": "Classic Tee", "quantity": "5", "revenue": "3495.00"}]},
      "sales_summary": {"days": 30, "gross_sales": "7494.00", "net_sales": "7494.00", "refunds": "0.00",
                        "bills": 3, "items_sold": "6"}}


@pytest.mark.parametrize("text,ok", [
    ("Bomber Jacket earned ₹3,999 from 1 unit.", True),
    ("Bomber Jacket is the top product by revenue in the last 30 days.", True),
    ("Classic Tee sold 5 units, worth ₹3,495; Bomber Jacket sold 1 for ₹3,999.", True),
    ("Store-wide gross sales were ₹7,494 from 3 bills.", True),                # aggregates, no product named
    ("Bomber Jacket earned ₹7,494.", False),                                     # store-wide total as a product's
    ("Classic Tee sold 6 items.", False),                                       # store-wide items as a product's
    ("Classic Tee generated the highest revenue.", False),                      # wrong top product
    ("Classic Tee is the best-selling product by units.", True),                # different basis: not checked
    ("The best seller was Product XYZ with ₹7,494.", False),                    # invented name
    ("Bomber Jacket is in stock.", True),                                       # no sales claim
])
def test_product_claims_are_checked_against_records(text, ok):
    assert (Evidence.from_data(TP).check(text) == []) is ok


def test_check_ranking_requires_a_ranked_product_or_an_honest_gap():
    ev = Evidence.from_data(TP)
    assert ev.check_ranking("revenue", XYZ)
    assert ev.check_ranking("revenue", "Bomber Jacket earned ₹3,999.") == []
    assert ev.check_ranking(None, XYZ) == []                                    # not a ranking question
    missing = Evidence.from_data({"sales_summary": TP["sales_summary"]})
    assert missing.check_ranking("revenue", XYZ)
    assert missing.check_ranking("revenue", "The product ranking cannot be verified.") == []
    empty = Evidence.from_data({"top_products": {"days": 30, "ranked_by": "revenue", "products": []}})
    assert empty.check_ranking("revenue", "No product sales were recorded in the period.") == []
    assert empty.check_ranking("revenue", XYZ)


def test_ranking_statement_reports_ties_and_gaps():
    tie = {"top_products": {"days": 7, "ranked_by": "revenue", "products": [
        {"name": "A Shirt", "quantity": "2", "revenue": "1000.00"},
        {"name": "B Shirt", "quantity": "1", "revenue": "1000.00"},
        {"name": "C Shirt", "quantity": "9", "revenue": "900.00"}]}}
    assert product_ranking_statement(tie, "revenue").startswith(
        "Tied for highest revenue from a single product in the last 7 day(s): A Shirt (₹1,000 revenue from 2 unit(s) "
        "sold); B Shirt (₹1,000 revenue from 1 unit(s) sold).")
    assert product_ranking_statement({}, "revenue") == (
        "Product-level sales data is not available, so the requested product ranking cannot be verified.")


def test_refunded_sale_keeps_gross_net_and_refunds_distinct(client, manager_h, store, db):  # noqa: F811
    """A full return lowers net sales (store-wide) and removes the product's net units and net revenue."""
    line = db.scalar(select(SaleItem).where(SaleItem.sku == "JKT1-BLA-L"))
    r = client.post(f"{API}/sales/{line.sale_id}/returns", headers=manager_h, json={
        "items": [{"sale_item_id": line.id, "quantity": "1"}], "reason": "Too big"})
    assert r.status_code == 201, r.text
    ss = T.run_tool(db, "sales", "sales_summary", {"days": 30})
    assert (ss["gross_sales"], ss["refunds"], ss["net_sales"]) == ("7494.00", "3999.00", "3495.00")
    jk = next(p for p in T.run_tool(db, "sales", "top_products", {"days": 30, "by": "revenue"})["products"]
              if p["name"] == "Bomber Jacket")
    assert (jk["quantity"], jk["revenue"]) == ("0", "0.00")  # a fully returned sale keeps no revenue
    a = ask(client, manager_h, REV_Q).json()["answer"]
    assert "gross sales ₹7,494, refunds ₹3,999, net sales (gross minus refunds) ₹3,495" in a["answer"]
    assert "minus refunds processed in the period" in a["answer"]
