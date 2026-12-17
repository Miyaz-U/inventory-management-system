"""SKU detection in questions: durations ("14-day") and ordinary hyphenated words ("low-stock") are never SKUs;
only an active variant's SKU (checked read-only in the database) filters the plan or reaches supplier_options."""
import pytest
from sqlalchemy import select

from app.ai import tools as T
from app.ai.evidence import figures, unsupported
from app.ai.graph import deterministic_plan, resolve_sku, sku_candidates
from app.models import ProductVariant
from app.seed import seed_demo
from tests.test_ai import API, snapshot

GENERAL_Q = "Generate a 14-day stock replenishment analysis"


@pytest.fixture
def demo(db):
    seed_demo(db)
    return db


def ask(client, h, q):
    r = client.post(f"{API}/ai/ask", json={"question": q}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def calls(d, tool=None):
    return [t for t in d["trace"] if t.get("tool") and (tool is None or t["tool"] == tool)]


def a_sku(db) -> str:
    return db.scalar(select(ProductVariant.sku).where(ProductVariant.is_active.is_(True)).order_by(ProductVariant.id))


# ---------- detection (no database) ----------
@pytest.mark.parametrize("q", [GENERAL_Q, "Plan for the 7-day and 60-day windows", "a 2-week, 3-months or 1-year view",
                               "next 30-days forecast", "14-DAY plan"])
def test_durations_are_not_skus(q):
    assert sku_candidates(q) == []
    assert all(c["name"] != "supplier_options" and "query" not in c["args"]
               for c in deterministic_plan("replenishment", q))


@pytest.mark.parametrize("q,expected", [
    ("Restock TSH100-BLA-S", ["TSH100-BLA-S"]),
    ("suppliers for tsh100-bla-s?", ["TSH100-BLA-S"]),                     # typed in lower case
    ("Compare KUR100-TEA-XL and TSH100-BLA-S-2", ["KUR100-TEA-XL", "TSH100-BLA-S-2"]),  # uniqueness suffix
    ("14-day plan for TSH100-BLA-S", ["TSH100-BLA-S"]),                    # duration skipped, SKU kept
])
def test_genuine_sku_formats_are_detected(q, expected):
    assert sku_candidates(q) == expected


def test_duration_numbers_are_checked_as_figures():
    assert figures("A 45-day plan for TSH100-BLA-S and style JNS32W")[0] == {"45"}
    assert unsupported(["Use a 45-day window."], {"lookahead_days": 60}) == ["45"]     # invented duration rejected
    assert unsupported(["Use a 60-day window."], {"lookahead_days": 60}) == []         # real one accepted
    assert unsupported(["A 14-day analysis."], {}, GENERAL_Q) == []                    # from the question
    assert figures("TSH100-BLA-S is listed")[0] == set()                               # SKUs still identifiers


# ---------- database check ----------
def test_only_active_database_skus_resolve(demo):
    sku = a_sku(demo)
    assert resolve_sku(demo, f"Cheapest supplier for {sku.lower()}?") == sku
    assert resolve_sku(demo, f"14-day low-stock plan for {sku}") == sku
    for q in (GENERAL_Q, "Show low-stock and pre-order items for year-end", "Supplier for ABC9-XYZ-M?"):
        assert resolve_sku(demo, q) is None
    v = demo.scalar(select(ProductVariant).where(ProductVariant.sku == sku))
    v.is_active = False
    demo.commit()
    assert resolve_sku(demo, f"Supplier for {sku}?") is None


# ---------- through the four-agent workflow ----------
def test_general_replenishment_question_uses_the_all_variant_workflow(client, manager_h, demo):
    before = snapshot(demo)
    d = ask(client, manager_h, GENERAL_Q)
    assert d["agents"] == ["inventory", "sales", "replenishment"]
    assert calls(d, "supplier_options") == []
    assert all(t["status"] == "ok" for t in calls(d)), [(t["tool"], t["status"]) for t in calls(d)]
    assert all("query" not in t["args"] for t in calls(d))                 # nothing filtered by a fake SKU
    repl = next(r for r in d["answer"]["agent_results"] if r["agent"] == "replenishment")
    got = repl["data"]["replenishment_recommendations"]
    unfiltered = T.run_tool(demo, "replenishment", "replenishment_recommendations", {"limit": 8})
    assert got["total_recommendations"] == unfiltered["total_recommendations"] > 0
    assert [r["sku"] for r in got["recommendations"]] == [r["sku"] for r in unfiltered["recommendations"]]
    assert len(got["recommendations"]) > 0
    assert snapshot(demo) == before


def test_hyphenated_words_do_not_filter_stock_results(client, manager_h, demo):
    d = ask(client, manager_h, "Which low-stock variants need a re-order before year-end?")
    assert calls(d, "supplier_options") == []
    assert all(t["status"] == "ok" for t in calls(d))
    assert not any(t["args"].get("query") in {"LOW-STOCK", "RE-ORDER", "YEAR-END"} for t in calls(d))


def test_sku_specific_supplier_comparison_still_works(client, manager_h, demo):
    sku = a_sku(demo)
    d = ask(client, manager_h, f"Which supplier is cheapest for {sku.lower()} over the next 14-day window?")
    so = calls(d, "supplier_options")
    assert [(t["args"], t["status"]) for t in so] == [({"sku": sku}, "ok")]
    rr = calls(d, "replenishment_recommendations")
    assert rr[0]["args"]["query"] == sku and rr[0]["status"] == "ok"
    repl = next(r for r in d["answer"]["agent_results"] if r["agent"] == "replenishment")
    assert repl["data"]["supplier_options"]["sku"] == sku


def test_unknown_sku_shaped_word_is_not_sent_to_supplier_options(client, manager_h, demo):
    d = ask(client, manager_h, "Which supplier is cheapest for ABC9-XYZ-M?")
    assert calls(d, "supplier_options") == []
    assert all(t["status"] == "ok" for t in calls(d))
