"""Read-only replenishment tools for the agents (ARCHITECTURE §12.4).

Every figure comes from the deterministic replenishment engine (`services/replenishment.py`) — the agents only
read and explain it. One snapshot is computed per question, at one instant T, and shared by all agents (so Sales,
Inventory and Replenishment describe the same calculation). The snapshot is built with `persist=False`: missing
spike rows are computed in memory and nothing — no plan, recommendation, spike row or audit entry — is saved.
"""

import threading
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import ProductVariant, ReplenishmentPlan, ReplenishmentRecommendation, utcnow
from app.services import replenishment as rp
from app.services import supplier_pricing as sp
from app.services.queries import local_date

PRIORITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "none": 4}


class RunContext:
    """Shared by the read-only sessions of one assistant run: the instant T and the cached snapshot."""

    def __init__(self, as_of: datetime | None = None):
        self.as_of = as_of or utcnow()
        self.lock = threading.Lock()
        self.snapshot: dict | None = None


def _run(db: Session) -> RunContext:
    run = db.info.get("ai_run")
    if run is None:  # tools called outside an assistant run (tests, scripts): private context
        run = db.info["ai_run"] = RunContext()
    return run


def snapshot(db: Session) -> dict:
    """{as_of, data, config, results: {variant_id: analysis}} — computed once per run, read-only."""
    run = _run(db)
    with run.lock:
        if run.snapshot is None:
            ctx = rp.build_context(db, run.as_of, persist=False)
            results = {vid: rp.analyse_variant(ctx, vid) for vid, v in sorted(ctx.hist.variants.items())
                       if v.is_active}
            run.snapshot = {"as_of": run.as_of, "data": ctx.hist.data_label(run.as_of), "config": ctx.cfg,
                            "ctx": ctx, "results": results}
        return run.snapshot


def s(v) -> str | None:
    if v is None:
        return None
    if isinstance(v, Decimal):
        return format(v.quantize(Decimal("0.01")).normalize(), "f")
    return str(v)


class Pick(BaseModel):
    query: str | None = Field(None, max_length=60, description="SKU or product name filter (optional)")
    limit: int = Field(8, ge=1, le=30)


class PickPriority(Pick):
    priority: str | None = Field(None, pattern="^(critical|high|medium|low)$")


class Sku(BaseModel):
    sku: str = Field(min_length=1, max_length=60)


class Horizon(BaseModel):
    days: int | None = Field(None, ge=1, le=365, description="Defaults to the look-ahead period")


class NoArgs(BaseModel):
    pass


def _select(snap: dict, query: str | None, limit: int, needs_order_first: bool = True) -> list[dict]:
    rows = list(snap["results"].values())
    if query:
        q = query.lower()
        rows = [r for r in rows if q in r["sku"].lower() or q in r["label"].lower()]
    if needs_order_first:
        rows.sort(key=lambda r: (PRIORITY_ORDER[r["priority"]], -(r["figures"]["r"] or 0), r["sku"]))
    return rows[:limit]


def _header(snap: dict) -> dict:
    out = {"as_of": snap["as_of"].isoformat(), "as_of_date": s(local_date(snap["as_of"])), "data": snap["data"],
           "source": "deterministic replenishment calculation (not saved)"}
    if snap["data"] != "actual":
        out["data_note"] = rp.SIMULATED_LABEL
    return out


# ---------------------------------------------------------------- Sales Intelligence


