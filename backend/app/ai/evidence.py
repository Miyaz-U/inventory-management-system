"""Authoritative evidence for the assistant's answers.

The backend calculations (stock queries, low-stock threshold, dead stock, the replenishment calculation) are the
source of truth. Text written by a model is checked against them before it is shown:

* an order quantity stated for a SKU (or product) must be that SKU's own calculated quantity (or its
  supplier-minimum adjusted quantity); a quantity calculated for another SKU is rejected. A quantity stated
  without any SKU must be one of the calculated quantities or the total;
* a SKU or product may only be called low stock / dead stock / falling demand / to be ordered if the
  corresponding calculation says so;
* when the calculation recommends nothing, no order may be advised;
* product-level sales claims (a product's revenue or units, "top product", "best seller") must come from the
  top_products records: a sentence naming a product may only use that product's own quantity and revenue, never
  the store-wide totals of sales_summary, and an answer to a product-ranking question must name a ranked product
  (or say the ranking cannot be verified when no product data was retrieved);
* supplier claims must match supplier_options: no "no supplier data" when suppliers are listed, a historical purchase
  price is never a current offer or quotation, a supplier's ability to meet the required date is as calculated, and
  only the supplier backed by a current quotation (supplier_options.recommended) may be called recommended.

A text that fails is replaced by the built-in (deterministic) explanation. Nothing here calls a model.
"""

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

SKU_RE = re.compile(r"\b(?=[A-Z0-9-]*[A-Z])[A-Z0-9]{2,}(?:-[A-Z0-9]+)+\b")  # needs a letter: not a date
_NUM = r"\d[\d,]*(?:\.\d+)?"
ORDER_RE = re.compile(r"\b(?:re-?order(?:ing)?|order(?:ing)?|re-?stock(?:ing)?|buy(?:ing)?|purchas(?:e|ing)|"
                      r"replenish(?:ing)?|top[- ]up)\b", re.I)
NOT_ORDER_RE = re.compile(r"\bpurchase orders?\b|\border[- ]by\b|\breorder (?:levels?|at|points?|thresholds?)\b|"
                          r"\border value\b|\brecommended orders?\b", re.I)
NEGATION_RE = re.compile(r"\b(?:no|not|don'?t|do not|never|skip|avoid|without|nothing|none|cannot|can't)\b", re.I)
QTY_RE = re.compile(rf"({_NUM})\s*(?:(?:more\s+|additional\s+|extra\s+)?(?:units?|pcs|pieces|nos)\b|[×x](?=\s))", re.I)
# "order 10 of …", "restock about 10" — a number right after the order word (not days, weeks or a percentage)
QTY_AFTER_ORDER_RE = re.compile(
    rf"{ORDER_RE.pattern}\s+(?:(?:about|around|roughly|another|an?\s+extra|at\s+least)\s+)?({_NUM})\b"
    r"(?!\s*(?:days?|weeks?|months?|%|per\s?cent))", re.I)
STOCK_CONTEXT_RE = re.compile(r"^\s*(?:units?|pcs|pieces)?\s*(?:on hand|in stock|left|incoming|sold|a day|per day|"
                              r"remaining|available)", re.I)
CLAIMS = {
    "low": re.compile(r"\blow[- ]stock\b|\blow on stock\b|\brunning low\b|\bbelow (?:its |the )?reorder\b|"
                      r"\bat or below (?:its |the )?reorder\b|\bshort(?:age)? of stock\b", re.I),
    "dead": re.compile(r"\bdead[- ]stock\b|\bno sales in\b|\bnot sold in\b", re.I),
    "falling": re.compile(r"\b(?:falling|declining|decreasing|dropping)\b", re.I),
}
NAMES = {"low": "low stock (below the reorder level)", "dead": "dead stock", "falling": "falling demand",
         "order": "recommended for ordering"}


def _norm(n: str) -> str | None:
    try:
        return format(Decimal(n.replace(",", "")).normalize(), "f")
    except InvalidOperation:
        return None


def _sentences(text: str) -> list[str]:
    return [p for p in re.split(r"(?<=[.!?;])\s+|\n+", text) if p.strip()]


