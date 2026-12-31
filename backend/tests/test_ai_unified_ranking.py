"""P2-B: a product-ranking question ("top 5 best-selling products …, do not include stock recommendations") is a
sales-only question; every ranked product is stated in order with its own units, by the built-in answer and in the
facts a model answer must follow; an incomplete, reordered or wrongly figured model ranking, or stock advice that
the question left out, falls back to the built-in answer. Fake models only."""

import re

import pytest

from app.ai.evidence import Evidence, unsupported
from app.ai.unified import intent as I
from app.core.config import get_settings
from tests.test_ai import store, use_llm  # noqa: F401 - fixtures
from tests.test_ai_evidence import demo  # noqa: F401 - fixture

API = "/api/v1"
Q = ("What were the top 5 best-selling products in the selected store over the last 30 days? Show each product's "
     "name and units sold. Do not include stock recommendations.")
STOCK_TOOLS = {"stock_summary", "variant_stock", "low_stock_items", "dead_stock", "stock_by_category"}


@pytest.fixture
def unified(monkeypatch):
    monkeypatch.setattr(get_settings(), "ai_engine", "unified")


@pytest.fixture
def model(use_llm):  # noqa: F811
    """Set the model's answers; returns the fake model (its calls hold the prompts)."""
    return lambda answers: use_llm([{"answer": a, "reasoning_summary": "From the product ranking."} for a in answers])


def ask(client, headers, q=Q) -> dict:
    r = client.post(f"{API}/ai/ask", json={"question": q}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def tools(out: dict) -> list[str]:
    return [t["tool"] for t in out["trace"] if t.get("tool")]


def ranking(out: dict) -> list[dict]:
    return next(r["data"]["top_products"]["products"] for r in out["answer"]["agent_results"]
                if r["agent"] == "sales")


def rejected(out: dict) -> str:
    return " ".join(x for x in out["answer"]["limitations"] if "assistant answer" in x)


def sentences(text: str) -> list[str]:
    return [x.strip() for x in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9₹])", text) if x.strip()]


# --- intent ---------------------------------------------------------------------------------------------------
def test_p2b_question_is_sales_only_with_recommendations_left_out():
    it = I.read(Q)
    assert it.capabilities == ["sales"] and it.exclude_recommendations and not it.exclude_sales
    assert I.requested_count(Q) == 5


@pytest.mark.parametrize("q", [
    "Which items are low on stock? Do not include stock recommendations.",
    "Which items are low on stock? No restock recommendations.",
    "Show low stock items, no reorder recommendations please",
    "Show low stock items without restock or reorder advice",
])
def test_stock_recommendation_exclusions(q):
    it = I.read(q)
    assert it.exclude_recommendations and it.capabilities == ["inventory"], q


@pytest.mark.parametrize("q", ["What sold best this week? Do not include stock recommendations.",
                               "Top products this month, no restock suggestions",
                               "Best sellers this month, without reorder recommendations"])
def test_excluded_stock_advice_does_not_add_inventory(q):
    assert I.read(q).capabilities == ["sales"], q


def test_excluding_sales_analysis_still_excludes_sales():  # Test C wording unchanged
    it = I.read("List only the products below their reorder level. For each product, show its SKU, current stock, "
                "and reorder level. Do not include sales analysis or recommendations.")
    assert it.exclude_sales and it.exclude_recommendations and it.capabilities == ["inventory"]


# --- plan and built-in answer ---------------------------------------------------------------------------------
def test_p2b_uses_sales_tools_only_and_states_all_five(client, manager_h, demo, unified):  # noqa: F811
    out = ask(client, manager_h)
    assert out["mode"] == "deterministic"
    assert "top_products" in tools(out) and not STOCK_TOOLS & set(tools(out))
    rows, a = ranking(out), out["answer"]
    assert len(rows) == 5
    text = a["answer"]
    at = [text.index(f"{r['name']} ({r['quantity']} unit(s) sold)") for r in rows]  # each with its own units
    assert at == sorted(at)  # in the calculated order
    assert text.count(rows[0]["name"]) == 1  # the top product is not repeated
    assert a["recommendations"] == [] and not re.search(r"\bstock(ed)?\b", " ".join([text] + a["findings"]))
    assert not {"Stock value (cost)", "Units in stock", "Low-stock variants"} & set(a["key_figures"])