def demand_signals(db: Session, a: Pick) -> dict:
    """Sales velocity, trend, seasonality, spikes and support per variant (the demand side of the plan)."""
    snap = snapshot(db)
    items = []
    for r in _select(snap, a.query, a.limit):
        # `rate` is None for a variant with no forecast at any level (e.g. a new product with no sales history yet).
        tr, rate = r["trend"], r["rate"] or {}
        items.append({
            "sku": r["sku"], "item": r["label"], "units_per_day": s(r["figures"]["r"]), "forecast_level":
            r["forecast_level"], "recent_rate": s((rate.get("recent") or {}).get("rate")),
            "long_rate": s((rate.get("long") or {}).get("rate")), "trend": s(tr.get("t")),
            "trend_raw": s(tr.get("t_raw")),
            "trend_note": tr.get("note"), "falling_demand": r["indicators"]["falling_demand"]["flag"],
            "seasonal": r["seasonal"].get("status"), "spike_days": len(r["spike_evidence"]),
            "today_sold": s(r["figures"]["today_sold"]), "support": r["support"]["level"],
            # Explicit, so a missing rate is never read as zero demand or as a falling trend.
            "forecast_status": "forecast" if r["has_forecast"] else "insufficient sales history (no rate; not zero)"})
    res = snap["results"].values()
    return _header(snap) | {"variants": items, "falling_demand_total": sum(
        1 for r in res if r["indicators"]["falling_demand"]["flag"]),
        "insufficient_history_total": sum(1 for r in res if not r["has_forecast"]),
        "_falling_skus": [r["sku"] for r in res if r["indicators"]["falling_demand"]["flag"]],
        "_no_history_skus": [r["sku"] for r in res if not r["has_forecast"]]}


# ---------------------------------------------------------------- Inventory Intelligence


def inventory_position(db: Session, a: Pick) -> dict:
    """On hand, confirmed incoming (approved POs only), stock position, projected stock-out, excess/dead stock."""
    snap = snapshot(db)
    items = []
    for r in _select(snap, a.query, a.limit):
        f, ind = r["figures"], r["indicators"]
        items.append({
            "sku": r["sku"], "item": r["label"], "on_hand": s(f["on_hand"]), "incoming": s(f["incoming"]),
            "incoming_orders": [{"order_id": o["order_id"], "quantity": s(o["quantity"]),
                                 "expected_date": s(o["expected_date"])} for o in f["incoming_orders"]],
            "stock_position": s(f["stock_position"]), "stock_out_date": s(r["stock_out"]["stock_out_date"]),
            "excess_stock": ind["excess_stock"]["flag"], "excess_units": s(ind["excess_stock"].get("excess_units")),
            "dead_stock": ind["dead_stock"]["flag"]})
    res = snap["results"].values()
    return _header(snap) | {"variants": items,
                            "incoming_units_total": s(sum((r["figures"]["incoming"] for r in res), Decimal(0))),
                            "excess_stock_total": sum(1 for r in res if r["indicators"]["excess_stock"]["flag"]),
                            "dead_stock_total": sum(1 for r in res if r["indicators"]["dead_stock"]["flag"])}


# ---------------------------------------------------------------- Stock Replenishment


def _supplier(r: dict) -> dict | None:
    cmp = r["suppliers"]
    row = next((x for x in cmp["suppliers"] if x["supplier_id"] == cmp["recommended"]), None)
    if row is None:
        return None
    used = row["used"]
    return {"name": row["supplier_name"], "unit_price": s(used["unit_price"]), "price_source": used["source"],
            "price_date": s(used["date"]), "lead_time_days": row["lead_time_days"],
            "lead_time_source": row["lead_time_source"], "arrival_date": s(row["arrival_date"]),
            "feasibility": row["feasibility"], "arrives_late": cmp["arrives_late"],
            "moq": None if not row["moq"] else {k: s(v) for k, v in row["moq"].items()},
            "cheaper_but_late": cmp["lowest_price"] not in (None, cmp["recommended"])}