@dataclass
class Evidence:
    """Complete sets from the calculations; `None` means that calculation was not part of this answer."""
    low: set[str] | None = None
    dead: set[str] | None = None
    falling: set[str] | None = None
    no_history: set[str] | None = None
    order: set[str] | None = None  # SKUs the replenishment calculation recommends ordering
    quantities: set[str] | None = None  # all calculated order quantities + the total (for text naming no SKU)
    sku_quantities: dict[str, set[str]] = field(default_factory=dict)  # SKU -> its own allowed quantities
    total_recommendations: int | None = None
    names: dict[str, set[str]] = field(default_factory=dict)  # product / item name (lower case) -> SKUs
    records: int | None = None  # inventory records the tools returned (variant_stock total, else active variants)
    products: dict[str, dict] | None = None  # top_products rows by lower-case name; None = not retrieved
    ranked_by: str | None = None
    ranking_days: int | None = None
    suppliers: dict[str, dict] | None = None  # supplier_options rows by lower-case name; None = not retrieved
    lowest_price: str | None = None  # supplier with the lowest eligible price (supplier_options)
    recommended_supplier: str | None = None  # backed by a current quotation; None = no supplier is recommended

    @classmethod
    def from_data(cls, *datas: dict) -> "Evidence":
        ev = cls()
        for data in datas:
            if (low := data.get("low_stock_items")) is not None:
                ev.low = set(low.get("_skus", []))
            if (dead := data.get("dead_stock")) is not None:
                ev.dead = set(dead.get("_skus", []))
            if (ds := data.get("demand_signals")) is not None:
                ev.falling, ev.no_history = set(ds.get("_falling_skus", [])), set(ds.get("_no_history_skus", []))
            if (rr := data.get("replenishment_recommendations")) is not None:
                ev.order = set(rr.get("_recommended_skus", []))
                ev.quantities = {q for x in rr.get("_order_quantities", []) if (q := _norm(x))}
                ev.sku_quantities = {}
                for pair in rr.get("_order_quantities_by_sku", []):
                    sku, _, qty = pair.rpartition("=")
                    if sku and (q := _norm(qty)):
                        ev.sku_quantities.setdefault(sku, set()).add(q)
                ev.total_recommendations = rr.get("total_recommendations")
            if (vs := data.get("variant_stock")) is not None:
                ev.records = vs.get("total", len(vs.get("variants", [])))
            elif (st := data.get("stock_summary")) and ev.records is None:
                ev.records = st.get("active_variants")
            if (so := data.get("supplier_options")) is not None:
                ev.suppliers = {r["supplier"].lower(): r for r in so.get("suppliers", []) if r.get("supplier")}
                ev.lowest_price = so.get("lowest_price")
                ev.recommended_supplier = so.get("recommended")
            if (tp := data.get("top_products")) is not None:
                ev.products = {p["name"].lower(): p for p in tp.get("products", []) if p.get("name")}
                ev.ranked_by, ev.ranking_days = tp.get("ranked_by", "quantity"), tp.get("days")
            for rows in _rows(data):
                for row in rows:
                    if isinstance(row, dict) and row.get("sku"):
                        for key in ("product", "item", "name"):
                            if isinstance(row.get(key), str) and len(row[key]) >= 4:
                                ev.names.setdefault(row[key].lower(), set()).add(row["sku"])
        return ev

    def known(self, kind: str) -> set[str] | None:
        return {"low": self.low, "dead": self.dead, "falling": self.falling, "order": self.order}[kind]

    def check(self, *texts: str) -> list[str]:
        """Problems with claims in the texts (empty list = consistent with the calculations)."""
        problems: list[str] = []
        for text in texts:
            for sent in _sentences(text or ""):
                problems += self._check_sentence(sent)
        return list(dict.fromkeys(problems))

    def _mentioned(self, sent: str) -> list[tuple[str, set[str]]]:
        out = [(sku, {sku}) for sku in SKU_RE.findall(sent)]
        low = sent.lower()
        out += [(name, skus) for name, skus in self.names.items() if name in low]
        return out

    def _check_sentence(self, sent: str) -> list[str]:
        problems = []
        mentioned = self._mentioned(sent)
        negated = bool(NEGATION_RE.search(sent))
        for kind, rx in CLAIMS.items():
            known = self.known(kind)
            if known is None or negated or not rx.search(sent):
                continue
            for label, skus in mentioned:
                if not skus & known:
                    problems.append(f"'{label}' is described as {NAMES[kind]}, but the calculation does not say so")
        if self.records and EMPTY_CLAIM_RE.search(sent):
            problems.append(f"says no inventory records were found, but the tools returned {self.records}")
        order_claim = bool(ORDER_RE.search(NOT_ORDER_RE.sub(" ", sent))) and not negated
        if order_claim:
            if self.order is not None:
                for label, skus in mentioned:
                    if not skus & self.order:
                        problems.append(f"'{label}' is advised for ordering, but the replenishment calculation "
                                        "recommends no order for it")
            elif self.low is not None:  # no replenishment calculation: only variants below their reorder level
                for label, skus in mentioned:
                    if not skus & self.low:
                        problems.append(f"'{label}' is advised for reordering, but it is not strictly below its "
                                        "reorder level")
            problems += self._check_quantities(sent, mentioned)
            if self.total_recommendations == 0:
                problems.append("advises ordering, but the replenishment calculation currently recommends no orders")
        if self.products is not None:
            problems += self._check_products(sent, negated)
        if self.suppliers:
            problems += self._check_suppliers(sent)
        return problems

    def _check_suppliers(self, sent: str) -> list[str]:
        problems = []
        eligible = [r for r in self.suppliers.values() if r["eligible"]]
        if NO_SUPPLIER_RE.search(sent):
            problems.append(f"says there is no supplier data, but the supplier comparison lists "
                            f"{len(self.suppliers)} supplier(s)")
        elif eligible and NO_PRICE_RE.search(sent):
            problems.append("says the supplier price or lead time cannot be determined, but the supplier comparison "
                            "gives them")
        for clause in CLAUSE_RE.split(sent):
            low = clause.lower()
            excluded = [r for n, r in self.suppliers.items() if n in low and not r["eligible"]]
            if excluded and (CHEAPEST_RE.search(clause) or ELIGIBLE_CLAIM_RE.search(clause)) \
                    and not NEGATION_RE.search(clause):
                problems.append(f"'{excluded[0]['supplier']}' is described as eligible or cheapest, but it is excluded "
                                f"({'; '.join(excluded[0].get('exclusion_reasons', []))})")
            named = [r for n, r in self.suppliers.items() if n in low and r["eligible"]]
            if len(named) != 1:
                continue
            r = named[0]
            if CHEAPEST_RE.search(clause) and not NEGATION_RE.search(clause) and self.lowest_price and \
                    r["supplier"] != self.lowest_price:
                problems.append(f"'{r['supplier']}' is described as the cheapest supplier, but the lowest eligible "
                                f"price is {self.lowest_price}'s")
            if RECOMMEND_RE.search(clause) and not NEGATION_RE.search(clause) and \
                    r["supplier"] != self.recommended_supplier:
                problems.append(
                    f"'{r['supplier']}' is described as the recommended supplier, but "
                    + (f"the recommended supplier is {self.recommended_supplier}" if self.recommended_supplier else
                       "no supplier is recommended (no current quotation backs a recommendation)"))
            if (r["price_type"].startswith("historical") and CURRENT_PRICE_RE.search(clause)
                    and not NEGATION_RE.search(clause) and not MISSING_RE.search(clause)):
                problems.append(f"'{r['supplier']}' has only a historical purchase price (from {r['price_date']}), "
                                "but it is described as a current price or quotation")
            cannot = CANNOT_MEET_RE.search(clause)
            if cannot and r["feasibility"] == "can meet date":
                problems.append(f"'{r['supplier']}' is described as unable to meet the date, but the comparison says "
                                "it can meet the required date")
            elif not cannot and CAN_MEET_RE.search(clause) and r["feasibility"] != "can meet date":
                problems.append(f"'{r['supplier']}' is described as able to meet the date, but the comparison says it "
                                f"arrives {r['arrival_date']}, after the required date")
        return problems

    def _named_products(self, text: str) -> list[str]:
        low = text.lower()
        return [n for n in self.products or {} if n in low]

    def _product_figures(self, names: list[str]) -> set[str]:
        allowed = {str(self.ranking_days)} if self.ranking_days else set()
        for n in names:
            row = self.products[n]
            for key in ("quantity", "revenue"):
                if (v := _norm(str(row.get(key, "")))) is not None:
                    allowed |= {v, format(Decimal(v).quantize(Decimal("1")).normalize(), "f")}  # ₹ shown rounded
        return allowed

    def _check_products(self, sent: str, negated: bool) -> list[str]:
        problems = []
        named = self._named_products(sent)
        claim = RANK_CLAIM_RE.search(sent) or (TOP_SALES_RE.search(sent) and (named or PRODUCT_WORD_RE.search(sent)))
        if claim and not negated:
            if not named:
                problems.append("states a product ranking without naming a product from the product-level sales "
                                "data (top_products)")
            elif len(named) == 1 and SINGLE_TOP_RE.search(sent):
                basis = claim_basis(sent) or self.ranked_by
                if basis == self.ranked_by and self.products:
                    key = "revenue" if basis == "revenue" else "quantity"
                    best = max(Decimal(str(r[key])) for r in self.products.values())
                    top = [r["name"] for r in self.products.values() if Decimal(str(r[key])) == best]
                    if named[0] not in {t.lower() for t in top}:
                        problems.append(f"'{self.products[named[0]]['name']}' is described as the top product by "
                                        f"{'revenue' if key == 'revenue' else 'units sold'}, but the product-level "
                                        f"sales data shows {' and '.join(top)}")
        # A sentence (or, with several products, each clause) about a product's sales may only use that product's
        # own figures: store-wide totals (gross/net sales, refunds, bills, items) must not be attributed to it.
        parts = [sent] if len(named) <= 1 else CLAUSE_RE.split(sent)
        for part in parts:
            here = self._named_products(part) if len(named) > 1 else named
            if not here or not SALES_CTX_RE.search(part):
                continue
            bad = sorted(figures(part)[0] - self._product_figures(here))
            if bad:
                label = " and ".join(self.products[n]["name"] for n in here)
                problems.append(f"figures {', '.join(bad)} are stated for '{label}', but they are not that product's "
                                "own quantity or revenue in the product-level sales data")
        return problems

    def check_supplier_request(self, question: str, *texts: str) -> list[str]:
        """A supplier-comparison question answered without a comparison must say so (SKU missing or not found)."""
        if self.suppliers is not None or not is_supplier_question(question):
            return []
        if NO_COMPARISON_RE.search(" ".join(t for t in texts if t)):
            return []
        return ["the question asks for a supplier comparison, but none was made (no valid SKU), and the answer "
                "does not say so"]

    def check_ranking(self, basis: str | None, *texts: str) -> list[str]:
        """An answer to a product-ranking question must rest on the top_products records."""
        if not basis:
            return []
        joined = " ".join(t for t in texts if t)
        if not self.products:
            if UNVERIFIED_RE.search(joined):
                return []
            return ["the question asks for a product ranking, but " + (
                "no product-level sales data was retrieved" if self.products is None
                else "no product sales were recorded in the period") + ", and the answer does not say so"]
        if not self._named_products(joined):
            return ["the answer to a product-ranking question names no product from the product-level sales data "
                    "(top_products)"]
        return []

    def _check_quantities(self, sent: str, mentioned: list[tuple[str, set[str]]]) -> list[str]:
        """Pair each stated order quantity with the SKU(s) of its clause ("12 units of A-1 and 30 of B-2" →
        12↔A-1, 30↔B-2) and require that SKU's own calculated quantity. If the clause names no SKU but the
        sentence names exactly one, that SKU is used; with none at all, any calculated quantity or the total."""
        problems = []
        for clause in CLAUSE_RE.split(sent):
            if not (found := _quantities(clause)):
                continue
            here = self._mentioned(clause) or (mentioned if len(mentioned) == 1 else [])
            for raw in found:
                q = _norm(raw)
                if not here:
                    if q is None or not self.quantities or q not in self.quantities:
                        problems.append(f"order quantity {raw} is not a quantity from the replenishment calculation")
                    continue
                for label, skus in here:
                    allowed = set().union(*(self.sku_quantities.get(x, set()) for x in skus))
                    if q is not None and q in allowed:
                        continue
                    others = sorted(x for x, qs in self.sku_quantities.items() if q in qs and x not in skus)
                    problems.append(
                        f"order quantity {raw} for '{label}' is not its calculated quantity"
                        + (f" ({', '.join(sorted(allowed))})" if allowed else " (none is calculated for it)")
                        + (f"; {raw} is the quantity calculated for {', '.join(others[:3])}" if others else ""))
        return problems


