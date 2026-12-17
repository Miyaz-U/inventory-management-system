"""Figure validation of model text: exact tool figures pass; invented quantities, prices, percentages and dates
are rejected; identifiers, dates and list numbering are not mistaken for stock figures. Fake models only."""
import json

import pytest

from app.ai import tools as T
from app.ai.evidence import figures, unsupported
from app.ai.graph import unsupported_figures
from app.ai.llm import make_llm
from app.ai.schemas import AgentSummary
from app.api.ai import get_llm
from app.core.config import Settings
from app.services.queries import today_local
from tests.test_ai import API, ScriptedLLM, ask, snapshot

DATA = {"low_stock_items": {"items": [{"sku": "TSH100-BLA-M", "product": "Basic Tee", "stock": "4",
                                       "reorder_level": "5"}], "total_low": 1},
        "stock_summary": {"stock_value": "510080.00", "units": "730.000", "active_variants": 77},
        "price": "1700.00", "uplift_pct": "60", "stock_out_date": "2026-12-30"}


# ---------- unit: what counts as a figure ----------
def test_valid_explanation_with_exact_tool_figures():
    text = ("TSH100-BLA-M (Basic Tee) has 4 in stock against a reorder level of 5. Stock is worth ₹5,10,080 across "
            "730 units in 77 active variants; price ₹1,700; festival uplift 60%; stock-out projected 2026-12-30.")
    assert unsupported([text], DATA) == []


@pytest.mark.parametrize("text,bad", [
    ("TSH100-BLA-M has 35 in stock.", ["35"]),                       # unsupported stock quantity
    ("The price is ₹1,750.", ["1750"]),                               # unsupported price
    ("Stock is worth about ₹5.1 lakh.", ["5.1"]),                     # rounded / converted value
    ("Low-stock variants are 35% of the range.", ["35"]),             # unsupported (calculated) percentage
    ("Stock-out expected on 2027-01-05.", ["2027-01-05"]),            # unsupported date
    ("Restock within Rs450 budget.", ["450"]),                        # currency prefix is not an identifier
    ("Restock 4 units of TSH100-BLA-M.", []),                         # 4 is its stock figure in the data
])
def test_unsupported_figures_are_rejected(text, bad):
    assert unsupported([text], DATA) == bad


def test_identifier_digits_are_not_stock_figures():
    # Digits inside SKUs / style codes are identifiers, not quantities: no false failure...
    assert unsupported(["TSH100-BLA-M and style TSH100 are listed; see JNS32W too."], DATA) == []
    # ...and they do not make an invented quantity look supported.
    assert unsupported(["TSH100-BLA-M has 100 units."], DATA) == ["100"]
    assert unsupported(["Order 100 units."], DATA, "Stock of TSH100-BLA-M?") == ["100"]
    # A number that is part of a product name is a figure in the evidence (the model may repeat the name).
    assert unsupported(["Levi's 501 Jeans is listed."], {"product": "Levi's 501 Jeans"}) == []


def test_dates_and_list_numbering_do_not_cause_false_failures():
    today = today_local()
    nums, dates = figures(f"1. Basic Tee is low.\n2) Report as of {today.isoformat()}.")
    assert nums == set() and dates == {today.isoformat()}
    findings = ["1. TSH100-BLA-M has 4 in stock.", "2. Reorder level is 5.", "#3 Stock-out 30 Dec 2026.",
                "Step 4: stock-out on Dec 30."]
    assert unsupported(findings, DATA) == []
    assert unsupported([f"As of {today:%d %B %Y}, 4 in stock."], DATA, today.isoformat()) == []
    assert unsupported(["As of 15/12/2026, 4 in stock."], DATA) == ["2026-12-15"]
    # A number after a sentence end is a figure, not numbering.
    assert unsupported(["Basic Tee has 4. 9 more are on order."], DATA) == ["9"]
    # "5 markdowns" is not a date ("mar..."), so 5 is still checked as a number.
    assert figures("Plan 5 markdowns")[0] == {"5"}


def test_old_contract_of_unsupported_figures_is_kept():
    data = {"x": {"qty": "132", "price": "1700", "date": "2026-12-14"}}
    ok = AgentSummary(summary="Order 132 at ₹1,700 by 2026-12-14", findings=["Keep 2 weeks"], recommendations=[])
    assert unsupported_figures(ok, data, "next 2 weeks") == []
    bad = AgentSummary(summary="Order 140 at ₹1,700", findings=[], recommendations=["Discount 15%"])
    assert unsupported_figures(bad, data, "q") == ["140", "15"]


