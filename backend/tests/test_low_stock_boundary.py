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
    assert a["recommendations"] == ["Advice: review restocking the 1 variant(s) strictly below their reorder level "
                                    f"(a configured threshold, not an order quantity): {BELOW}."]
    assert f"1 product variant(s) are strictly below their reorder level: {BELOW} (stock 4, reorder level 5)." \
        in a["findings"]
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


# ---------- recommendations come only from the filtered records ----------
STRICT_Q = ("Which product variants are strictly below their reorder level? Show the exact SKU, current stock, "
            "and reorder level. Treat stock equal to the reorder level as not below it.")


def model_inventory_run(use_llm, recs, answer="Only the listed variants are strictly below their reorder level."):
    use_llm([{"agents": ["inventory"], "reason": "reorder threshold"},
             {"calls": [{"name": "low_stock_items", "args": {"limit": 10}}]},
             {"summary": "Variants compared with their reorder level.", "findings": [], "recommendations": recs},
             {"answer": answer, "reasoning_summary": "low_stock_items"}])


def all_recs(a):
    return [*a["recommendations"], *(x for r in a["agent_results"] for x in r["recommendations"])]


@pytest.mark.parametrize("stock,included", [("4", True), ("5", False), ("6", False)])
def test_single_variant_boundary_drives_findings_and_recommendations(client, manager_h, use_llm, stock, included):
    p = client.post(f"{API}/products", headers=manager_h, json={
        "style_code": "TSH-100", "name": "Basic Tee", "mrp": "599", "selling_price": "599", "cost_price": "250"}).json()
    v = client.post(f"{API}/products/{p['id']}/variants", headers=manager_h,
                    json={"sizes": ["S"], "colors": ["Black"], "reorder_level": "5"}).json()[0]
    client.post(f"{API}/inventory/stock-in", headers=manager_h,
                json={"variant_id": v["id"], "quantity": stock, "unit_cost": "250"})
    model_inventory_run(use_llm, [f"Reorder {EQUAL}"])
    a = ask(client, manager_h, STRICT_Q).json()["answer"]
    inv = inventory_of(a)
    assert [i["sku"] for i in inv["data"]["low_stock_items"]["items"]] == ([EQUAL] if included else [])
    recs = all_recs(a)
    if included:
        assert f"1 product variant(s) are strictly below their reorder level: {EQUAL} (stock 4, reorder level 5)." \
            in a["findings"]
        assert a["recommendations"] == [
            "Advice: review restocking the 1 variant(s) strictly below their reorder level (a configured threshold, "
            f"not an order quantity): {EQUAL}."]
        assert recs and all(EQUAL in x for x in recs) and "Reorder TSH100-BLA-S" not in recs
    else:
        assert "No product variants are strictly below their reorder level." in a["findings"]
        assert recs == []
        assert not any("Reorder" in x for x in [*a["findings"], a["answer"]])


def inventory_of(a):
    return next(r for r in a["agent_results"] if r["agent"] == "inventory")


def test_mixed_variants_model_cannot_add_equal_or_above(client, manager_h, tees, use_llm):
    """The reported case: the model recommends reordering the variant at exactly its reorder level."""
    model_inventory_run(use_llm, [f"Reorder {EQUAL}", f"Reorder {ABOVE}", f"Reorder {BELOW}"])
    a = ask(client, manager_h, STRICT_Q).json()["answer"]
    # The model's recommendations are discarded (inventory advice is built from the records), so they cannot
    # reach the answer and do not force a fallback of the model's otherwise valid explanation.
    assert a["mode"] == "llm", a["limitations"]
    inv = inventory_of(a)
    assert [i["sku"] for i in inv["data"]["low_stock_items"]["items"]] == [BELOW]
    recs = all_recs(a)
    assert recs and all(BELOW in x and EQUAL not in x and ABOVE not in x for x in recs)
    assert inv["recommendations"] == a["recommendations"] == [
        "Advice: review restocking the 1 variant(s) strictly below their reorder level (a configured threshold, "
        f"not an order quantity): {BELOW}."]
    assert f"1 product variant(s) are strictly below their reorder level: {BELOW} (stock 4, reorder level 5)." \
        in a["findings"]


def test_no_qualifying_variants_means_no_recommendations(client, manager_h, use_llm):
    p = client.post(f"{API}/products", headers=manager_h, json={
        "style_code": "TSH-100", "name": "Basic Tee", "mrp": "599", "selling_price": "599", "cost_price": "250"}).json()
    for v in client.post(f"{API}/products/{p['id']}/variants", headers=manager_h,
                         json={"sizes": ["S", "L"], "colors": ["Black"], "reorder_level": "5"}).json():
        client.post(f"{API}/inventory/stock-in", headers=manager_h,
                    json={"variant_id": v["id"], "quantity": "5" if v["size"] == "S" else "6", "unit_cost": "250"})
    for model in (False, True):
        if model:
            model_inventory_run(use_llm, [f"Reorder {EQUAL}", f"Restock {ABOVE} soon"])
        a = ask(client, manager_h, STRICT_Q).json()["answer"]
        assert a["mode"] == ("llm" if model else "deterministic"), a["limitations"]
        assert "No product variants are strictly below their reorder level." in a["findings"]
        assert all_recs(a) == []
        assert inventory_of(a)["data"]["low_stock_items"]["total_low"] == 0


def test_final_answer_cannot_contradict_the_deterministic_findings(client, manager_h, tees, use_llm):
    model_inventory_run(use_llm, [], answer=f"{EQUAL} is below its reorder level, so reorder {EQUAL}.")
    a = ask(client, manager_h, STRICT_Q).json()["answer"]
    assert EQUAL not in a["answer"]
    assert any("supervisor summary" in x and "contradicted" in x for x in a["limitations"])
    texts = [a["answer"], *a["findings"], *a["recommendations"]]
    assert Evidence.from_data(*[r["data"] for r in a["agent_results"]]).check(*texts) == []


@pytest.mark.parametrize("sku,ok", [(BELOW, True), (EQUAL, False), (ABOVE, False)])
def test_reorder_advice_is_checked_against_the_threshold_set(sku, ok):
    ev = Evidence.from_data({"low_stock_items": {"items": [], "total_low": 1, "_skus": [BELOW]}})
    problems = ev.check(f"Reorder {sku}.")
    assert problems == ([] if ok else [f"'{sku}' is advised for reordering, but it is not strictly below its "
                                       "reorder level"])


def test_model_findings_advising_equal_or_above_still_fall_back(client, manager_h, tees, use_llm):
    """Shown model text (summary/findings) that advises reordering a variant not below its level is rejected."""
    use_llm([{"agents": ["inventory"], "reason": "reorder threshold"},
             {"calls": [{"name": "low_stock_items", "args": {"limit": 10}}]},
             {"summary": f"Reorder {EQUAL} now.", "findings": [f"Restock {ABOVE}."], "recommendations": []},
             {"answer": "Only the listed variants are strictly below their reorder level.", "reasoning_summary": "x"}])
    a = ask(client, manager_h, STRICT_Q).json()["answer"]
    assert a["mode"] == "fallback"
    assert any(f"'{EQUAL}' is advised for reordering, but it is not strictly below its reorder level" in x
               for x in a["limitations"])
    shown = " ".join([a["answer"], *a["findings"], *all_recs(a), *(r["summary"] for r in a["agent_results"])])
    assert EQUAL not in shown and ABOVE not in shown