# --- suppliers -----------------------------------------------------------------------------------------------
NO_SUPPLIER_RE = re.compile(
    r"\bno suppliers?\b[^.]{0,20}?\b(?:data|information|records?|details|prices?|pricing)\b|"
    r"\bsuppliers? (?:data|information|details|records?|pricing) (?:is |are |was |were )?"
    r"(?:not available|unavailable|missing|empty)\b|"
    r"\bno suppliers? (?:are |is |were |was )?(?:available|found|listed|recorded)\b", re.I)
NO_PRICE_RE = re.compile(r"\b(?:lowest |available |unit |purchase |supplier )?(?:price|lead time)s?\b[^.]{0,60}?"
                         r"\b(?:cannot|can't|could not|couldn't) be (?:determined|found|calculated|given)\b|"
                         r"\b(?:cannot|can't|unable to) determine (?:the |a |any )?(?:lowest |available |unit )?"
                         r"(?:price|lead time)|"
                         r"\bno (?:lowest |available |unit )*(?:price|lead time)\b[^.]{0,60}?\bcan be determined\b",
                         re.I)
CURRENT_PRICE_RE = re.compile(r"\bcurrent(?:ly)?\b|\bquot(?:e|es|ed|ation|ations)\b|\boffer(?:s|ed|ing)?\b|"
                              r"\bprice[- ]list\b", re.I)
