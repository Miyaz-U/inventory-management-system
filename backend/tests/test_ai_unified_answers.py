"""Answer generation of the unified assistant with a (fake) model: what the model is shown, and how its answer is
validated. Manual Ollama tests B and C were rejected because the small model wrote figures that were not in the
records; these tests pin the evidence presentation (labelled facts, rules that match it, a complete-answer mode
for calculated lists) and show the validator still rejects every unsupported figure while accepting the same
figures written differently. Fake models only; no Ollama needed."""
# ruff: noqa: F811 - pytest fixtures imported from other test modules are redefined as test arguments

from datetime import date
from decimal import Decimal

import pytest

from app.ai import tools as T
from app.ai.evidence import unsupported
from app.ai.graph import EVIDENCE_RULES, _inr, model_answer
from app.ai.llm import Budget
from app.ai.unified.prompts import COMPLETE_RULES, NUMBER_RULES
from app.services.queries import today_local
from tests.test_ai import ScriptedLLM, store, use_llm  # noqa: F401 - fixtures
from tests.test_ai_evidence import demo  # noqa: F401 - fixtures
from tests.test_ai_unified_focus import (  # noqa: F401 - fixtures
    NOTICE,
    SCENARIO_A,
    SCENARIO_B,
    SCENARIO_C,
    ask,
    levels,
    notes,
    tools,
    unified,
)

API = "/api/v1"


def stock(client, h) -> dict:
    """The selected store's stock_summary record, from a built-in (no-model) run."""
    out = ask(client, h, SCENARIO_B)
    return out["answer"]["agent_results"][0]["data"]["stock_summary"]


def reply(text: str, why: str = "Copied from the Facts.") -> dict:
    return {"answer": text, "reasoning_summary": why}


def n(v) -> str:
    return format(Decimal(str(v)).normalize(), "f")


def summary_text(st: dict, value: str | None = None, units: str | None = None) -> str:
    return (f"Stock is worth {value or _inr(st['stock_value'])} at cost across {units or n(st['units'])} units in "
            f"{st['active_variants']} active variants; {st['low_stock_variants']} are below their reorder level and "
            f"{st['out_of_stock_variants']} are out of stock.")


# ---------------------------------------------------------------- what the model is shown


def test_inventory_figures_reach_the_model_as_labelled_facts(client, manager_h, demo, unified, use_llm):
    st = stock(client, manager_h)
    llm = use_llm([reply("ok")])
    ask(client, manager_h, SCENARIO_B)
    system, user = llm.calls[0][0].content, llm.calls[0][1].content
    assert NUMBER_RULES in system and EVIDENCE_RULES not in system and COMPLETE_RULES not in system
    assert "supplier_options" not in system  # rules for what the model is not shown are left out
    for line in (f"Stock value at cost: {_inr(st['stock_value'])} (exactly {n(st['stock_value'])} rupees)",
                 f"Units in stock: {n(st['units'])}", f"Active variants: {st['active_variants']}",
                 f"Low-stock variants (stock below the reorder level): {st['low_stock_variants']}",
                 f"Out-of-stock variants (no stock): {st['out_of_stock_variants']}"):
        assert line in user


def test_a_calculated_list_is_the_complete_answer(client, manager_h, demo, unified, use_llm):
    llm = use_llm([reply("ok")])
    ask(client, manager_h, SCENARIO_C)
    system, user = llm.calls[0][0].content, llm.calls[0][1].content
    assert COMPLETE_RULES in system  # nothing to copy, nothing to invent
    assert "Variants below their reorder level: 0 (none)" in user


def test_replenishment_answers_keep_the_four_agent_rules(client, manager_h, store, unified, use_llm):
    llm = use_llm([reply("ok")])
    ask(client, manager_h, "Generate a replenishment plan")
    assert EVIDENCE_RULES in llm.calls[0][0].content and "Facts:" not in llm.calls[0][1].content