def test_each_product_wording_does_not_list_variants(client, manager_h, demo, unified):  # noqa: F811
    out = ask(client, manager_h, "Show each product's stock and sales this month")
    assert "variant_stock" not in tools(out) and "stock_summary" in tools(out)
    out = ask(client, manager_h, "List all variants with their stock and sales this month")
    assert "variant_stock" in tools(out)  # variant wording still lists variants


def test_mixed_answer_with_partial_variant_list_has_no_repeated_sentence(client, manager_h, demo,  # noqa: F811
                                                                         unified):
    out = ask(client, manager_h, "List all variants with their stock and the best sellers this month")
    vs = next(r["data"]["variant_stock"] for r in out["answer"]["agent_results"] if r["agent"] == "inventory")
    assert vs["truncated"]  # 73 variants, 50 listed
    said = sentences(out["answer"]["answer"])
    assert len(said) == len(set(said)), said
    assert any("list is incomplete" in x for x in said)


def test_more_requested_than_ranked_is_said(client, manager_h, store, unified):  # noqa: F811
    out = ask(client, manager_h, "What were the top 10 best-selling products in the last 30 days?")
    rows = ranking(out)
    assert 0 < len(rows) < 10
    assert f"Only {len(rows)} products are in the ranking, not 10." in out["answer"]["answer"]


# --- model answers --------------------------------------------------------------------------------------------
def _top5(client, manager_h) -> list[tuple[str, str]]:
    return [(r["name"], r["quantity"]) for r in ranking(ask(client, manager_h))]


def test_model_receives_the_whole_ranking_as_facts(client, manager_h, demo, unified, model):  # noqa: F811
    rows = _top5(client, manager_h)
    llm = model(["The top 5 best-selling products were " + ", ".join(f"{n} ({q} units)" for n, q in rows) + "."])
    ask(client, manager_h)
    prompt = llm.calls[-1][1].content
    facts = prompt[prompt.index("Facts:"):]
    at = [facts.index(f"- {n}: {q} units sold") for n, q in rows]
    assert at == sorted(at)
    assert "Stock value at cost" not in prompt  # no stock facts for a sales-only question
    assert "list every product of the Product ranking in the same order" in llm.calls[-1][0].content


@pytest.mark.parametrize("style", ["sentence", "numbered", "followed"])
def test_correct_top_five_answer_is_accepted(client, manager_h, demo, unified, model, style):  # noqa: F811
    rows = _top5(client, manager_h)
    text = {
        "sentence": "The top 5 best-selling products were " + ", ".join(f"{n} ({q} units)" for n, q in rows[:4])
                    + f" and {rows[4][0]} ({rows[4][1]} units).",
        "numbered": "\n".join(f"{i}. {n} - {q} units sold" for i, (n, q) in enumerate(rows, 1)),
        "followed": f"{rows[0][0]} is the best-selling product with {rows[0][1]} units sold, followed by "
                    + ", ".join(f"{n} ({q})" for n, q in rows[1:]) + ".",
    }[style]
    model([text])
    out = ask(client, manager_h)
    assert out["mode"] == "llm", rejected(out)
    assert text in out["answer"]["answer"] and out["answer"]["recommendations"] == []


def _rejected_with(client, manager_h, model, text) -> str:
    model([text])
    out = ask(client, manager_h)
    assert out["mode"] == "fallback", text
    built = ranking(out)
    assert all(r["name"] in out["answer"]["answer"] for r in built)  # the built-in ranking is shown instead
    assert text not in out["answer"]["answer"]
    return rejected(out)