CHEAPEST_RE = re.compile(r"\bcheapest\b|\blowest[- ](?:unit[- ])?(?:price|priced|cost)\b|\bleast expensive\b|"
                         r"\bbest price\b", re.I)
MISSING_RE = re.compile(r"\bmissing\b|\bunavailable\b|\black(?:s|ing)?\b|\babsent\b", re.I)
RECOMMEND_RE = re.compile(r"\brecommend\w*|\bbest supplier\b|\bpreferred supplier\b|\bsuggested supplier\b|"
                          r"\b(?:should|could) (?:order|buy|purchase) from\b|\bgo with\b", re.I)
ELIGIBLE_CLAIM_RE = re.compile(r"\beligible\b|\brecommended\b", re.I)
SUPPLIER_Q_RE = re.compile(r"\b(?:suppliers?|vendors?)\b", re.I)
SUPPLIER_ASK_RE = re.compile(r"\bcompar\w*|\bcheap\w*|\blowest\b|\bprices?\b|\bmoq\b|\bminimum order\b|"
                             r"\blead[- ]times?\b|\bquot\w*|\bbest\b|\bwhich\b", re.I)
NO_COMPARISON_RE = re.compile(r"\bnot found\b|\bno sku\b|\bno supplier comparison\b|\bcould not be retrieved\b|"
                              r"\bcannot be compared\b|\bnot (?:be )?verif\w*|\b(?:not available|unavailable)\b|"
                              r"\bname (?:a|one) sku\b", re.I)


