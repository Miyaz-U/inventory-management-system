"""Inventory agent `variant_stock`: listing every active variant with exact database values.

Regression for a model-planned `variant_stock(query="*")` that returned no rows (the "*" was matched
literally by ILIKE) while the Stock page listed 8 active variants.
"""
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.ai import tools as T
from app.ai.evidence import Evidence
from app.ai.graph import deterministic_plan, inventory_summary
from app.api.ai import get_llm
from app.models import ProductVariant
from tests.test_ai import API, ScriptedLLM, ask, snapshot

STOCK = {"S": "5", "M": "12", "L": "25"}


@pytest.fixture
def shop(client, manager_h):
    """8 active variants with distinct stock and reorder levels, plus 1 deactivated variant."""
    made = {}
    for code, name, sizes, colors in (("KRT-1", "Cotton Kurti", ["S", "M", "L"], ["Red", "Blue"]),
                                      ("SCF-1", "Silk Scarf", ["Free"], ["Green", "Gold"]),
                                      ("OLD-1", "Retired Cap", ["Free"], ["Grey"])):
        p = client.post(f"{API}/products", headers=manager_h, json={
            "style_code": code, "name": name, "mrp": "999", "selling_price": "999", "cost_price": "400"}).json()
        for v in client.post(f"{API}/products/{p['id']}/variants", headers=manager_h,
                             json={"sizes": sizes, "colors": colors}).json():
            qty = STOCK.get(v["size"], "3" if v["color"] == "Green" else "7")
            client.post(f"{API}/inventory/stock-in", headers=manager_h,
                        json={"variant_id": v["id"], "quantity": qty, "unit_cost": "400"})
            level = "6" if v["size"] == "S" else "4"
            client.patch(f"{API}/variants/{v['id']}", headers=manager_h, json={"reorder_level": level})
            made[v["sku"]] = v
    retired = next(s for s in made if s.startswith("OLD1"))
    assert client.patch(f"{API}/variants/{made[retired]['id']}", headers=manager_h,
                        json={"is_active": False}).status_code == 200
    return {"skus": made, "retired": retired}


@pytest.fixture
def use_llm(client):
    def install(script):
        client.app.dependency_overrides[get_llm] = lambda: (ScriptedLLM(script=list(script), calls=[]), "")
    yield install
    client.app.dependency_overrides.pop(get_llm, None)


def stock_page(client, h):
    return client.get(f"{API}/inventory", headers=h, params={"page_size": 100}).json()["items"]


@pytest.mark.parametrize("query", ["*", "%", "all", "ALL", " * ", None, ""])
def test_wildcard_lists_every_active_variant_like_the_stock_page(client, manager_h, db, shop, query):
    args = {} if query is None else {"query": query}
    out = T.run_tool(db, "inventory", "variant_stock", args)
    page = stock_page(client, manager_h)
    assert len(page) == 8 and out["total"] == 8 and out["listed"] == 8 and len(out["variants"]) == 8
    assert out["query"] == "*" and out["truncated"] is False
    assert [v["sku"] for v in out["variants"]] == [v["sku"] for v in page]


def test_rows_carry_exact_database_values(db, shop):
    rows = {v["sku"]: v for v in T.run_tool(db, "inventory", "variant_stock", {"query": "*"})["variants"]}
    for v in db.scalars(select(ProductVariant).where(ProductVariant.is_active.is_(True))):
        r = rows[v.sku]
        assert (r["product"], r["color"], r["size"]) == (v.product.name, v.color, v.size)
        assert Decimal(r["stock"]) == v.stock_qty and Decimal(r["reorder_level"]) == v.reorder_level
    assert rows["KRT1-RED-L"]["stock"] == "25" and rows["KRT1-RED-S"]["reorder_level"] == "6"
    assert rows["SCF1-GRE-FREE"]["stock"] == "3" and rows["SCF1-GOL-FREE"]["stock"] == "7"


def test_inactive_variants_are_excluded(db, shop):
    listed = {v["sku"] for v in T.run_tool(db, "inventory", "variant_stock", {"query": "*"})["variants"]}
    assert shop["retired"] not in listed
    assert T.run_tool(db, "inventory", "variant_stock", {"query": shop["retired"]})["variants"] == []
    assert T.run_tool(db, "inventory", "variant_stock", {"query": "Retired Cap"})["total"] == 0


def test_specific_queries_still_filter(db, shop):
    out = T.run_tool(db, "inventory", "variant_stock", {"query": "kurti"})
    assert out["total"] == 6 and {v["product"] for v in out["variants"]} == {"Cotton Kurti"}
    assert [v["sku"] for v in T.run_tool(db, "inventory", "variant_stock", {"query": "SCF1-GOL"})["variants"]] \
        == ["SCF1-GOL-FREE"]
    assert T.run_tool(db, "inventory", "variant_stock", {"query": "*kurti*"})["total"] == 6