def replenishment_recommendations(db: Session, a: PickPriority) -> dict:
    """What to order, how much, by when and from whom, with the calculation that produced it."""
    snap = snapshot(db)
    cfg = snap["config"]
    rows = [r for r in snap["results"].values() if r["figures"]["recommended_qty"] > 0]
    if a.priority:
        rows = [r for r in rows if r["priority"] == a.priority]
    if a.query:
        q = a.query.lower()
        rows = [r for r in rows if q in r["sku"].lower() or q in r["label"].lower()]
    rows.sort(key=lambda r: (PRIORITY_ORDER[r["priority"]], -r["lost_sales_value"], r["sku"]))
    all_recs = [r for r in snap["results"].values() if r["figures"]["recommended_qty"] > 0]
    items = []
    for r in rows[:a.limit]:
        f = r["figures"]
        sup = _supplier(r)
        items.append({
            "sku": r["sku"], "item": r["label"], "priority": r["priority"], "recommended_qty": s(f["recommended_qty"]),
            "required_qty": s(f["required_qty"]), "units_per_day": s(f["r"]), "trend": s(f["t"]),
            "window_days": f.get("window_days"), "window_demand": s(f.get("window_demand")),
            "safety_stock": s(f.get("safety_stock")), "stock_position": s(f["stock_position"]),
            "on_hand": s(f["on_hand"]), "incoming": s(f["incoming"]),
            "stock_out_date": s(r["stock_out"]["stock_out_date"]), "order_by": s(r["order_by"]),
            "overdue": r["order_by"] is not None and r["order_by"] < local_date(snap["as_of"]),
            "lost_sales_value": s(r["lost_sales_value"]), "support": r["support"]["level"],
            "forecast_level": r["forecast_level"], "supplier": sup,
            "no_supplier_reason": r["suppliers"]["no_supplier_reason"],
            "festivals": [{"name": e["festival"], "factor": s(e["u"]), "source": e["source"],
                           "simulated": e["simulated"]} for e in r["festivals"] if e["u"] is not None],
            "notes": r["notes"][:3]})
    by_priority = {p: sum(1 for r in all_recs if r["priority"] == p) for p in ("critical", "high", "medium", "low")}
    units = sum((r["figures"]["recommended_qty"] for r in all_recs), Decimal(0))
    value = sum((r["figures"]["recommended_qty"] * Decimal(_supplier(r)["unit_price"])
                 for r in all_recs if _supplier(r)), Decimal(0))
    # Variants below their reorder level for which the calculation recommends no order, and why — so a
    # low-stock flag (a configured threshold) and "no order" (the forecast) are explained, not contradictory.
    levels = dict(db.execute(select(ProductVariant.id, ProductVariant.reorder_level).where(
        ProductVariant.id.in_(list(snap["results"])))).all())
    low_no_order = [
        {"sku": r["sku"], "item": r["label"], "on_hand": s(r["figures"]["on_hand"]),
         "reorder_level": s(Decimal(levels[vid]).normalize()), "incoming": s(r["figures"]["incoming"]),
         "reason": ("insufficient sales history: no forecast, so no quantity is calculated" if not r["has_forecast"]
                    else "forecast demand over lead time + review + safety days is covered by stock and incoming")}
        for vid, r in sorted(snap["results"].items(), key=lambda x: x[1]["sku"])
        if r["figures"]["recommended_qty"] <= 0 and vid in levels and r["figures"]["on_hand"] < levels[vid]]
    quantities = {s(r["figures"]["recommended_qty"]) for r in all_recs} | {s(units)} | {
        s(sup["moq"]["adjusted_qty"]) for r in all_recs if (sup := _supplier(r)) and sup.get("moq")}
    return _header(snap) | {
        "settings": {"review_days": cfg.review_days, "safety_days": cfg.safety_days,
                     "lookahead_days": cfg.lookahead_days, "default_lead_time_days": cfg.default_lead_time_days},
        "total_recommendations": len(all_recs), "by_priority": by_priority, "total_units": s(units),
        "estimated_value": s(value), "variants_analysed": len(snap["results"]),
        "no_forecast": sum(1 for r in snap["results"].values() if not r["has_forecast"]),
        "recommendations": items,
        "low_stock_not_recommended": low_no_order[:10], "low_stock_not_recommended_total": len(low_no_order),
        # Complete sets for checking model text (not shown as tables): what is recommended, and the only order
        # quantities that may be stated.
        "_recommended_skus": sorted(r["sku"] for r in all_recs), "_order_quantities": sorted(quantities),
        # Per SKU: its calculated quantity and, where a supplier minimum applies, the MOQ-adjusted quantity
        # ("SKU=qty"), so a quantity can only be stated for the SKU it was calculated for.
        "_order_quantities_by_sku": sorted(
            {f"{r['sku']}={s(r['figures']['recommended_qty'])}" for r in all_recs}
            | {f"{r['sku']}={s(sup['moq']['adjusted_qty'])}" for r in all_recs
               if (sup := _supplier(r)) and sup.get("moq")})}


