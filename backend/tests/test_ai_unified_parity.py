"""Old-versus-new acceptance: the same question on the same data, answered by the four-agent graph (AI_ENGINE=legacy)
and by the unified assistant (AI_ENGINE=unified), gives the same business results — answer text, findings,
recommendations, key figures and every tool's data — with no model (deterministic), so the figures are compared
exactly. Only who answered (agents_used), the routing/plan wording and the trace's step names differ."""

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.models import ProductVariant
from tests.test_ai import store  # noqa: F401 - fixture
from tests.test_ai_evidence import demo  # noqa: F401 - fixture
from tests.test_ai_transfers import alpha_needs, s  # noqa: F401 - fixtures
from tests.test_replenishment_transfers import built, scenario, stores  # noqa: F401 - fixtures

API = "/api/v1"
VOLATILE = {"ms", "as_of", "generated_at"}  # timings and the run's own instant


def _stable(x):
    if isinstance(x, dict):
        return {k: _stable(v) for k, v in x.items() if k not in VOLATILE}
    if isinstance(x, list):
        return [_stable(v) for v in x]
    return x


def business(out: dict) -> dict:
    a = out["answer"]
    return _stable({"answer": a["answer"], "findings": a["findings"], "recommendations": a["recommendations"],
                    "key_figures": a["key_figures"], "results": [
                        {k: r[k] for k in ("agent", "summary", "key_figures", "findings", "recommendations", "data")}
                        for r in a["agent_results"]]})


def tools_run(out: dict) -> list:
    return sorted((t["tool"], str(sorted(t.get("args", {}).items())), t["status"])
                  for t in out["trace"] if t.get("tool"))


@pytest.fixture
def both(client, monkeypatch):
    def run(headers, q):
        outs = {}
        for engine in ("legacy", "unified"):
            monkeypatch.setattr(get_settings(), "ai_engine", engine)
            r = client.post(f"{API}/ai/ask", json={"question": q}, headers=headers)
            assert r.status_code == 200, r.text
            outs[engine] = r.json()
        old, new = outs["legacy"], outs["unified"]
        assert old["agents"] != ["assistant"] and new["agents"] == ["assistant"]
        assert new["answer"]["agents_used"] == ["assistant"]
        assert old["mode"] == new["mode"] == "deterministic"
        assert old["answer"]["limitations"] == new["answer"]["limitations"], q
        assert tools_run(old) == tools_run(new), q  # the same tools, arguments and outcomes
        assert new["answer"]["answer"] and any(r["data"] for r in new["answer"]["agent_results"]), q  # not vacuous
        return old, new
    return run


GENERAL = [
    "How is the business doing overall?",
    "Which items are low on stock?",
    "Show dead stock that has not sold in 60 days",
    "Stock value by category",
    "Show recent stock movements",
    "What are total sales in the last 7 days?",
    "Show the daily sales trend for 14 days",
    "What is the payment mix by UPI, cash and card?",
    "Sales by category and by size and colour",
    "Which items show falling demand?",
    "What should I reorder this week?",
    "Generate a 14-day stock replenishment analysis",
    "How accurate is the replenishment forecast?",
    "Show the upcoming festivals for replenishment",
]


@pytest.mark.parametrize("q", GENERAL)
def test_demo_dataset_parity(client, manager_h, demo, both, q):  # noqa: F811
    old, new = both(manager_h, q)
    assert business(old) == business(new), q


# Questions the unified assistant answers with fewer tools by design (UAI-01/06): no full variant list for a
# low-stock question; a "list all variants" question is answered with that list, without the stock overview.
FOCUSED = ["Which product variants are strictly below their reorder level?", "List all variants with their stock"]


@pytest.mark.parametrize("q", FOCUSED)
def test_focused_questions_use_fewer_tools_with_the_same_figures(client, manager_h, demo, monkeypatch, q):  # noqa: F811
    outs = {}
    for engine in ("legacy", "unified"):
        monkeypatch.setattr(get_settings(), "ai_engine", engine)
        outs[engine] = client.post(f"{API}/ai/ask", json={"question": q}, headers=manager_h).json()
    old, new = (_stable({k: v for r in outs[e]["answer"]["agent_results"] for k, v in r["data"].items()})
                for e in ("legacy", "unified"))
    assert new and set(new) < set(old)  # a strict subset of the four-agent tools
    assert all(new[t] == old[t] for t in new)  # and the same figures from each


# Product-ranking questions (P2-B): the unified answer states the whole ranking, every product in order with its
# own figure, where the four-agent answer states only the top product. Tools, their data, key figures and
# recommendations are the same; the ranking lines move from the findings into the answer.
RANKED = ["Which product generated the highest revenue in the last 30 days?", "What are the best sellers this month?"]


def _ranking_same_business(old: dict, new: dict, q: str) -> None:
    a, b = business(old), business(new)
    assert a["results"] == b["results"], q  # every tool's data and each capability's own text are unchanged
    assert a["key_figures"] == b["key_figures"] and a["recommendations"] == b["recommendations"], q
    rows = next(r["data"]["top_products"] for r in new["answer"]["agent_results"] if r["agent"] == "sales")
    text = b["answer"]
    at = [text.index(p["name"]) for p in rows["products"]]
    assert rows["products"] and at == sorted(at), q  # every ranked product, in the calculated order
    assert all(f in a["findings"] for f in b["findings"]), q  # no finding of its own; ranking lines only moved
    assert text.count(rows["products"][0]["name"]) == 1, q  # the top product is not repeated


@pytest.mark.parametrize("q", RANKED)
def test_ranking_questions_state_the_whole_ranking(client, manager_h, demo, both, q):  # noqa: F811
    _ranking_same_business(*both(manager_h, q), q)


def test_small_store_ranking(client, manager_h, store, both):  # noqa: F811
    q = "What are the best sellers?"
    _ranking_same_business(*both(manager_h, q), q)


def test_sku_supplier_and_named_variant_parity(client, manager_h, demo, both):  # noqa: F811
    sku = demo.scalars(select(ProductVariant.sku).order_by(ProductVariant.sku)).first()
    for q in (f"Compare suppliers for SKU {sku} and show the lowest available price, MOQ, and lead time.",
              f"Should I reorder {sku}?", f"What is the stock of {sku}?",
              "Compare suppliers for SKU NOT-A-REAL-SKU", "Compare suppliers for this item"):
        old, new = both(manager_h, q)
        assert business(old) == business(new), q


def test_small_store_parity(client, manager_h, store, both):  # noqa: F811
    for q in ("Which items are low on stock?", "What should I reorder?", "Overview of stock and sales"):
        old, new = both(manager_h, q)
        assert business(old) == business(new), q


TRANSFER_QS = [
    "Use the Stock Replenishment Agent specifically. Evaluate whether Alpha Store needs SKU {sku} and identify a "
    "suitable donor store, available spare quantity and recommended transfer quantity.",
    "Can another store transfer {sku} to us?",
    "Can Main Store transfer {sku} to Alpha Store?",
    "Can Beta Store spare {sku}?",
    "Can Nowhere Store transfer {sku} to us?",
    "What should we restock?",
]


@pytest.mark.parametrize("admin", [False, True])
def test_transfer_parity_manager_and_admin(client, s, both, admin):  # noqa: F811
    alpha_needs(s)
    headers = s["admin_main"] if admin else s["m"]
    for q in TRANSFER_QS:
        old, new = both(headers, q.format(sku=s["sku"]))
        assert business(old) == business(new), q