def test_no_match_and_empty_store_return_empty(db, client, manager_h):
    assert T.run_tool(db, "inventory", "variant_stock", {"query": "*"}) == {
        "query": "*", "total": 0, "listed": 0, "truncated": False, "variants": []}
    client.post(f"{API}/products", headers=manager_h, json={
        "style_code": "X-1", "name": "Plain", "mrp": "1", "selling_price": "1", "cost_price": "1"})
    assert T.run_tool(db, "inventory", "variant_stock", {"query": "nothing-like-this"})["variants"] == []


def test_listing_reports_truncation_honestly(db, shop):
    out = T.run_tool(db, "inventory", "variant_stock", {"query": "*", "limit": 3})
    assert (out["total"], out["listed"], out["truncated"], len(out["variants"])) == (8, 3, True, 3)


def test_deterministic_plan_lists_variants_when_asked():
    for q in ("List all active variants with exact stock", "Show stock for every SKU", "list each variant"):
        assert {"name": "variant_stock", "args": {"query": "*", "limit": 50}} in deterministic_plan("inventory", q)
    plan = deterministic_plan("inventory", "Stock of KRT1-RED-S?")
    assert {"name": "variant_stock", "args": {"query": "KRT1-RED-S", "limit": 50}} in plan
    assert all(c["name"] != "variant_stock" for c in deterministic_plan("inventory", "Which items are low on stock?"))


def test_no_llm_answer_lists_all_eight_from_the_database(client, manager_h, db, shop):
    before = snapshot(db)
    d = ask(client, manager_h, "List all active variants with their exact stock").json()
    assert d["mode"] == "deterministic" and d["agents"] == ["inventory"]
    inv = next(a for a in d["answer"]["agent_results"] if a["agent"] == "inventory")
    assert len(inv["data"]["variant_stock"]["variants"]) == 8
    f = d["answer"]["findings"]
    assert inv["summary"].startswith("Retrieved 8 active variants (exact database values); all 8 are listed.")
    assert "No inventory data found" not in d["answer"]["answer"] and "No inventory data found" not in inv["summary"]
    for sku in shop["skus"]:
        assert any(x.startswith(f"{sku} ") for x in f) == (sku != shop["retired"])
    assert "KRT1-RED-L (Cotton Kurti, Red, L): 25 in stock, reorder level 4." in f
    assert snapshot(db) == before


def test_model_wildcard_plan_returns_rows_and_invented_stock_is_rejected(client, manager_h, db, shop, use_llm):
    route = {"agents": ["inventory"], "reason": "Variant stock listing"}
    plan = {"calls": [{"name": "variant_stock", "args": {"query": "*"}}]}
    use_llm([route, plan,
             {"summary": "8 active variants; KRT1-RED-L has 25 in stock.", "findings": [], "recommendations": []},
             {"answer": "There are 8 active variants. KRT1-RED-L has 25 units.", "reasoning_summary": "variant_stock"}])
    d = ask(client, manager_h, "List all active variants using exact database values").json()
    assert d["mode"] == "llm", d["answer"]["limitations"]
    inv = next(a for a in d["answer"]["agent_results"] if a["agent"] == "inventory")
    assert inv["data"]["variant_stock"]["total"] == 8 and len(inv["data"]["variant_stock"]["variants"]) == 8
    assert "25 units" in d["answer"]["answer"]

    use_llm([route, plan,
             {"summary": "KRT1-RED-L has 40 in stock.", "findings": [], "recommendations": []},
             {"answer": "KRT1-RED-L has 40 units in stock.", "reasoning_summary": "variant_stock"}])
    d = ask(client, manager_h, "List all active variants using exact database values").json()
    assert "40" not in d["answer"]["answer"] and "40" not in " ".join(d["answer"]["findings"])
    assert any("40" in x for x in d["answer"]["limitations"])


# ---------- summary agrees with what variant_stock returned ----------
INV_ROUTE = {"agents": ["inventory"], "reason": "Variant stock listing"}


def wildcard_only(limit=None):
    return {"calls": [{"name": "variant_stock", "args": {"query": "*"} | ({"limit": limit} if limit else {})}]}


def inventory_result(d):
    return next(a for a in d["answer"]["agent_results"] if a["agent"] == "inventory")


