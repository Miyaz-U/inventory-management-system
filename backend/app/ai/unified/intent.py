"""What a question asks for, read from its words before any model call (unified assistant only).

The four-agent graph routes on keywords anywhere in the question, so "Do not include sales analysis" counted as a
sales request, "summary" always added sales, and any mention of "SKU" or "variants" listed every variant. Here a
question's exclusions are removed before the capabilities are read, inventory and sales are each chosen only when
the question asks about them, and inventory tools are chosen for what is asked (a summary, a low-stock list,
a variant list...). When the intent is clear, no model call is spent on planning."""

import re
from dataclasses import dataclass, field

from app.ai.evidence import is_supplier_question, ranking_basis
from app.ai.graph import GENERAL_WORDS, INV_WORDS, REPL_WORDS, SALES_WORDS, _has

# "do not include sales analysis", "without recommendations", "no advice", "exclude sales figures"...
_NEG = r"(?:do\s+not|don'?t|dont|never|no|without|exclude|excluding|skip|leave\s+out|omit|not)"
_VERB = r"(?:\s+(?:include|show|give|add|provide|list|mention|need|want))?"
_FILL = r"(?:\s+(?:any|the|me|us|a))*"
SALES_TOPIC = r"sales?(?:\s+(?:analysis|figures?|data|information|details|numbers|trends?|overview|summary))?"
RECS_TOPIC = r"(?:recommendations?|advice|suggestions?|next\s+steps)"
EXCLUDE_SALES_RE = re.compile(rf"\b{_NEG}{_VERB}{_FILL}\s+{SALES_TOPIC}\b", re.I)
EXCLUDE_RECS_RE = re.compile(rf"\b{_NEG}{_VERB}{_FILL}\s+(?:{SALES_TOPIC}\s+(?:or|and|nor)\s+)?{RECS_TOPIC}\b", re.I)
ONLY_RE = re.compile(r"\b(?:only|just|nothing\s+else|solely)\b|^\s*list\b", re.I)
LIST_RE = re.compile(r"\b(?:list|which|show|display|name|for\s+each|each\s+(?:product|item|variant|sku))\b", re.I)
ALL_RE = re.compile(r"\b(?:all|every|each|complete|full)\b", re.I)
VARIANT_LIST_RE = re.compile(r"\b(?:list|show|display)\b.*\b(?:all|every|each)\b.*"
                             r"\b(?:variants?|skus?|items?|products?)\b"
                             r"|\b(?:all|every|each)\s+(?:active\s+)?(?:variants?|skus?)\b", re.I)
SUMMARY_WORDS = ("summary", "overview", "overall", "total", "value", "units", "how much stock", "how many")
LOW_WORDS = ("low", "reorder", "below", "out of", "shortage", "running out")
DEAD_WORDS = ("dead", "slow", "ageing", "aging", "not sell", "unsold")
# Questions about the business as a whole (both capabilities); "summary"/"overall" alone are not enough when the
# question names a topic ("overall stock summary" is a stock question).
BUSINESS_WORDS = ("business", "store doing", "how are we", "how is the store", "health")
ALL_STORES_RE = re.compile(r"\b(?:across|all|every|each|both)\s+(?:of\s+)?(?:the\s+|our\s+|my\s+)?"
                           r"(?:stores|branches|shops|outlets)\b|\bstores\s+(?:combined|together)\b"
                           r"|\b(?:combined|company[- ]wide|business[- ]wide|chain[- ]wide)\s+(?:stock|inventory)\b",
                           re.I)


@dataclass
class Intent:
    capabilities: list[str] | None  # None: no clear topic, the model may choose (or the keyword route)
    reason: str
    exclude_sales: bool = False
    exclude_recommendations: bool = False
    focused: bool = False  # "list only…", "just…": answer that and nothing else
    all_stores: bool = False  # asks across stores: figures stay the selected store's, and the answer says so
    text: str = ""  # the question without its exclusions (what the topics are read from)
    notes: list[str] = field(default_factory=list)


def read(q: str, scope: dict | None = None) -> Intent:
    exclude_sales, exclude_recs = bool(EXCLUDE_SALES_RE.search(q)), bool(EXCLUDE_RECS_RE.search(q))
    text = EXCLUDE_SALES_RE.sub(" ", EXCLUDE_RECS_RE.sub(" ", q)).lower()  # "sales … or recommendations" first
    it = Intent(None, "", exclude_sales, exclude_recs, bool(ONLY_RE.search(text)), bool(ALL_STORES_RE.search(q)),
                text)
    transfer = bool(scope and scope.get("transfer"))
    if _has(text, REPL_WORDS) or is_supplier_question(q) or transfer:
        it.capabilities, it.reason = ["inventory", "sales", "replenishment"], (
            "Replenishment question: the deterministic replenishment calculation, with the sales and inventory "
            "inputs it uses")
        return it
    inv, sales = _has(text, INV_WORDS), _has(text, SALES_WORDS) or bool(ranking_basis(q))
    if exclude_sales:
        sales = bool(ranking_basis(q))
    if _has(text, BUSINESS_WORDS) or (_has(text, GENERAL_WORDS) and not inv and not sales):
        caps = ["inventory"] + ([] if exclude_sales else ["sales"])
        it.capabilities, it.reason = caps, "Overview question" + (" (sales excluded as asked)" if exclude_sales else "")
    elif inv and sales:
        it.capabilities, it.reason = ["inventory", "sales"], "The question asks about both stock and sales"
    elif inv:
        it.capabilities, it.reason = ["inventory"], "Stock question" + (
            " (sales excluded as asked)" if exclude_sales else "")
    elif sales:
        it.capabilities, it.reason = ["sales"], "Sales question"
    return it


def inventory_plan(it: Intent, sku: str | None) -> list[dict]:
    """The inventory tools for what is asked: a summary, a low-stock list, a variant list, dead stock..."""
    text = it.text
    summary, low, listing = _has(text, SUMMARY_WORDS), _has(text, LOW_WORDS), bool(LIST_RE.search(text))
    plan = []
    if low and (listing or not summary):
        full = it.focused or bool(ALL_RE.search(text)) or "for each" in text
        plan.append({"name": "low_stock_items", "args": {"limit": 50 if full else 10}})
    if sku or (VARIANT_LIST_RE.search(text) and not low):
        plan.append({"name": "variant_stock", "args": {"query": sku or "*", "limit": 50}})
    if _has(text, DEAD_WORDS):
        plan.append({"name": "dead_stock", "args": {"days": 60, "limit": 10}})
    if "categor" in text:
        plan.append({"name": "stock_by_category", "args": {}})
    if "movement" in text:
        plan.append({"name": "recent_movements", "args": {"days": 30}})
    # The store-wide figures lead unless the question asks only for one list.
    if summary or not plan or not it.focused:
        plan.insert(0, {"name": "stock_summary", "args": {}})
    return plan