def test_unsupported_quantity_is_rejected(client, manager_h, demo, unified, model):  # noqa: F811
    rows = _top5(client, manager_h)
    text = "The top 5 best-selling products were " + ", ".join(
        f"{n} ({999 if i == 1 else q} units)" for i, (n, q) in enumerate(rows)) + "."
    assert "999" in _rejected_with(client, manager_h, model, text)


def test_wrong_ranking_order_is_rejected(client, manager_h, demo, unified, model):  # noqa: F811
    rows = _top5(client, manager_h)
    swapped = [rows[1], rows[0]] + rows[2:]
    text = "The top 5 best-selling products were " + ", ".join(f"{n} ({q} units)" for n, q in swapped) + "."
    assert "ranking order" in _rejected_with(client, manager_h, model, text)


@pytest.mark.parametrize("keep", [1, 3])
def test_missing_ranking_entries_are_rejected(client, manager_h, demo, unified, model, keep):  # noqa: F811
    rows = _top5(client, manager_h)
    text = "The best-selling products were " + ", ".join(f"{n} ({q} units)" for n, q in rows[:keep]) + "."
    assert f"lists {keep} of the 5 ranked products" in _rejected_with(client, manager_h, model, text)


@pytest.mark.parametrize("advice", ["Keep {top} well stocked.", "Restock {top} soon.", "Reorder {top} this week.",
                                    "You should stock up on {top}."])
def test_excluded_stock_advice_is_rejected(client, manager_h, demo, unified, model, advice):  # noqa: F811
    rows = _top5(client, manager_h)
    text = ("The top 5 best-selling products were " + ", ".join(f"{n} ({q} units)" for n, q in rows) + ". "
            + advice.format(top=rows[0][0]))
    _rejected_with(client, manager_h, model, text)


def test_reorder_level_is_not_advice(client, manager_h, demo, unified, model):  # noqa: F811
    q = "Which items are low on stock? Do not include recommendations."
    out = ask(client, manager_h, q)
    model(["No variants are below their reorder level."])
    out = ask(client, manager_h, q)
    assert out["mode"] == "llm", rejected(out)


# --- shared evidence check (four-agent engine too) ------------------------------------------------------------
TP = {"top_products": {"days": 30, "ranked_by": "quantity", "products": [
    {"name": "Kurti", "quantity": "66", "revenue": "85734.00"},
    {"name": "Shirt", "quantity": "56", "revenue": "89544.00"},
    {"name": "Dress", "quantity": "55", "revenue": "164945.00"},
    {"name": "Jeans", "quantity": "55", "revenue": "120945.00"},
    {"name": "Tee", "quantity": "53", "revenue": "37047.00"}]}}


def test_top_n_size_is_not_read_as_a_product_figure():
    ev = Evidence.from_data(TP)
    ok = "The top 5 best-selling products were Kurti (66 units), Shirt (56 units), Dress (55), Jeans (55) and Tee (53)."
    assert ev.check(ok) == []
    assert ev.check("The top 5 products were Kurti (67 units), Shirt (56 units).")  # a wrong figure still fails
    assert ev.check("Kurti sold 5 units.")  # "5" is no ranking size here
    assert ev.check("The top 9 products were Kurti (66 units), Shirt (56 units).")  # more than were ranked


def test_ranking_list_check():
    ev = Evidence.from_data(TP)
    assert ev.check_ranking_list("Kurti (66), Shirt (56), Dress (55), Jeans (55), Tee (53).", 5) == []
    assert ev.check_ranking_list("Kurti (66), Shirt (56), Jeans (55), Dress (55), Tee (53).", 5) == []  # a tie
    assert "ranking order" in ev.check_ranking_list("Shirt (56), Kurti (66), Dress, Jeans, Tee.", 5)[0]
    assert "missing: Jeans, Tee" in ev.check_ranking_list("Kurti, Shirt, Dress.", 5)[0]
    assert ev.check_ranking_list("Kurti, Shirt, Dress.", 3) == []
    assert ev.check_ranking_list("Kurti is the best seller.", None) == []  # "which product…?" needs one
    assert ev.check_ranking_list("Kurti is the best seller.", 5)  # "top 5" needs five