def is_supplier_question(question: str) -> bool:
    """Asks to compare suppliers / supplier prices, MOQ or lead times (one SKU's supplier comparison)."""
    q = question or ""
    return bool(SUPPLIER_Q_RE.search(q) and SUPPLIER_ASK_RE.search(q))


CANNOT_MEET_RE = re.compile(r"\b(?:cannot|can't|can not|unable to|won't|will not|could not|couldn't)\s+"
                            r"(?:meet|deliver|arrive|make)\b|\barrives? (?:too )?late\b|\btoo late\b|"
                            r"\bafter the required\b|\bnot (?:in time|feasible)\b|\binfeasible\b", re.I)
CAN_MEET_RE = re.compile(r"\bcan (?:meet|deliver|arrive|make)\b|\b(?:arrives?|delivers?|deliver) (?:in time|"
                         r"before the required|by the required)\b|\bfeasible\b|\bon schedule\b", re.I)


# --- product-level sales -------------------------------------------------------------------------------------
_TOP = r"(?:top|best|leading|highest|biggest|largest|number one|#1)"
RANK_CLAIM_RE = re.compile(
    rf"\b(?:best|top)[- ]sell(?:er|ers|ing)\b|\b{_TOP}[- ](?:[\w-]+\s+){{0,2}}?(?:products?|items?|styles?|sellers?)\b|"
    r"\b(?:most|least)[- ](?:sold|popular)\b", re.I)