def test_legacy_model_answer_prompt_is_unchanged():
    llm = ScriptedLLM(script=[reply("ok")])
    llm.calls = []
    c = {"statement": "", "results": [{"agent": "inventory", "summary": "s", "key_figures": {}, "findings": [],
                                       "recommendations": []}],
         "by_agent": {"inventory": {}}, "tools_used": [], "basis": None}
    model_answer({"llm": llm, "budget": Budget(max_calls=2, max_tokens=6000, timeout_s=5)}, "SYS", "Q?", c, 1, [])
    system, user = llm.calls[0][0].content, llm.calls[0][1].content
    assert system.startswith("SYS" + EVIDENCE_RULES)
    assert user == 'Question: Q?\nResults: [{"agent":"inventory","summary":"s","key_figures":{},"findings":[]}]'


# ---------------------------------------------------------------- valid answers are accepted


def test_valid_stock_summary_answer_is_accepted(client, manager_h, demo, unified, use_llm):
    st = stock(client, manager_h)
    use_llm([reply(summary_text(st))])
    out = ask(client, manager_h, SCENARIO_B)
    assert out["mode"] == "llm" and out["answer"]["answer"] == summary_text(st)
    assert tools(out) == ["stock_summary"]


def test_valid_low_stock_answer_is_accepted(client, manager_h, levels, unified, use_llm):
    items = ask(client, manager_h, "Which items are low on stock?")["answer"]["agent_results"][0]["data"][
        "low_stock_items"]["items"]
    text = " ".join(f"{i['sku']} has {i['stock']} in stock against a reorder level of {i['reorder_level']}."
                    for i in items)
    use_llm([reply(text)])
    out = ask(client, manager_h, "Which items are low on stock?")
    assert out["mode"] == "llm" and out["answer"]["answer"].endswith(text)


def test_zero_low_stock_answer_is_accepted(client, manager_h, demo, unified, use_llm):
    use_llm([reply("None of the products are below their reorder level.")])
    out = ask(client, manager_h, SCENARIO_C)
    assert out["mode"] == "llm"
    assert out["answer"]["answer"] == ("No product variants are strictly below their reorder level. None of the "
                                       "products are below their reorder level.")


@pytest.mark.parametrize("fmt", ["indian", "western", "plain", "decimals", "rs", "inr"])
def test_currency_formats_of_the_same_value_are_accepted(client, manager_h, demo, unified, use_llm,
                                                         fmt):
    st = stock(client, manager_h)
    v = Decimal(str(st["stock_value"])).quantize(Decimal("1"))
    value = {"indian": _inr(v), "western": f"₹{int(v):,}", "plain": f"{int(v)} rupees",
             "decimals": f"₹{int(v):,}.00", "rs": f"Rs. {int(v)}", "inr": f"INR {_inr(v)[1:]}"}[fmt]
    use_llm([reply(summary_text(st, value=value))])
    out = ask(client, manager_h, SCENARIO_B)
    assert out["mode"] == "llm", out["answer"]["limitations"]


def test_equivalent_number_formats_are_accepted(client, manager_h, demo, unified, use_llm):
    st = stock(client, manager_h)
    u = Decimal(str(st["units"]))
    use_llm([reply(summary_text(st, units=f"{u:.2f}"))])  # "743.00 units"
    assert ask(client, manager_h, SCENARIO_B)["mode"] == "llm"


def test_sku_codes_are_not_read_as_quantities(client, manager_h, levels, unified, use_llm):
    # TEE1-BLA-S and JKT1-BLA-L carry digits (1) that are not figures; the quantities next to them are checked.
    use_llm([reply("TEE1-BLA-S and TEE1-WHI-S are below their reorder level; JKT1-BLA-L is not.")])
    out = ask(client, manager_h, "Which items are low on stock?")
    assert out["mode"] == "llm"
    use_llm([reply("TEE1-BLA-S has 31 units in stock.")])  # a SKU does not make 31 a supported figure
    out = ask(client, manager_h, "Which items are low on stock?")
    assert out["mode"] == "fallback" and any("(31)" in x for x in out["answer"]["limitations"])