# ---------- through the four-agent graph with a fake model ----------
@pytest.fixture
def tees(client, manager_h):
    p = client.post(f"{API}/products", headers=manager_h, json={
        "style_code": "TSH-100", "name": "Basic Tee", "mrp": "599", "selling_price": "599", "cost_price": "250"}).json()
    for v in client.post(f"{API}/products/{p['id']}/variants", headers=manager_h,
                         json={"sizes": ["S", "M", "L"], "colors": ["Black"], "reorder_level": "5"}).json():
        client.post(f"{API}/inventory/stock-in", headers=manager_h,
                    json={"variant_id": v["id"], "quantity": {"S": "5", "M": "4", "L": "6"}[v["size"]],
                          "unit_cost": "250"})


@pytest.fixture
def model(client):
    def install(fn):
        llm = ScriptedLLM(script=[fn] * 12, calls=[])
        client.app.dependency_overrides[get_llm] = lambda: (llm, "")
        return llm
    yield install
    client.app.dependency_overrides.pop(get_llm, None)


def by_schema(route, inv_summary, final, plan=None, other=None):
    """Fake model answering by the requested schema (agents may run in parallel, so order is not fixed)."""
    def answer(messages):
        system = messages[0].content
        if '"agents"' in system:
            return {"agents": route, "reason": "test route"}
        if '"calls"' in system:
            return {"calls": plan or [{"name": "low_stock_items", "args": {"limit": 10}},
                                      {"name": "stock_summary", "args": {}}]}
        if '"answer"' in system:
            return final
        if "Inventory Intelligence" in system:
            return inv_summary
        return other or {"summary": "The data is summarised in the findings.", "findings": [], "recommendations": []}
    return lambda m: json.dumps(answer(m))


Q = "Which product variants are strictly below their reorder level?"
GOOD_INV = {"summary": "TSH100-BLA-M (Basic Tee) has 4 in stock against a reorder level of 5.",
            "findings": ["1. TSH100-BLA-M: 4 in stock, reorder level 5.", "2. Stock is worth ₹3,750 at cost."],
            "recommendations": ["Order 35 more within 60 days."]}  # discarded: inventory advice is built-in
GOOD_FINAL = {"answer": "1 product variant is strictly below its reorder level: TSH100-BLA-M (stock 4, reorder level "
                        "5). Total stock is 15 units worth ₹3,750.",
              "reasoning_summary": "The inventory agent used 2 read-only queries."}


def test_inventory_summary_and_final_answer_accept_valid_evidence(client, manager_h, tees, model, db):
    before = snapshot(db)
    model(by_schema(["inventory"], GOOD_INV, GOOD_FINAL))
    a = ask(client, manager_h, Q).json()["answer"]
    assert a["mode"] == "llm", a["limitations"]
    inv = next(r for r in a["agent_results"] if r["agent"] == "inventory")
    assert inv["summary"] == GOOD_INV["summary"]                                     # model text kept
    assert "1. TSH100-BLA-M: 4 in stock, reorder level 5." in inv["findings"]
    assert not any("35" in x or "60 days" in x for x in inv["recommendations"])      # model advice not used
    assert a["answer"] == GOOD_FINAL["answer"]
    assert snapshot(db) == before


def test_final_answer_may_use_figures_from_verified_agent_results(client, manager_h, tees, model):
    # The inventory model text is rejected (invented 35), so the model is shown the built-in findings, which say
    # "3 in-stock variants had no sales in 60 days". "3" is in no tool value: it is a verified result, so the
    # final answer may repeat it.
    final = {"answer": "3 in-stock variants had no sales in 60 days.", "reasoning_summary": "From the findings."}
    model(by_schema(["inventory"], {"summary": "35 variants are slow.", "findings": [], "recommendations": []},
                    final, plan=[{"name": "dead_stock", "args": {"days": 60, "limit": 10}}]))
    d = ask(client, manager_h, "Which items are dead stock?").json()
    a = d["answer"]
    inv = next(r for r in a["agent_results"] if r["agent"] == "inventory")
    assert "3" not in json.dumps(inv["data"]["dead_stock"]).replace("3750", "")  # not a tool figure
    assert any(x.startswith("3 in-stock variants had no sales in 60 days") for x in inv["findings"])
    assert a["answer"] == final["answer"], a["limitations"]
    assert next(t for t in d["trace"] if t.get("step") == "finalize")["mode"] == "llm"