TOP_SALES_RE = re.compile(r"\b(?:highest|most|largest|biggest|top)\s+(?:net\s+|gross\s+)?(?:sales|revenue)\b", re.I)
SINGLE_TOP_RE = re.compile(r"\b(?:highest|most|largest|biggest|number one|#1)\b|"
                           r"\b(?:top|best|leading)[- ](?:[\w-]+\s+){0,2}?(?:product|item|style|seller)\b(?!s)|"
                           r"\bbest[- ]selling\b", re.I)
PRODUCT_WORD_RE = re.compile(r"\b(?:products?|items?|styles?|articles?)\b", re.I)
SALES_CTX_RE = re.compile(r"\b(?:revenue|sales?|sold|sell(?:s|ing)?|earn\w*|generat\w*|income|turnover|units?|"
                          r"bills?|rs\.?|inr)\b|₹", re.I)
UNVERIFIED_RE = re.compile(r"\bcannot be verified\b|\bcan't be verified\b|\bnot (?:be )?verif\w*\b|"
                           r"\b(?:not available|unavailable)\b|\bno product(?:-level)? (?:sales|data)\b|"
                           r"\bno (?:product )?sales (?:were|was) recorded\b", re.I)
_RANK_Q_SALES_RE = re.compile(r"\b(?:sales?|sold|sell(?:s|ing|ers?)?|revenue|earn\w*|income|turnover|popular)\b", re.I)
_RANK_Q_TOP_RE = re.compile(r"\b(?:highest|top|best|most|largest|biggest|leading|number one|rank(?:ing|ed)?)\b", re.I)
_RANK_Q_PRODUCT_RE = re.compile(r"\b(?:products?|items?|styles?|articles?|sellers?)\b|\bbest[- ]selling\b", re.I)
_REVENUE_RE = re.compile(r"\b(?:revenue|earn\w*|income|turnover|value|amount|money|rupees?|inr)\b|₹|"
                         r"\b(?:highest|most|largest|biggest|top)\s+(?:net\s+|gross\s+)?sales\b|"
                         r"\bby (?:net |gross )?sales\b", re.I)


def ranking_basis(question: str) -> str | None:
    """'revenue' or 'quantity' when the question asks which product(s) sell best; None otherwise."""
    q = question or ""
    if not (_RANK_Q_TOP_RE.search(q) and _RANK_Q_PRODUCT_RE.search(q) and _RANK_Q_SALES_RE.search(q)):
        return None
    return "revenue" if _REVENUE_RE.search(q) else "quantity"


def claim_basis(sent: str) -> str | None:
    if _REVENUE_RE.search(sent):
        return "revenue"
    if re.search(r"\b(?:sold|units?|selling|sellers?|quantity|popular)\b", sent, re.I):
        return "quantity"
    return None