def test_built_in_summary_states_found_none_and_truncated(db, shop, client, manager_h):
    found = inventory_summary({"variant_stock": T.run_tool(db, "inventory", "variant_stock", {"query": "*"})})
    assert found.summary == "Retrieved 8 active variants (exact database values); all 8 are listed."
    assert len(found.findings) == 8 and "KRT1-RED-L (Cotton Kurti, Red, L): 25 in stock, reorder level 4." \
        in found.findings

    none = inventory_summary({"variant_stock": T.run_tool(db, "inventory", "variant_stock", {"query": "nope"})})
    assert none.summary == "No active variants matching 'nope' were found in the database." and none.findings == []

    cut = inventory_summary({"variant_stock": T.run_tool(db, "inventory", "variant_stock",
                                                         {"query": "*", "limit": 3})})
    assert cut.summary == ("Retrieved 8 active variants (exact database values); only the first 3 are listed, "
                           "so the list is incomplete.")
    assert len(cut.findings) == 3

    both = inventory_summary({"stock_summary": T.run_tool(db, "inventory", "stock_summary", {}),
                              "variant_stock": T.run_tool(db, "inventory", "variant_stock", {"query": "*"})})
    assert both.summary.startswith("Retrieved 8 active variants") and "Stock is worth" in both.summary
    assert inventory_summary({}).summary == "No inventory data found."


def test_model_plan_with_only_variant_stock_gives_a_consistent_summary(client, manager_h, shop, use_llm):
    """The reported case: the model plans only variant_stock and its summary falls back to the built-in text."""
    use_llm([INV_ROUTE, wildcard_only(), ValueError("model unavailable"), ValueError("model unavailable")])
    d = ask(client, manager_h, "List all active variants using exact database values").json()
    inv = inventory_result(d)
    assert inv["summary"] == "Retrieved 8 active variants (exact database values); all 8 are listed."
    assert d["answer"]["answer"].startswith("Retrieved 8 active variants")
    assert "No inventory data found" not in d["answer"]["answer"]
    assert len(inv["data"]["variant_stock"]["variants"]) == 8


def test_genuinely_empty_result_is_reported_as_not_found(client, manager_h, use_llm):
    use_llm([INV_ROUTE, wildcard_only(), ValueError("x"), ValueError("x")])
    d = ask(client, manager_h, "List all active variants").json()
    inv = inventory_result(d)
    assert inv["summary"] == "No active variants were found in the database."
    assert inv["data"]["variant_stock"] == {"query": "*", "total": 0, "listed": 0, "truncated": False, "variants": []}
    assert inv["findings"] == []


def test_truncated_result_is_reported_as_incomplete(client, manager_h, shop, use_llm):
    use_llm([INV_ROUTE, wildcard_only(limit=5), ValueError("x"), ValueError("x")])
    d = ask(client, manager_h, "List all active variants").json()
    inv = inventory_result(d)
    assert inv["summary"] == ("Retrieved 8 active variants (exact database values); only the first 5 are listed, "
                              "so the list is incomplete.")
    assert len(inv["data"]["variant_stock"]["variants"]) == 5 and inv["data"]["variant_stock"]["truncated"] is True


@pytest.mark.parametrize("claim", [
    "No inventory data found.", "No stock records are available.", "Variant data is unavailable.",
    "No variants were found.", "No matching records were returned.", "I was unable to retrieve stock levels.",
])
def test_model_empty_data_claim_is_rejected_when_rows_exist(client, manager_h, shop, use_llm, claim):
    use_llm([INV_ROUTE, wildcard_only(), {"summary": claim, "findings": [], "recommendations": []},
             {"answer": claim, "reasoning_summary": "variant_stock"}])
    d = ask(client, manager_h, "List all active variants using exact database values").json()
    inv = inventory_result(d)
    assert inv["summary"] == "Retrieved 8 active variants (exact database values); all 8 are listed."
    assert claim not in d["answer"]["answer"] and d["answer"]["answer"].startswith("Retrieved 8 active variants")
    lim = " ".join(d["answer"]["limitations"])
    assert "inventory agent summary contradicted" in lim and "supervisor summary" in lim
    assert "says no inventory records were found, but the tools returned 8" in lim


def test_empty_data_claim_is_allowed_only_when_nothing_was_returned():
    assert Evidence.from_data({"variant_stock": {"query": "*", "total": 0, "variants": []}}).check(
        "No variants were found.") == []
    assert Evidence.from_data({"variant_stock": {"query": "*", "total": 8, "variants": []}}).check(
        "No variants were found.") == ["says no inventory records were found, but the tools returned 8"]
    assert Evidence.from_data({"variant_stock": {"query": "*", "total": 8, "variants": []}}).check(
        "Retrieved 8 active variants; no low-stock items found.") == []
    assert Evidence.from_data({"sales_summary": {}}).check("No inventory data found.") == []