def test_dates_and_identifiers_are_not_figure_claims(client, manager_h, demo, unified, use_llm):
    st = stock(client, manager_h)
    today = today_local()
    use_llm([reply(f"As of {today.day} {today:%B %Y}, " + summary_text(st)[0].lower() + summary_text(st)[1:])])
    assert ask(client, manager_h, SCENARIO_B)["mode"] == "llm"
    # Document numbers and dates in the evidence are accepted as written; other ones are not.
    ev = {"purchase_order": "PO/2627/000002", "as_of": "2026-12-30", "qty": 2}
    assert unsupported(["PO/2627/000002 (30 Dec 2026) still has 2 units to arrive."], ev) == []
    assert unsupported(["PO/2627/000009 arrives on 31 Dec 2026."], ev) == ["9", "2026-12-31"]
    assert date(2026, 12, 30).isoformat() == ev["as_of"]


# ---------------------------------------------------------------- unsupported answers are rejected


@pytest.mark.parametrize("bad,figure", [
    (lambda st: summary_text(st, units="999"), "999"),  # an invented quantity
    (lambda st: summary_text(st, value="₹9,99,999"), "999999"),  # an invented stock value
    (lambda st: summary_text(st, value="₹5.23 lakh"), "5.23"),  # a converted value (no lakh, crore, thousand)
])
def test_unsupported_figures_are_rejected(client, manager_h, demo, unified, use_llm, bad, figure):
    st = stock(client, manager_h)
    built_in = ask(client, manager_h, SCENARIO_B)["answer"]["answer"]
    text = bad(st)
    use_llm([reply(text)])
    out = ask(client, manager_h, SCENARIO_B)
    assert out["mode"] == "fallback" and out["answer"]["answer"] == built_in  # never the invented figure
    assert any("figures that are not in the results" in x and figure in x for x in out["answer"]["limitations"])


def test_mixed_supported_and_unsupported_figures_are_rejected(client, manager_h, demo, unified, use_llm):
    st = stock(client, manager_h)
    text = summary_text(st) + " Another 37 units arrive tomorrow."
    use_llm([reply(text)])
    out = ask(client, manager_h, SCENARIO_B)
    assert out["mode"] == "fallback" and "37 units" not in out["answer"]["answer"]
    assert any("(37)" in x for x in out["answer"]["limitations"])


def test_invented_rows_for_an_empty_list_are_rejected(client, manager_h, demo, unified, use_llm):
    # Manual test C: the model listed made-up rows (stock 10, reorder level 15...) when none are low.
    use_llm([reply("TSH100-BLA-S: stock 10, reorder level 15. JNS200-BLU-M: stock 2, reorder level 20.")])
    out = ask(client, manager_h, SCENARIO_C)
    assert out["mode"] == "fallback"
    assert out["answer"]["answer"] == "No product variants are strictly below their reorder level."


def test_missing_evidence_falls_back(client, manager_h, demo, unified, use_llm, monkeypatch):
    from dataclasses import replace

    def boom(db, a):
        raise RuntimeError("x")
    monkeypatch.setitem(T.INVENTORY_TOOLS, "stock_summary", replace(T.INVENTORY_TOOLS["stock_summary"], fn=boom))
    use_llm([reply("Stock is worth ₹5,22,930 at cost across 743 units.")])
    out = ask(client, manager_h, SCENARIO_B)
    assert out["mode"] == "fallback" and "5,22,930" not in out["answer"]["answer"]
    assert any("stock_summary failed (RuntimeError)" in x for x in out["answer"]["limitations"])


# ---------------------------------------------------------------- cross-store (test A)


def test_test_a_accepts_an_evidence_backed_answer_after_the_notice(client, manager_h, demo, unified,
                                                                   use_llm):
    st = stock(client, manager_h)
    use_llm([reply("For this store only: " + summary_text(st))])
    out = ask(client, manager_h, SCENARIO_A)
    assert out["mode"] == "llm" and tools(out) == ["stock_summary"]
    assert out["answer"]["answer"].startswith(NOTICE) and out["answer"]["answer"].endswith(summary_text(st))


def test_test_a_still_rejects_combined_figures(client, manager_h, demo, unified, use_llm):
    st = stock(client, manager_h)
    use_llm([reply("Across all stores, " + summary_text(st)[0].lower() + summary_text(st)[1:])])
    out = ask(client, manager_h, SCENARIO_A)
    assert out["mode"] == "fallback" and "combined across stores" in notes(out)
