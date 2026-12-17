"""Low stock is strictly `stock < reorder_level` everywhere (stock equal to the reorder level is NOT low).

Mirrors the reported case: TSH100-BLA-S with stock 5 and reorder level 5 was listed as low stock by the
Inventory Intelligence Agent ("Total low: 1") while its explanation said stock equals the level.
"""
import pytest
from sqlalchemy import select

from app.ai import tools as T
from app.ai.evidence import CLAIMS, NOT_ORDER_RE, ORDER_RE, Evidence
from app.api.ai import get_llm
from app.models import ProductVariant
from tests.test_ai import API, ScriptedLLM, ask, snapshot

BELOW, EQUAL, ABOVE = "TSH100-BLA-M", "TSH100-BLA-S", "TSH100-BLA-L"
STOCK = {BELOW: "4", EQUAL: "5", ABOVE: "6"}  # every reorder level is 5


@pytest.fixture
def tees(client, manager_h):
    p = client.post(f"{API}/products", headers=manager_h, json={
        "style_code": "TSH-100", "name": "Basic Tee", "mrp": "599", "selling_price": "599", "cost_price": "250"}).json()
    variants = client.post(f"{API}/products/{p['id']}/variants", headers=manager_h,
                           json={"sizes": ["S", "M", "L"], "colors": ["Black"], "reorder_level": "5"}).json()
    assert {v["sku"] for v in variants} == set(STOCK)
    for v in variants:
        assert client.post(f"{API}/inventory/stock-in", headers=manager_h,
                           json={"variant_id": v["id"], "quantity": STOCK[v["sku"]], "unit_cost": "250"}).status_code == 200
    return variants


@pytest.fixture
def use_llm(client):
    def install(script):
        client.app.dependency_overrides[get_llm] = lambda: (ScriptedLLM(script=list(script), calls=[]), "")
    yield install
    client.app.dependency_overrides.pop(get_llm, None)


def test_database_values_are_the_three_boundary_cases(db, tees):
    got = {v.sku: (str(v.stock_qty.normalize()), str(v.reorder_level.normalize()))
           for v in db.scalars(select(ProductVariant))}
    assert got == {BELOW: ("4", "5"), EQUAL: ("5", "5"), ABOVE: ("6", "5")}


def test_ai_low_stock_tool_includes_only_stock_below_the_level(db, tees):
    out = T.run_tool(db, "inventory", "low_stock_items", {"limit": 10})
    assert [i["sku"] for i in out["items"]] == [BELOW]
    assert out["total_low"] == 1 and out["_skus"] == [BELOW]
    assert T.run_tool(db, "inventory", "stock_summary", {})["low_stock_variants"] == 1


def test_every_low_stock_endpoint_uses_the_same_rule(client, manager_h, tees):
    assert [v["sku"] for v in client.get(f"{API}/inventory/low-stock", headers=manager_h).json()] == [BELOW]
    listed = client.get(f"{API}/inventory", headers=manager_h, params={"low_only": True}).json()["items"]
    assert [v["sku"] for v in listed] == [BELOW]
    report = client.get(f"{API}/reports/low-stock", headers=manager_h).json()
    assert [r["sku"] for r in report["rows"]] == [BELOW] and report["totals"] == {"variants": 1}
    assert report["rows"][0]["shortfall"] == "1.000"
    assert client.get(f"{API}/dashboard", headers=manager_h).json()["low_stock_count"] == 1


def test_low_stock_without_order_excludes_equal_and_above(db, tees):
    rr = T.run_tool(db, "replenishment", "replenishment_recommendations", {})
    assert [x["sku"] for x in rr["low_stock_not_recommended"]] == [BELOW]
    assert rr["low_stock_not_recommended_total"] == 1


def test_inventory_agent_answer_and_evidence_agree(client, manager_h, db, tees):
    before = snapshot(db)
    d = ask(client, manager_h, "Which items are low on stock?").json()
    assert d["mode"] == "deterministic" and d["agents"] == ["inventory"]
    a = d["answer"]
    inv = next(r for r in a["agent_results"] if r["agent"] == "inventory")
    low = inv["data"]["low_stock_items"]
    assert [i["sku"] for i in low["items"]] == [BELOW] and low["total_low"] == 1
    text = " ".join([a["answer"], *a["findings"], *a["recommendations"]])
    assert "1 variants are below their reorder level" in a["answer"]
    assert "review the 1 variants below their reorder level" in text and f"starting with {BELOW}" in text
    assert EQUAL not in text and ABOVE not in text
    assert Evidence.from_data(*[r["data"] for r in a["agent_results"]]).check(text) == []
    assert snapshot(db) == before


def test_restock_route_does_not_reintroduce_equal_or_above(client, manager_h, tees):
    d = ask(client, manager_h, "What should I restock for the next two weeks?").json()
    a = d["answer"]
    assert "replenishment" in d["agents"]
    data = {r["agent"]: r["data"] for r in a["agent_results"]}
    assert [i["sku"] for i in data["inventory"]["low_stock_items"]["items"]] == [BELOW]
    assert [x["sku"] for x in data["replenishment"]["replenishment_recommendations"]["low_stock_not_recommended"]] \
        == [BELOW]
    texts = [a["answer"], *a["findings"], *a["recommendations"],
             *(x for r in a["agent_results"] for x in [r["summary"], *r["findings"], *r["recommendations"]])]
    recs = [*a["recommendations"], *(x for r in a["agent_results"] for x in r["recommendations"])]
    # Equal/above variants may appear in neutral facts (position, sales history) but never as low or to reorder.
    for sku in (EQUAL, ABOVE):
        assert not any(sku in x for x in recs)
        for x in texts:
            for sent in x.split(". "):
                if sku in sent:
                    assert not CLAIMS["low"].search(sent) and not ORDER_RE.search(NOT_ORDER_RE.sub(" ", sent)), sent
                    assert "reorder level" not in sent, sent
    assert any(f"{BELOW} (" in x and "below their reorder level" in x for x in a["findings"])
    assert Evidence.from_data(*data.values()).check(*texts) == []


@pytest.mark.parametrize("sku", [EQUAL, ABOVE])
def test_model_calling_equal_or_above_low_stock_is_rejected(client, manager_h, tees, use_llm, sku):
    claim = f"{sku} is low stock; reorder it."
    use_llm([{"agents": ["inventory"], "reason": "low stock"},
             {"calls": [{"name": "low_stock_items", "args": {"limit": 10}}]},
             {"summary": claim, "findings": [claim], "recommendations": []},
             {"answer": claim, "reasoning_summary": "low_stock_items"}])
    d = ask(client, manager_h, "Which items are low on stock?").json()
    a = d["answer"]
    assert sku not in " ".join([a["answer"], *a["findings"], *a["recommendations"]])
    lim = " ".join(a["limitations"])
    assert f"'{sku}' is described as low stock (below the reorder level), but the calculation does not say so" in lim