def _price_ref(entry: dict | None) -> dict | None:
    if not entry:
        return None
    return {"unit_price": s(entry["unit_price"]), "source": entry["source"], "date": s(entry["date"])}


def supplier_options(db: Session, a: Sku) -> dict:
    """Supplier price comparison for one SKU: lowest price, lowest feasible, MOQ, lead time, sources."""
    snap = snapshot(db)
    r = next((x for x in snap["results"].values() if x["sku"].lower() == a.sku.lower()), None)
    if r is None:
        raise ValueError(f"No active variant with SKU {a.sku}")
    cmp = r["suppliers"]
    rows = []
    for x in cmp["suppliers"]:
        row = {"supplier": x["supplier_name"], "eligible": x["eligible"], "exclusion_reasons": x["exclusion_reasons"]}
        if x["eligible"]:
            used = x["used"]
            listed = used["source"].startswith("price_list")
            row |= {"unit_price": s(used["unit_price"]), "price_source": used["source"],
                    "price_date": s(used["date"]),
                    # A price list is a current offer; purchase history is what was paid before, not a quotation.
                    "price_type": "current price list" if listed
                    else "historical purchase price (not a current quotation)",
                    "price_list_price": _price_ref(x["price_list"]),
                    "purchase_history_price": _price_ref(x["purchase_history"]),
                    "lead_time_days": x["lead_time_days"], "lead_time_source": x["lead_time_source"],
                    "lead_time_note": x["lead_time_note"], "arrival_date": s(x["arrival_date"]),
                    "feasibility": x["feasibility"], "quantity": s(x["quantity"]),
                    # Only a price list records a minimum order; purchase history has none.
                    "min_order_qty": s(used["min_order_qty"]) if listed else None,
                    "moq_source": "price list" if listed else "none recorded (purchase history)",
                    "moq": None if not x["moq"] else {k: s(v) for k, v in x["moq"].items()},
                    "on_time": x["on_time"]["note"]
                    or f"{x['on_time']['on_time']} of {x['on_time']['completed_orders']}"}
        rows.append(row)
    names = {x["supplier_id"]: x["supplier_name"] for x in cmp["suppliers"]}
    # Recommendation (assistant): only a current quotation (price list) can back a recommended supplier; a lowest
    # historical purchase price is shown for reference, never as the recommendation. Same price order as the engine.
    eligible = [x for x in cmp["suppliers"] if x["eligible"]]
    quoted = sorted((x for x in eligible if x["used"]["source"].startswith("price_list")), key=sp.rank_key)
    quoted_feasible = [x for x in quoted if x["feasibility"] == "can meet date"]
    rec = quoted_feasible[0] if quoted_feasible else (quoted[0] if quoted else None)
    tie_notes = []
    if rec and len([x for x in (quoted_feasible or quoted)
                    if x["used"]["unit_price"] == rec["used"]["unit_price"]]) > 1:
        tie_notes.append("Several current quotations share the lowest price; tie broken by lead time → on-time rate "
                         f"(≥ {snap['ctx'].cfg.min_on_time_orders} orders) → more recent price → name")
    if rec:
        basis = ("lowest current quotation (price list) that can meet the required date" if quoted_feasible
                 else "lowest current quotation (price list); none can meet the required date")
        reason = None
    elif eligible:
        basis = None
        reason = ("No supplier can be recommended based on current pricing: historical supplier information is "
                  f"available for {', '.join(x['supplier_name'] for x in eligible)}, but current quotation data is "
                  "missing")
    else:
        basis, reason = None, cmp["no_supplier_reason"]
    so_date = r["stock_out"]["stock_out_date"]
    return _header(snap) | {"sku": r["sku"], "required_date": s(cmp["required_date"]),
                            "stock_out_date": s(so_date) if so_date else None,
                            "recommended_qty": s(r["figures"]["recommended_qty"]),
                            "order_needed": r["figures"]["recommended_qty"] > 0, "suppliers": rows,
                            "recommended": rec["supplier_name"] if rec else None, "recommendation_basis": basis,
                            "lowest_price": names.get(cmp["lowest_price"]),
                            "lowest_current_quotation": quoted[0]["supplier_name"] if quoted else None,
                            "lowest_feasible": names.get(cmp["lowest_feasible"]),
                            "arrives_late": bool(rec) and not quoted_feasible,
                            "tie_notes": tie_notes, "total_cost_note": cmp["total_cost_note"],
                            "no_supplier_reason": reason}


