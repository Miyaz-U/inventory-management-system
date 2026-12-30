"""Regression tests for the manual-test defects of the unified assistant (UAI-01…06): tool selection follows what the
question asks, explicit exclusions are respected, no recommendations or sales appear unasked, the low-stock list
is exactly the database's (stock strictly below the reorder level, selected store), truncated lists are never
presented as complete, and access rules are unchanged. Fake models only."""

import re
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.models import Product, ProductVariant
from app.services import queries
from tests.test_ai import store, use_llm  # noqa: F401 - fixtures
from tests.test_ai_transfers import s  # noqa: F401 - fixtures
from tests.test_replenishment_transfers import built, scenario, stores  # noqa: F401 - fixtures

API = "/api/v1"
SCENARIO_A = "What is the current overall stock summary across the stores?"
SCENARIO_B = ("What is the current stock summary for the selected store? Include stock value, total units, active "
              "variants, low-stock variants, and out-of-stock variants.")
SCENARIO_C = ("List only the products whose current stock is below their reorder level. For each product, show its "
              "SKU, current stock, and reorder level. Do not include sales analysis or recommendations.")
SALES_TOOLS = {"sales_summary", "top_products", "sales_by_category", "sales_by_size_color", "daily_trend",
               "payment_mix", "demand_signals"}
INVENTORY_TOOLS = {"stock_summary", "low_stock_items", "stock_by_category", "variant_stock", "dead_stock",
                   "inventory_position", "recent_movements"}
SALES_TEXT = re.compile(r"\b(?:sales?|sold|revenue|best[- ]sell\w*|bills?)\b", re.I)


@pytest.fixture
def unified(monkeypatch):
    monkeypatch.setattr(get_settings(), "ai_engine", "unified")


@pytest.fixture
def levels(client, db, manager_h, store):  # noqa: F811
    """Boundaries: TEE1-BLA-S 4 < 5 (low), TEE1-BLA-M 7 = 7 (not low), JKT1-BLA-L 7 > 2; two new variants with no
    stock: TEE1-WHI-S reorder 3 (low), TEE1-WHI-M reorder 0 (out of stock, not low)."""
    pid = db.get(ProductVariant, store["TEE1-BLA-S"]).product_id
    r = client.post(f"{API}/products/{pid}/variants", headers=manager_h, json={"sizes": ["S", "M"], "colors": ["White"]})
    assert r.status_code == 201, r.text
    for sku, lvl in (("TEE1-BLA-S", 5), ("TEE1-BLA-M", 7), ("JKT1-BLA-L", 2), ("TEE1-WHI-S", 3), ("TEE1-WHI-M", 0)):
        db.scalar(select(ProductVariant).where(ProductVariant.sku == sku)).reorder_level = Decimal(lvl)
    db.commit()
    return {"TEE1-BLA-S", "TEE1-WHI-S"}