# --- P2-B real-model formats ------------------------------------------------------------------------------------
# Correct answers in the list formats a small local model writes. They were rejected: an introductory line before
# the list ("Here are the top 5 …:") was checked alone as a ranking naming no product, and rank positions written
# inline ("1. A (66 units), 2. B …", "Rank 3:", "#3") were read as unsupported figures.
def _list_answer(rows, style: str) -> str:
    return {
        "intro_bullets": "Here are the top 5 best-selling products in the selected store over the last 30 days:\n"
                         + "\n".join(f"- {n}: {q} units sold" for n, q in rows),
        "intro_bold_numbered": "Here are the top 5 best-selling products:\n\n"
                               + "\n".join(f"{i}. **{n}**: {q} units" for i, (n, q) in enumerate(rows, 1)),
        "inline_numbered": "The top 5 best-selling products over the last 30 days are: "
                           + ", ".join(f"{i}. {n} ({q} units)" for i, (n, q) in enumerate(rows, 1)) + ".",
        "rank_prefix": " ".join(f"Rank {i}: {n} with {q} units sold." for i, (n, q) in enumerate(rows, 1)),
        "ranked_hash": " ".join(f"{n} ranked #{i} with {q} units sold." for i, (n, q) in enumerate(rows, 1)),
    }[style]


@pytest.mark.parametrize("style", ["intro_bullets", "intro_bold_numbered", "inline_numbered", "rank_prefix",
                                   "ranked_hash"])
def test_correct_list_formats_are_accepted(client, manager_h, demo, unified, model, style):  # noqa: F811
    rows = _top5(client, manager_h)
    model([_list_answer(rows, style)])
    out = ask(client, manager_h)
    assert out["mode"] == "llm", rejected(out)


# Guards for any fix: the same formats with a wrong figure, a wrong rank number or no list must still be rejected.
def test_intro_and_list_with_a_wrong_figure_is_rejected(client, manager_h, demo, unified, model):  # noqa: F811
    rows = _top5(client, manager_h)
    wrong = [rows[0], (rows[1][0], "999")] + rows[2:]
    assert "999" in _rejected_with(client, manager_h, model, _list_answer(wrong, "intro_bullets"))


def test_wrong_rank_number_is_rejected(client, manager_h, demo, unified, model):  # noqa: F811
    rows = _top5(client, manager_h)
    text = _list_answer(rows, "inline_numbered").replace(f"3. {rows[2][0]}", f"7. {rows[2][0]}")
    _rejected_with(client, manager_h, model, text)


def test_intro_line_without_a_list_is_rejected(client, manager_h, demo, unified, model):  # noqa: F811
    _rejected_with(client, manager_h, model, "Here are the top 5 best-selling products:\nSales were strong.")


@pytest.mark.parametrize("style", ["rank_prefix", "ranked_hash", "intro_bold_numbered"])
def test_wrong_rank_in_each_format_is_rejected(client, manager_h, demo, unified, model, style):  # noqa: F811
    rows = _top5(client, manager_h)
    swapped = [rows[0], rows[4], rows[2], rows[3], rows[1]]  # positions 2 and 5 exchanged, figures their own
    text = _list_answer(swapped, style)
    _rejected_with(client, manager_h, model, text)


# --- the shared validator (the four-agent engine's model_answer uses the same unsupported() and check()) -------
ROWS = [(p["name"], p["quantity"]) for p in TP["top_products"]["products"]]


def _valid(text: str) -> list[str]:
    """What model_answer() checks: unsupported figures, then the evidence check."""
    return unsupported([text], TP, "top 5 30") + Evidence.from_data(TP).check(text)


@pytest.mark.parametrize("style", ["intro_bullets", "intro_bold_numbered", "inline_numbered", "rank_prefix",
                                   "ranked_hash"])
def test_shared_validator_accepts_correct_list_formats(style):
    assert _valid(_list_answer(ROWS, style)) == [], style