EMPTY_CLAIM_RE = re.compile(
    r"\bno (?:inventory|stock|variant|product)s? (?:data|records?|rows?|results?|information)\b|"
    r"\b(?:inventory|stock|variant|product)s? (?:data|records?|information) (?:is |are |was |were )?"
    r"(?:not available|unavailable|missing|empty)\b|"
    r"\bno (?:active |matching )?(?:variants?|products?|records?|items?) (?:were |was )?"
    r"(?:found|returned|retrieved|available)\b|"
    r"\b(?:could not|couldn't|unable to|failed to) (?:find|retrieve|load|get)\b", re.I)
QTY_OF_SKU_RE = re.compile(rf"({_NUM})\s+of\s+(?={SKU_RE.pattern})")
CLAUSE_RE = re.compile(r";|,(?!\d{3})|\band\b|\bthen\b|\bplus\b", re.I)


def _quantities(text: str) -> list[str]:
    found = [m.group(1) for m in QTY_RE.finditer(text)
             if not STOCK_CONTEXT_RE.match(text[m.end():])]  # "25 units on hand" is a stock figure
    found += [m.group(1) for m in QTY_AFTER_ORDER_RE.finditer(text)]
    found += [m.group(1) for m in QTY_OF_SKU_RE.finditer(text)]  # "… then 25 of SKU-B"
    return list(dict.fromkeys(found))


def _rows(data: dict):
    for tool in data.values():
        if isinstance(tool, dict):
            for v in tool.values():
                if isinstance(v, list):
                    yield v


def public(data):
    """Tool data without the internal evidence sets (keys starting with '_'), e.g. for a model prompt."""
    if isinstance(data, dict):
        return {k: public(v) for k, v in data.items() if not str(k).startswith("_")}
    if isinstance(data, list):
        return [public(v) for v in data]
    return data


def dedupe(items: list[str]) -> list[str]:
    """Drop repeated findings (same words, ignoring case, spacing and the final full stop)."""
    seen, out = set(), []
    for x in items:
        key = re.sub(r"\s+", " ", x).strip().rstrip(".").lower()
        if key and key not in seen:
            seen.add(key)
            out.append(x)
    return out


def calculation_statement(rr: dict | None) -> str | None:
    """The replenishment calculation's result in one sentence (always shown on replenishment answers)."""
    if rr is None:
        return None
    no_fc = rr.get("no_forecast", 0)
    history = (f" {no_fc} of them have too little sales history for a forecast, so no quantity is calculated "
               "for those (missing history is not treated as zero demand).") if no_fc else ""
    if not rr.get("total_recommendations"):
        return ("Calculated result: the replenishment calculation currently recommends no orders "
                f"(0 of {rr.get('variants_analysed', 0)} variants analysed on {rr.get('as_of_date')}).{history}")
    return (f"Calculated result: the replenishment calculation recommends ordering {rr['total_units']} units across "
            f"{rr['total_recommendations']} of {rr.get('variants_analysed', 0)} variants (as of "
            f"{rr.get('as_of_date')}).{history}")


# ---------------------------------------------------------------- figures in model text
# Every number a model states must be a figure the tools returned (or the question / verified results contain).
# What is NOT a figure claim: digits inside identifiers (SKU "TSH100-BLA-S", style code "TSH100") and list
# numbering ("1. …"). Dates are checked as whole dates, not as loose day/month numbers. Everything else —
# quantities, prices, percentages, totals — must match a value in the evidence exactly (after removing grouping
# commas and trailing zeros). Rounded, converted ("5.1 lakh") or calculated values are rejected.
FIGURE_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")
_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
           "november", "december")
_MONTH_NO = {m: i for i, m in enumerate(_MONTHS, 1)} | {m[:3]: i for i, m in enumerate(_MONTHS, 1)} | {"sept": 9}
_MON = r"(" + "|".join(sorted(_MONTH_NO, key=len, reverse=True)) + r")\.?"
ISO_DATE_RE = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})"
                         r"(?:[T ]\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?")