@pytest.mark.parametrize("bad_inv,bad", [
    ({"summary": "TSH100-BLA-M has 35 in stock.", "findings": [], "recommendations": []}, "35"),
    ({"summary": "Stock is worth ₹4,000.", "findings": [], "recommendations": []}, "4000"),
    ({"summary": "Low stock is 35% of the range.", "findings": [], "recommendations": []}, "35"),
])
def test_unsupported_inventory_figures_fall_back_and_are_traced(client, manager_h, tees, model, bad_inv, bad):
    model(by_schema(["inventory"], bad_inv, GOOD_FINAL))
    d = ask(client, manager_h, Q).json()
    a = d["answer"]
    assert a["mode"] == "fallback"
    assert any(f"figures that are not in the calculation ({bad})" in x for x in a["limitations"])
    inv = next(r for r in a["agent_results"] if r["agent"] == "inventory")
    assert inv["summary"] != bad_inv["summary"] and bad not in inv["summary"]
    step = next(t for t in d["trace"] if t.get("step") == "inventory_agent" and "summary" in t)
    assert step["summary"] == "deterministic" and step["rejected"] == bad_inv["summary"]


def test_unsupported_final_figure_falls_back_and_is_traced(client, manager_h, tees, model):
    final = {"answer": "TSH100-BLA-M needs attention and 99 units are on order.", "reasoning_summary": "x"}
    model(by_schema(["inventory"], GOOD_INV, final))
    d = ask(client, manager_h, Q).json()
    assert d["answer"]["mode"] == "fallback" and "99" not in d["answer"]["answer"]
    assert any("supervisor summary: the final answer used figures that are not in the results (99)" in x
               for x in d["answer"]["limitations"])
    fin = next(t for t in d["trace"] if t.get("step") == "finalize")
    assert fin["mode"] == "deterministic" and fin["rejected"].startswith("TSH100-BLA-M needs attention")


def test_invalid_model_output_still_falls_back(client, manager_h, tees, model):
    model(lambda m: "I think the stock is fine")  # not JSON at all
    a = ask(client, manager_h, Q).json()["answer"]
    assert a["mode"] == "fallback" and a["agents_used"] == ["inventory"]
    assert any("did not return JSON" in x for x in a["limitations"])
    assert "1 product variant(s) are strictly below their reorder level" in " ".join(a["findings"])


def test_ollama_connection_failure_still_falls_back(client, manager_h, tees):
    llm, note = make_llm(Settings(llm_provider="ollama", llm_model="llama3.2:latest",
                                  llm_base_url="http://127.0.0.1:9"))  # nothing listens on port 9
    assert note == ""
    client.app.dependency_overrides[get_llm] = lambda: (llm, note)
    try:
        a = ask(client, manager_h, Q).json()["answer"]
    finally:
        client.app.dependency_overrides.pop(get_llm, None)
    assert a["mode"] == "fallback" and any("Ollama is not running" in x for x in a["limitations"])
    assert "1 product variant(s) are strictly below their reorder level" in " ".join(a["findings"])


def test_all_four_agents_run_with_the_model_and_calculations_are_unchanged(client, manager_h, tees, model, db):
    q = "What should I restock for the next two weeks?"
    det = ask(client, manager_h, q).json()["answer"]                       # no model: built-in analysis
    model(by_schema(["replenishment"], {"summary": "Stock levels are listed in the findings.", "findings": [],
                                        "recommendations": []},
                    {"answer": "The replenishment calculation recommends no orders.", "reasoning_summary": "x"}))
    d = ask(client, manager_h, q).json()
    a = d["answer"]
    assert a["mode"] == "llm", a["limitations"]
    assert a["agents_used"] == det["agents_used"] == ["inventory", "sales", "replenishment"]
    steps = {t["step"]: t for t in d["trace"] if "summary" in t or t.get("step") in ("supervisor", "finalize")}
    assert steps["supervisor"]["mode"] == "llm" and steps["finalize"]["mode"] == "llm"
    assert all(steps[f"{x}_agent"]["summary"] == "llm" for x in ("inventory", "sales", "replenishment"))
    data = {r["agent"]: r["data"] for r in a["agent_results"]}
    det_data = {r["agent"]: r["data"] for r in det["agent_results"]}
    for agent in ("inventory", "replenishment"):
        assert _no_time(data[agent]) == _no_time(det_data[agent])           # same calculated figures
    assert T.run_tool(db, "inventory", "low_stock_items", {"limit": 10})["_skus"] == ["TSH100-BLA-M"]


def _no_time(v):
    """Drop run timestamps ("as_of") so two runs of the same calculation can be compared."""
    if isinstance(v, dict):
        return {k: _no_time(x) for k, x in v.items() if k != "as_of"}
    if isinstance(v, list):
        return [_no_time(x) for x in v]
    return v