def test_shared_validator_ties_and_rank_positions():
    tie = [ROWS[0], ROWS[1], ROWS[3], ROWS[2], ROWS[4]]  # Dress and Jeans both sold 55: either order
    assert _valid(_list_answer(tie, "inline_numbered")) == []
    assert "is given rank 2, but it is ranked 3 or 4" in " ".join(_valid("1. Kurti: 66\n2. Dress: 55"))
    assert "is given rank 1, but it is ranked 2" in " ".join(_valid("Shirt ranked #1 with 56 units."))
    assert "is given rank 2, but it is ranked 5" in " ".join(_valid("Rank 1: Kurti with 66 units. Rank 2: Tee "
                                                                  "with 53 units."))
    assert "7" in _valid("1. Kurti (66), 2. Shirt (56), 7. Dress (55).")  # beyond the ranking: still a figure


def test_shared_validator_keeps_figure_checks_with_ranks():
    assert "67" in " ".join(_valid("1. Kurti (67 units), 2. Shirt (56 units)."))  # correct rank, wrong figure
    assert _valid("1. Kurti (66 units), 2. Shirt (56 units), 3. Dress (55 units).") == []
    assert "999" in " ".join(_valid("Rank 1: Kurti with 999 units sold."))
    # a number after a full stop is no rank unless written "Rank N" or "#N": it stays a figure to check
    assert _valid("Tee: 53 units. 9. Kurti") == ["9"]
    assert _valid("Kurti: 66. Shirt: 56. Dress: 55.") == []  # quantities next to names are not ranks


def test_shared_validator_intro_lines():
    ev = Evidence.from_data(TP)
    assert ev.check("Here are the top 5 best-selling products:")  # names no product, introduces nothing
    assert ev.check("Here are the top 5 best-selling products:\nSales were strong.")
    assert ev.check(_list_answer(ROWS, "intro_bullets")) == []
    # the intro is accepted, but each listed line is still checked on its own
    wrong = _list_answer([ROWS[0], ("Shirt", "999")] + ROWS[2:], "intro_bullets")
    assert any("999" in p for p in ev.check(wrong))
    # a ranking sentence that is not an introduction (no colon) must still name a product
    assert ev.check("These are the top 5 best-selling products.\n- Kurti: 66 units sold")


# --- an answer and its reasoning summary are one reply (P2-B real-model run, llama3.2:3b) ------------------------
# The model answered correctly but restated the question in its reasoning summary; that sentence, checked on its
# own, was read as a ranking naming no product. Exact text and evidence from the run:
REAL_TP = {"top_products": {"days": 30, "ranked_by": "quantity", "products": [
    {"name": "Cotton Kurti", "quantity": "72", "revenue": "93528.00"},
    {"name": "Classic Crew T-Shirt", "quantity": "49", "revenue": "34251.00"},
    {"name": "Bomber Jacket", "quantity": "46", "revenue": "183954.00"},
    {"name": "Oxford Formal Shirt", "quantity": "39", "revenue": "62361.00"},
    {"name": "Canvas Sneakers", "quantity": "32", "revenue": "63968.00"}]}}
REAL_ANSWER = ("Top 5 products by units sold: Cotton Kurti (72 units sold), Classic Crew T-Shirt (49 units sold), "
               "Bomber Jacket (46 units sold), Oxford Formal Shirt (39 units sold), Canvas Sneakers (32 units sold)")
REAL_REASONING = ("Based on the product ranking by units sold, the top 5 best-selling products in the selected store "
                  "over the last 30 days are listed.")


def test_real_ollama_answer_and_reasoning_are_accepted():
    ev = Evidence.from_data(REAL_TP)
    assert ev.check(REAL_ANSWER, REAL_REASONING) == []  # as model_answer() checks them
    assert ev.check_ranking("quantity", REAL_ANSWER) == [] and ev.check_ranking_list(REAL_ANSWER, 5) == []
    assert unsupported([REAL_ANSWER, REAL_REASONING], REAL_TP, Q) == []