DMY_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
D_MON_RE = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+{_MON}\b(?:,?\s+(\d{{4}})\b)?", re.I)
MON_D_RE = re.compile(rf"\b{_MON}\s+(\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s+(\d{{4}})\b)?", re.I)
# Identifiers: SKUs, or a word of 2+ letters followed by digits ("TSH100", "JNS32W"); not "Rs450"/"INR450".
# Identifiers (SKUs, style codes) are not figures; a duration such as "14-day" is not an identifier: its number is
# checked like any other figure.
_DURATION_WORD = r"\b\d+-(?:days?|weeks?|months?|years?|hours?|minutes?)\b"
IDENT_RE = re.compile(rf"(?!{_DURATION_WORD}){SKU_RE.pattern}|"
                      rf"\b(?!(?:rs|inr)\d)[A-Za-z]{{2,}}\d[A-Za-z0-9]*(?:-[A-Za-z0-9]+)*\b", re.I)
LIST_MARK_RE = re.compile(r"(?m)^\s*(?:\(?\d{1,2}[.)]|#\d{1,2}[.:]?|step\s+\d{1,2}[.:])\s+", re.I)


def _date_key(y, m, d) -> str | None:
    m, d = int(m), int(d)
    if not (1 <= m <= 12 and 1 <= d <= 31):
        return None
    return f"{int(y):04d}-{m:02d}-{d:02d}" if y else f"{m:02d}-{d:02d}"


def figures(text: str) -> tuple[set[str], set[str]]:
    """(numbers, dates) stated in a text. Dates are 'YYYY-MM-DD' or, without a year, 'MM-DD'."""
    dates: set[str] = set()

    def grab(key: str | None, m: re.Match) -> str:
        if key is None:
            return m.group(0)  # not a real date: leave the digits to be checked as numbers
        dates.add(key)
        return " "

    text = ISO_DATE_RE.sub(lambda m: grab(_date_key(*m.groups()[:3]), m), text or "")
    text = DMY_RE.sub(lambda m: grab(_date_key(m[3], m[2], m[1]), m), text)
    text = D_MON_RE.sub(lambda m: grab(_date_key(m[3], _MONTH_NO[m[2].lower()], m[1]), m), text)
    text = MON_D_RE.sub(lambda m: grab(_date_key(m[3], _MONTH_NO[m[1].lower()], m[2]), m), text)
    text = IDENT_RE.sub(" ", text)
    text = LIST_MARK_RE.sub(" ", text)
    return {n for x in FIGURE_RE.findall(text) if (n := _norm(x)) is not None}, dates


def evidence_figures(*sources) -> tuple[set[str], set[str]]:
    """Numbers and dates the evidence contains: numeric values, plus figures in its text (names, notes)."""
    nums: set[str] = set()
    dates: set[str] = set()

    def walk(v) -> None:
        if v is None or isinstance(v, bool):
            return
        if isinstance(v, (int, float, Decimal)):
            if (n := _norm(str(v))) is not None:
                nums.add(n)
        elif isinstance(v, str):
            if FIGURE_RE.fullmatch(v.strip()) and (n := _norm(v.strip())) is not None:
                nums.add(n)
            else:
                a, b = figures(v)
                nums.update(a)
                dates.update(b)
        elif isinstance(v, dict):
            for k, x in v.items():
                walk(k)
                walk(x)
        elif isinstance(v, (list, tuple, set)):
            for x in v:
                walk(x)
        else:
            walk(str(v))

    for src in sources:
        walk(src)
    # A full date also supports the same date without its year, and its year on its own ("in 2026").
    for d in [d for d in dates if len(d) == 10]:
        dates.add(d[5:])
        nums.add(str(int(d[:4])))
    return nums, dates


def unsupported(texts, *sources) -> list[str]:
    """Figures in model texts that the evidence does not contain (empty list = every figure is supported)."""
    allowed_nums, allowed_dates = evidence_figures(*sources)
    used_nums, used_dates = set(), set()
    for t in texts:
        a, b = figures(t)
        used_nums |= a
        used_dates |= b
    bad_dates = {d for d in used_dates if d not in allowed_dates}
    return sorted(used_nums - allowed_nums) + sorted(bad_dates)