def festival_outlook(db: Session, a: Horizon) -> dict:
    """Festivals/events known at T in the look-ahead window that apply to this store, with their demand factor and
    whether it is historical evidence, a configured assumption or a simulated demo entry."""
    snap = snapshot(db)
    ctx = snap["ctx"]
    days = a.days or ctx.cfg.lookahead_days
    effects = {}
    for r in snap["results"].values():
        for e in r["festivals"]:
            effects.setdefault(e["lineage_id"], e)
    seen = {}
    for cat in {v.category_key for v in ctx.hist.variants.values()}:
        for f in rp.upcoming_festivals(ctx, cat):
            if (f.start_date - ctx.d0).days <= days:
                seen[f.id] = f
    out = []
    for f in sorted(seen.values(), key=lambda f: f.start_date):
        e = effects.get(f.lineage_id, {})
        out.append({"name": f.name, "start": s(f.start_date), "end": s(f.end_date), "prep_days": f.prep_days,
                    "configured_change_pct": s(f.expected_change_pct), "factor": s(e.get("u")),
                    "source": e.get("source") or "no affected item analysed", "simulated": f.is_simulated,
                    "recorded": s(local_date(f.recorded_at))})
    return _header(snap) | {"days": days, "festivals": out}


def latest_saved_plan(db: Session, _: NoArgs) -> dict:
    """The most recent saved plan (generated by a manager on the Replenishment page) and its status counts."""
    plan = db.scalars(select(ReplenishmentPlan).order_by(ReplenishmentPlan.id.desc()).limit(1)).first()
    if plan is None:
        return {"plan": None,
                "note": "No plan has been saved yet; a manager can generate one on the Replenishment page."}
    counts = dict(db.execute(select(ReplenishmentRecommendation.status, func.count())
                             .where(ReplenishmentRecommendation.plan_id == plan.id)
                             .group_by(ReplenishmentRecommendation.status)).all())
    return {"plan": {"id": plan.id, "as_of": s(plan.as_of), "as_of_date": s(plan.as_of_date),
                     "recommendations": sum(counts.values()), "by_status": counts},
            "note": "Saved plans are created and acted on by managers only; the assistant cannot change them."}


def forecast_accuracy(db: Session, _: NoArgs) -> dict:
    """Point-in-time backtest summary (MAE, WAPE, bias vs a naive baseline). Simulated data proves nothing."""
    run = _run(db)
    res = rp.backtest(db, now=run.as_of, max_origins=4, persist=False)
    out = {"status": res["status"], "data": res["data"], "data_note": res["data_note"], "horizon_days":
           res["horizon_days"], "origins": res["origins"]}
    if res.get("point_in_time"):
        groups = res["point_in_time"]["groups"]
        out["groups"] = {g: {k: {m: s(v) for m, v in vals.items()}
                             for k, vals in body.items() if isinstance(vals, dict)} for g, body in groups.items()}
    return out