def test_generic_reasoning_alone_is_still_rejected():
    ev = Evidence.from_data(REAL_TP)
    assert any("without naming a product" in p for p in ev.check(REAL_REASONING))
    # neither text names a ranked product
    assert any("without naming a product" in p for p in ev.check("The top sellers are shown.", REAL_REASONING))
    # a product that is not in the ranking does not count
    assert ev.check("Top products: Silk Saree (72 units sold).", REAL_REASONING)


def test_reasoning_cannot_carry_wrong_claims():
    ev = Evidence.from_data(REAL_TP)
    assert any("described as the top product" in p for p in ev.check(
        REAL_ANSWER, "Bomber Jacket is the best-selling product."))  # wrong top product in the reasoning
    assert any("given rank" in p for p in ev.check(REAL_ANSWER, "Canvas Sneakers ranked #1 by units sold."))
    assert unsupported([REAL_ANSWER, "The top 5 products sold 412 units in total."], REAL_TP, Q) == ["412"]
    wrong = REAL_ANSWER.replace("(49 units sold)", "(94 units sold)")  # a wrong quantity in the answer
    assert any("94" in p for p in ev.check(wrong, REAL_REASONING))


def test_answer_with_restating_reasoning_is_accepted_end_to_end(client, manager_h, demo, unified,  # noqa: F811
                                                                use_llm):  # noqa: F811
    rows = _top5(client, manager_h)
    answer = "Top 5 products by units sold: " + ", ".join(f"{n} ({q} units sold)" for n, q in rows)
    use_llm([{"answer": answer, "reasoning_summary": REAL_REASONING}])
    out = ask(client, manager_h)
    assert out["mode"] == "llm", rejected(out)
    assert answer in out["answer"]["answer"] and out["answer"]["reasoning_summary"] == REAL_REASONING


@pytest.mark.parametrize("reasoning", ["Bomber Jacket is the best-selling product.",
                                       "Based on the ranking, the top 5 products sold 999 units."])
def test_wrong_reasoning_falls_back_end_to_end(client, manager_h, demo, unified, use_llm,  # noqa: F811
                                               reasoning):
    rows = _top5(client, manager_h)
    answer = "Top 5 products by units sold: " + ", ".join(f"{n} ({q} units sold)" for n, q in rows)
    use_llm([{"answer": answer, "reasoning_summary": reasoning}])
    assert ask(client, manager_h)["mode"] == "fallback"


# --- the four-agent engine (AI_ENGINE=legacy, the default) uses the same check ---------------------------------
LEGACY_Q = "What were the top 2 best-selling products in the last 30 days?"


def _legacy(use_llm, finding: str, reasoning: str):  # noqa: F811
    return use_llm([
        {"agents": ["sales"], "reason": "Asks for the best sellers"},
        {"calls": [{"name": "top_products", "args": {"days": 30, "limit": 5}}]},
        {"summary": "Classic Tee (5 units sold) and Bomber Jacket (1 unit sold) are the best sellers.",
         "findings": [finding], "recommendations": []},
        {"answer": "Classic Tee (5 units sold) and Bomber Jacket (1 unit sold) are the top 2 best-selling products.",
         "reasoning_summary": reasoning},
    ])


def test_legacy_generic_finding_and_reasoning_are_accepted(client, manager_h, store, use_llm):  # noqa: F811
    _legacy(use_llm, "The top 2 best-selling products are listed by units sold.",
            "The top 2 best-selling products by units sold are listed.")
    out = ask(client, manager_h, LEGACY_Q)
    assert out["agents"] != ["assistant"] and out["mode"] == "llm", out["answer"]["limitations"]
    assert not [x for x in out["answer"]["limitations"] if "contradicted" in x]


def test_legacy_wrong_top_product_in_a_finding_is_rejected(client, manager_h, store, use_llm):  # noqa: F811
    _legacy(use_llm, "Bomber Jacket is the best-selling product.", "From the product ranking.")
    out = ask(client, manager_h, LEGACY_Q)
    assert out["agents"] != ["assistant"]
    assert any("sales agent summary contradicted the calculated evidence" in x
               for x in out["answer"]["limitations"]), out["answer"]["limitations"]