def ask(client, h, q):
    r = client.post(f"{API}/ai/ask", json={"question": q}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def tools(out) -> list[str]:
    return [t["tool"] for t in out["trace"] if t.get("tool")]


def shown(out) -> str:
    a = out["answer"]
    return " ".join([a["answer"], *a["findings"], *a["recommendations"]])


# ---------------------------------------------------------------- UAI-01 tool selection


def test_inventory_only_questions_run_no_sales_tools(client, manager_h, store, unified):  # noqa: F811
    for q in (SCENARIO_A, SCENARIO_B):
        out = ask(client, manager_h, q)
        assert tools(out) == ["stock_summary"], q  # every figure asked for is in stock_summary
        assert [r["agent"] for r in out["answer"]["agent_results"]] == ["inventory"]
        assert not SALES_TEXT.search(shown(out)), q
    figures = out["answer"]["key_figures"]
    assert set(figures) >= {"Stock value (cost)", "Units in stock", "Low-stock variants", "Out of stock"}


def test_low_stock_only_question_runs_the_low_stock_tool_alone(client, manager_h, levels, unified):
    out = ask(client, manager_h, SCENARIO_C)
    assert tools(out) == ["low_stock_items"]
    assert next(t for t in out["trace"] if t.get("tool"))["args"] == {"limit": 50}  # the whole list, not 10


def test_sales_only_question_runs_no_inventory_tools(client, manager_h, store, unified):  # noqa: F811
    out = ask(client, manager_h, "What are total sales in the last 7 days?")
    assert set(tools(out)) <= SALES_TOOLS and "sales_summary" in tools(out)
    assert [r["agent"] for r in out["answer"]["agent_results"]] == ["sales"]


def test_mixed_question_uses_both_capabilities(client, manager_h, store, unified):  # noqa: F811
    out = ask(client, manager_h, "Show stock and sales for this month")
    assert set(tools(out)) & INVENTORY_TOOLS and set(tools(out)) & SALES_TOOLS
    assert [r["agent"] for r in out["answer"]["agent_results"]] == ["inventory", "sales"]


def test_overview_question_still_covers_stock_and_sales(client, manager_h, store, unified):  # noqa: F811
    out = ask(client, manager_h, "How is the business doing overall?")
    assert [r["agent"] for r in out["answer"]["agent_results"]] == ["inventory", "sales"]


# ---------------------------------------------------------------- UAI-02/04 instructions and recommendations


def test_exclusions_and_list_only_are_respected_without_a_model(client, manager_h, levels, unified):
    out = ask(client, manager_h, SCENARIO_C)
    a = out["answer"]
    assert a["recommendations"] == [] and a["findings"] == []
    assert not SALES_TEXT.search(shown(out))
    assert a["answer"].startswith("2 product variant(s) are strictly below their reorder level")
    assert a["key_figures"] == {"Below reorder level": "2"}


@pytest.mark.parametrize("reply,why", [
    ("You should reorder these variants soon.", "recommendations the question asked to leave out"),
    ("Sales were steady this month for these items.", "sales the question asked to leave out"),
])
def test_model_answer_ignoring_an_exclusion_falls_back(client, manager_h, levels, unified, use_llm,  # noqa: F811
                                                       reply, why):
    use_llm([{"answer": reply, "reasoning_summary": "x"}])
    out = ask(client, manager_h, SCENARIO_C)
    assert out["mode"] == "fallback" and any(why in x for x in out["answer"]["limitations"])
    assert reply not in out["answer"]["answer"] and out["answer"]["recommendations"] == []


def test_model_answer_within_the_exclusions_is_used_after_the_calculated_list(client, manager_h, levels, unified,
                                                                              use_llm):  # noqa: F811
    llm = use_llm([{"answer": "These are the variants below their reorder level.", "reasoning_summary": "x"}])
    out = ask(client, manager_h, SCENARIO_C)
    assert out["mode"] == "llm" and len(llm.calls) == 1  # no planning call for a clear question
    a = out["answer"]["answer"]
    assert a.startswith("2 product variant(s) are strictly below") and a.endswith("below their reorder level.")


def test_inventory_answer_has_no_sales_recommendations(client, manager_h, levels, unified):
    out = ask(client, manager_h, "Which items are low on stock?")
    assert out["answer"]["recommendations"]  # low-stock advice from the records is relevant here
    assert all("well stocked in its popular sizes" not in r for r in out["answer"]["recommendations"])
    assert not set(tools(out)) & SALES_TOOLS


NOTICE = "The AI Assistant cannot combine figures across stores (cross-store totals are not supported)."
SWITCH = "select it at the top of the page"


def notes(out) -> str:
    return " ".join(out["answer"]["limitations"])


def test_cross_store_question_from_a_single_store_manager(client, manager_h, store, unified):  # noqa: F811
    out = ask(client, manager_h, SCENARIO_A)
    a = out["answer"]
    assert a["answer"].startswith(NOTICE + " The figures below are for the selected store, My Fashion Store, only; "
                                  "they are not all-store totals. Stock is worth")
    assert next(iter(a["key_figures"].items())) == ("Figures for", "My Fashion Store (selected store only)")
    assert "Figures are for the selected store (My Fashion Store) only" in notes(out)
    assert SWITCH not in notes(out) and "Switch the store" not in shown(out)  # nothing to switch to
    assert tools(out) == ["stock_summary"]  # one store's figures; no other store is read


def test_cross_store_question_from_an_administrator(client, s, unified):  # noqa: F811
    out = ask(client, s["admin_main"], SCENARIO_A)
    main = s["main_name"]
    assert out["answer"]["answer"].startswith(NOTICE + f" The figures below are for the selected store, {main}, only")
    assert SWITCH in notes(out)  # an administrator can select another store
    assert "Alpha Store" not in shown(out) and "Beta Store" not in shown(out)  # no other store's figures or names


def test_switch_advice_follows_the_managers_own_store_access(client, db, s, admin_h, login, unified):  # noqa: F811
    alp = ask(client, s["alpmgr"], SCENARIO_A)  # Alpha's manager: one store
    assert "The figures below are for the selected store, Alpha Store, only" in alp["answer"]["answer"]
    assert SWITCH not in notes(alp)
    st = s["stores"]
    r = client.post(f"{API}/users", headers=admin_h, json={"username": "twomgr", "full_name": "Two", "role": "manager",
                                                           "password": "password123",
                                                           "store_ids": [st["ALP"].id, st["BET"].id]})
    assert r.status_code == 201, r.text
    two = ask(client, {**login("twomgr"), "X-Store-Id": str(st["ALP"].id)}, SCENARIO_A)
    assert SWITCH in notes(two)
    assert "Beta Store" not in shown(two)  # still Alpha's figures only
    r = client.post(f"{API}/ai/ask", json={"question": SCENARIO_A},  # access unchanged: MAIN is not theirs
                    headers={**login("twomgr"), "X-Store-Id": str(st["MAIN"].id)})
    assert r.status_code == 403


@pytest.mark.parametrize("reply", [
    "Across all stores, stock is worth ₹5,400 at cost.",
    "The combined stock value for our stores is ₹5,400.",
    "Stock across the stores totals 18 units.",
])
def test_model_answer_claiming_combined_figures_falls_back(client, manager_h, store, unified, use_llm,  # noqa: F811
                                                           reply):
    use_llm([{"answer": reply, "reasoning_summary": "x"}])
    out = ask(client, manager_h, SCENARIO_A)
    assert out["mode"] == "fallback" and reply not in out["answer"]["answer"]
    assert "presented the selected store's figures as combined across stores" in notes(out)
    assert out["answer"]["answer"].startswith(NOTICE)  # the built-in answer, with the notice first


def test_combined_claim_is_rejected_for_any_stock_question(client, manager_h, store, unified, use_llm):  # noqa: F811
    use_llm([{"answer": "Across all stores, stock is worth ₹5,400 at cost.", "reasoning_summary": "x"}])
    out = ask(client, manager_h, SCENARIO_B)  # a selected-store question: a combined claim is still false
    assert out["mode"] == "fallback" and "Across all stores" not in out["answer"]["answer"]


def test_model_answer_stating_the_limitation_is_used(client, manager_h, store, unified, use_llm):  # noqa: F811
    reply = "These figures cover this store only; stores are not combined."
    use_llm([{"answer": reply, "reasoning_summary": "x"}])
    out = ask(client, manager_h, SCENARIO_A)
    assert out["mode"] == "llm" and out["answer"]["answer"].startswith(NOTICE)
    assert out["answer"]["answer"].endswith(reply)


def test_legacy_engine_cross_store_answer_is_unchanged(client, manager_h, store):  # noqa: F811
    out = ask(client, manager_h, SCENARIO_A)  # AI_ENGINE=legacy: no notice added
    assert NOTICE not in out["answer"]["answer"] and out["agents"] == ["inventory", "sales"]


# ---------------------------------------------------------------- UAI-05 low-stock correctness


def test_low_stock_list_is_exactly_the_databases(client, db, manager_h, levels, unified):
    out = ask(client, manager_h, SCENARIO_C)
    sid = client.get(f"{API}/stores", headers=manager_h).json()[0]["id"]
    q = queries.qty_expr(sid)
    rows = db.execute(select(ProductVariant.sku, q, ProductVariant.reorder_level).join(Product).where(
        ProductVariant.is_active.is_(True), Product.is_active.is_(True), queries.low_stock_condition(sid))).all()
    assert {r[0] for r in rows} == levels  # strictly below; equal (7 = 7) and 0 with level 0 are not low
    text = out["answer"]["answer"]
    for sku, stock, lvl in rows:
        assert f"{sku} (" in text and f"stock {Decimal(stock).normalize()}, reorder level {Decimal(lvl).normalize()}" \
            in text
    for not_low in ("TEE1-BLA-M", "TEE1-WHI-M", "JKT1-BLA-L"):
        assert not_low not in text
    summary = ask(client, manager_h, SCENARIO_B)["answer"]["key_figures"]
    # The same definition in stock_summary; out of stock (stock <= 0) is a separate count: TEE1-WHI-S and -M.
    assert summary["Low-stock variants"] == "2" and summary["Out of stock"] == "2"


# ---------------------------------------------------------------- UAI-06 truncation


def test_partial_variant_list_is_never_presented_as_complete(client, manager_h, store, unified, use_llm):  # noqa: F811
    p = client.post(f"{API}/products", headers=manager_h, json={
        "style_code": "SCF-9", "name": "Scarf", "mrp": "300", "selling_price": "300", "cost_price": "100"}).json()
    r = client.post(f"{API}/products/{p['id']}/variants", headers=manager_h, json={
        "sizes": ["XS", "S", "M", "L", "XL", "XXL"],
        "colors": ["Red", "Blue", "Green", "Black", "White", "Grey", "Pink", "Navy", "Beige"]})
    assert r.status_code == 201, r.text
    q = "List all variants with their stock"
    out = ask(client, manager_h, q)
    assert tools(out) == ["variant_stock"]
    total = out["answer"]["agent_results"][0]["data"]["variant_stock"]["total"]
    assert total == 57 and out["answer"]["answer"].startswith(
        f"Retrieved {total} active variants (exact database values); only the first 50 are listed, so the list is "
        "incomplete.")
    use_llm([{"answer": f"All {total} variants are listed above.", "reasoning_summary": "x"}])
    out = ask(client, manager_h, q)
    assert out["mode"] == "fallback" and "All 57 variants are listed" not in out["answer"]["answer"]
    assert any("complete" in x for x in out["answer"]["limitations"])


# ---------------------------------------------------------------- access, legacy


def test_store_access_is_enforced_for_the_unified_engine(client, s, unified):  # noqa: F811
    main = str(s["stores"]["MAIN"].id)
    r = client.post(f"{API}/ai/ask", json={"question": SCENARIO_B}, headers={**s["alpmgr"], "X-Store-Id": main})
    assert r.status_code == 403  # Alpha's manager cannot select MAIN
    assert ask(client, {**s["admin_main"], "X-Store-Id": main}, SCENARIO_B)["agents"] == ["assistant"]


def test_cashier_is_denied(client, cashier_h, unified):
    assert client.post(f"{API}/ai/ask", json={"question": SCENARIO_C}, headers=cashier_h).status_code == 403


def test_legacy_engine_is_unchanged(client, manager_h, levels):
    # The four-agent graph keeps its keyword routing (unchanged by these corrections): AI_ENGINE=legacy.
    out = ask(client, manager_h, SCENARIO_C)
    assert out["agents"] == ["inventory", "sales"] and "sales_summary" in tools(out)
