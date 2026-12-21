"""Supplier price comparison for one variant at instant T (approved plan §4).

Price per supplier, by precedence: a valid price-list entry for the variant → a valid entry for its product → purchase
history (that supplier's most recent purchase of the variant, at most `price_max_age_days` old). When a price list and
purchase history both exist, both are reported with source and date; the one used is marked.

Excluded, with a reason: inactive supplier, price list outside its validity dates, purchase history too old, no price.

Feasibility: arrival = today + lead time (supplier value, else the configured default, labelled an assumption) vs the
required arrival date. Recommended = lowest current quotation (valid price list) that can meet the date; if none can,
the lowest current quotation, flagged "arrives late". A purchase-history price never backs a recommendation: with no
current quotation the supplier is left unassigned ("price confirmation required") and the history is reference only.
Ties: shorter lead time (recorded before assumed) → on-time rate (only with ≥ `min_on_time_orders` completed orders;
sample always shown) → more recent price → name. Never "the most recent
supplier" by default. Total cost is compared only when every eligible supplier has an order charge.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, timedelta
from decimal import ROUND_CEILING, Decimal

from app.schemas.replenishment import ReplenishmentConfig
from app.services.point_in_time import History
from app.services.queries import local_date

HISTORICAL_LABEL = "Uses current supplier lead time and order charge – not as they were on {date}"


def round_up(qty: Decimal, pack: Decimal) -> Decimal:
    """Round up to a whole number of packs (pack 1 = whole units)."""
    if qty <= 0:
        return Decimal(0)
    return (qty / pack).to_integral_value(rounding=ROUND_CEILING) * pack


def _price_entry(p, source: str) -> dict:
    return {"source": source, "unit_price": p.unit_price, "date": p.valid_from, "recorded_at": p.recorded_at,
            "valid_until": p.valid_until, "min_order_qty": p.min_order_qty, "pack_size": p.pack_size,
            "price_id": p.id}


def supplier_prices(hist: History, variant_id: int, t: datetime, cfg: ReplenishmentConfig) -> list[dict]:
    """Every supplier with any known price information for the variant at t, eligible or not."""
    d0 = local_date(t)
    product_id = hist.variants[variant_id].product_id
    lists: dict[int, dict[str, list]] = {}
    for p in hist.prices_known(t):
        if p.variant_id == variant_id or (p.variant_id is None and p.product_id == product_id):
            lists.setdefault(p.supplier_id, {"variant": [], "product": []})[
                "variant" if p.variant_id == variant_id else "product"].append(p)
    history: dict[int, tuple] = {}
    for ts, pdate, s, v, cost in hist.purchases:
        if ts >= t:
            break
        if v == variant_id and (s not in history or pdate >= history[s][0]):
            history[s] = (pdate, cost)
    out = []
    for sid in sorted(set(lists) | set(history)):
        sup = hist.suppliers.get(sid)
        reasons, valid_list = [], None
        for level in ("variant", "product"):
            entries = [p for p in lists.get(sid, {}).get(level, []) if p.is_active]
            ok = [p for p in entries if p.valid_from <= d0 and (p.valid_until is None or p.valid_until >= d0)]
            if ok:
                valid_list = _price_entry(max(ok, key=lambda p: (p.valid_from, p.id)), f"price_list_{level}")
                break
            for p in entries:
                reasons.append(f"{level} price list {'not yet valid' if p.valid_from > d0 else 'expired'} "
                               f"(valid {p.valid_from} to {p.valid_until or 'open'})")
        hist_entry = None
        if sid in history:
            pdate, cost = history[sid]
            age = (d0 - pdate).days
            entry = {"source": "purchase_history", "unit_price": cost, "date": pdate, "age_days": age,
                     "min_order_qty": Decimal(1), "pack_size": Decimal(1)}
            if age <= cfg.price_max_age_days:
                hist_entry = entry
            else:
                reasons.append(f"purchase history from {pdate} is {age} days old (max {cfg.price_max_age_days})")
        used = valid_list or hist_entry
        row = {"supplier_id": sid, "supplier_name": sup.name if sup else f"#{sid}",
               "price_list": valid_list, "purchase_history": hist_entry, "used": used, "eligible": False,
               "exclusion_reasons": reasons}
        if sup is None or not sup.is_active:
            row["exclusion_reasons"] = ["supplier inactive"] + reasons
        elif used is None:
            row["exclusion_reasons"] = reasons or ["no price for this item"]
        else:
            row["eligible"] = True
        out.append(row)
    return out


def is_quotation(r: dict) -> bool:
    """A current quotation: the price used comes from a valid price list (variant or product), not purchase history."""
    return bool(r.get("used")) and r["used"]["source"].startswith("price_list")


def comparison_cost(r: dict) -> Decimal:
    """Total cost used to rank a supplier: goods (unit price × the quantity this supplier would supply, MOQ-adjusted
    when its minimum is higher) + order charge."""
    return r["goods_cost"] + r["order_charge"]


def rank_key(r: dict, by_total: bool = False) -> tuple:
    """Order of eligible suppliers: total cost when comparable (else unit price) → lead time (recorded before
    assumed) → on-time rate (enough orders) → more recent price → name."""
    ot = r["on_time"]
    return (comparison_cost(r) if by_total else r["used"]["unit_price"], r["lead_time_days"],
            r["lead_time_source"] == "default",
            (0, -ot["rate"]) if ot["used"] else (1, Decimal(0)),
            -r["used"]["date"].toordinal(), r["supplier_name"].lower())


def compare(hist: History, variant_id: int, t: datetime, cfg: ReplenishmentConfig,
            qty_for_lead_time: Callable[[int], Decimal], required_date: date | None,
            historical: bool = False) -> dict:
    d0 = local_date(t)
    rows = supplier_prices(hist, variant_id, t, cfg)
    eligible = [r for r in rows if r["eligible"]]
    for r in eligible:
        sup = hist.suppliers[r["supplier_id"]]
        if sup.lead_time_days is not None:
            r["lead_time_days"], r["lead_time_source"] = sup.lead_time_days, "supplier"
        else:
            r["lead_time_days"], r["lead_time_source"] = cfg.default_lead_time_days, "default"
        r["lead_time_note"] = "assumed (configured default)" if r["lead_time_source"] == "default" else "recorded"
        r["arrival_date"] = d0 + timedelta(days=r["lead_time_days"])
        r["feasibility"] = ("can meet date" if required_date is None or r["arrival_date"] <= required_date
                            else "can't meet date")
        n, on_time = hist.on_time_record(r["supplier_id"], t)
        r["on_time"] = {"completed_orders": n, "on_time": on_time,
                        "rate": (Decimal(on_time) / n).quantize(Decimal("0.001")) if n else None,
                        "used": n >= cfg.min_on_time_orders,
                        "note": None if n >= cfg.min_on_time_orders else f"insufficient evidence (n={n})"}
        r["lead_time_need"] = qty_for_lead_time(r["lead_time_days"])  # evidence: need for this lead time alone
    # One common required quantity for every supplier: the largest need over the eligible suppliers' lead times, so
    # the stock is covered whichever supplier is chosen and the quantities (and costs) are comparable.
    common = max((r["lead_time_need"] for r in eligible), default=None)
    basis = next((r["lead_time_days"] for r in eligible if r["lead_time_need"] == common), None)
    for r in eligible:
        sup = hist.suppliers[r["supplier_id"]]
        price = r["used"]["unit_price"]
        pack = r["used"]["pack_size"]
        moq = r["used"]["min_order_qty"]
        need = common
        qty = round_up(need, pack)
        r["required_qty"] = need
        r["base_quantity"] = qty  # the common quantity rounded to this supplier's pack size, before its minimum
        r["moq"] = None
        if qty > 0 and moq > qty:
            adjusted = round_up(moq, pack)
            r["moq"] = {"min_order_qty": moq, "adjusted_qty": adjusted, "extra_units": adjusted - qty,
                        "extra_cost": ((adjusted - qty) * price).quantize(Decimal("0.01")),
                        "decision": "needs manager decision"}
            qty = adjusted  # what this supplier would actually supply; ordering it still needs the manager's decision
        r["quantity"] = qty
        r["order_charge"] = sup.order_charge
        r["goods_cost"] = (qty * price).quantize(Decimal("0.01"))
        if historical:
            r["supplier_settings_label"] = HISTORICAL_LABEL.format(date=d0)

    missing_charge = [r["supplier_name"] for r in eligible if r["order_charge"] is None]
    comparable = bool(eligible) and not missing_charge
    for r in eligible:
        r["total_cost"] = (r["goods_cost"] + r["order_charge"]) if comparable else None
        if r["moq"]:
            r["moq"]["adjusted_total_cost"] = r["total_cost"]

    by_total = comparable and common is not None and common > 0
    ranked = sorted(eligible, key=lambda r: rank_key(r, by_total))
    cheapest = min(eligible, key=rank_key, default=None)
    feasible = [r for r in ranked if r["feasibility"] == "can meet date"]
    # Only a current quotation (valid price list) can back a recommendation. A purchase-history price is reference
    # evidence: with no quotation the supplier stays unassigned and the manager confirms a supplier and price.
    quoted = [r for r in ranked if is_quotation(r)]
    quoted_feasible = [r for r in quoted if r["feasibility"] == "can meet date"]
    recommended = quoted_feasible[0] if quoted_feasible else (quoted[0] if quoted else None)
    tie_notes = []
    if recommended:
        top = rank_key(recommended, by_total)[0]
        same = [r for r in (quoted_feasible or quoted) if rank_key(r, by_total)[0] == top]
        if len(same) > 1:
            tie_notes.append(f"{len(same)} suppliers share the lowest {'total cost' if by_total else 'price'}; tie "
                             "broken by lead time → on-time rate "
                             "(≥ {0} orders) → more recent price → name".format(cfg.min_on_time_orders))
    if recommended:
        reason = None
    elif eligible:
        reason = ("No supplier can be recommended based on current pricing: historical supplier information is "
                  f"available for {', '.join(r['supplier_name'] for r in eligible)}, but current quotation data is "
                  "missing")
    elif rows:
        reason = "No supplier can be recommended: " + "; ".join(
            f"{r['supplier_name']}: {', '.join(r['exclusion_reasons'])}" for r in rows)
    else:
        reason = "No supplier can be recommended: no price information for this item"
    return {
        "suppliers": rows,
        "lowest_price": cheapest["supplier_id"] if cheapest else None,
        "common_required_qty": common,
        "common_qty_lead_time_days": basis,
        "ranking_basis": None if not eligible else (
            "total cost (unit price × quantity + order charge; MOQ-adjusted where the supplier's minimum is higher)"
            if by_total else "unit price" + ("" if comparable else " (total cost not comparable)")),
        "lowest_feasible": feasible[0]["supplier_id"] if feasible else None,
        "lowest_current_quotation": quoted[0]["supplier_id"] if quoted else None,
        "lowest_feasible_quotation": quoted_feasible[0]["supplier_id"] if quoted_feasible else None,
        "recommended": recommended["supplier_id"] if recommended else None,
        "recommendation_basis": None if not recommended else (
            f"lowest {'total-cost ' if by_total else ''}current quotation (price list) that can meet the required "
            "date" if quoted_feasible
            else f"lowest {'total-cost ' if by_total else ''}current quotation (price list); none can meet the "
            "required date"),
        "price_confirmation_required": recommended is None and bool(eligible),
        "arrives_late": bool(recommended) and not quoted_feasible,
        "required_date": required_date,
        "total_cost_note": None if comparable or not eligible else
        "total cost not comparable – order charge missing for " + ", ".join(missing_charge),
        "tie_notes": tie_notes,
        "no_supplier_reason": reason,
        "historical_label": HISTORICAL_LABEL.format(date=d0) if historical else None,
    }
