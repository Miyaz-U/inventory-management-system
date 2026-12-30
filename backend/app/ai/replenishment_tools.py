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

from app.models import ProductVariant, ReplenishmentPlan, ReplenishmentRecommendation, Store, User, utcnow
from app.services import replenishment as rp
from app.services.queries import local_date
from app.services.stores import can_access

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
            from app.ai.tools import store_id
            ctx_store = db.get(Store, store_id(db))
            ctx = rp.build_context(db, run.as_of, persist=False, store=ctx_store)
            results = {vid: rp.analyse_variant(ctx, vid) for vid, v in sorted(ctx.hist.variants.items())
                       if v.is_active}
            run.snapshot = {"as_of": run.as_of, "data": ctx.hist.data_label(run.as_of), "config": ctx.cfg,
                            "ctx": ctx, "results": results, "store": _store_ref(ctx_store)}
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


class TransferCheck(BaseModel):
    sku: str = Field(min_length=1, max_length=60)
    store: str | None = Field(None, max_length=20, description="Receiving store code (default: the selected store)")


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


def _store_ref(store: Store | None) -> dict | None:
    return {"id": store.id, "code": store.code, "name": store.name} if store else None


def _header(snap: dict) -> dict:
    out = {"as_of": snap["as_of"].isoformat(), "as_of_date": s(local_date(snap["as_of"])), "data": snap["data"],
           "source": "deterministic replenishment calculation (not saved)",
           "store": snap.get("store")}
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
    """On hand, incoming (approved purchase orders, plus stock transferred to this store and still in transit),
    stock position, projected stock-out, excess/dead stock."""
    snap = snapshot(db)
    items = []
    for r in _select(snap, a.query, a.limit):
        f, ind = r["figures"], r["indicators"]
        items.append({
            "sku": r["sku"], "item": r["label"], "on_hand": s(f["on_hand"]), "incoming": s(f["incoming"]),
            "in_transit": s(f.get("in_transit", Decimal(0))),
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
            "price_confirmation_required": bool(r["suppliers"].get("price_confirmation_required")),
            "no_supplier_reason": r["suppliers"]["no_supplier_reason"],
            "festivals": [{"name": e["festival"], "factor": s(e["u"]), "source": e["source"],
                           "simulated": e["simulated"]} for e in r["festivals"] if e["u"] is not None],
            "notes": r["notes"][:3],
            "required_arrival": s(r["required_arrival"]),
            "transfer_options": (opts := _transfer_options(db, snap, r)),
            # options | no_eligible_donor (other stores exist, none can spare) | single_store (no other store)
            "transfer_status": "options" if opts else ("no_eligible_donor" if _donors(db, snap) else "single_store")})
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
        # Valued only at current quotations; items with no assigned supplier are not valued (no confirmed price).
        "estimated_value": s(value), "unpriced_recommendations": sum(1 for r in all_recs if not _supplier(r)),
        "variants_analysed": len(snap["results"]),
        "no_forecast": sum(1 for r in snap["results"].values() if not r["has_forecast"]),
        "recommendations": items, "query": a.query,
        "low_stock_not_recommended": low_no_order[:10], "low_stock_not_recommended_total": len(low_no_order),
        # Complete sets for checking model text (not shown as tables): what is recommended, and the only order
        # quantities that may be stated.
        "_recommended_skus": sorted(r["sku"] for r in all_recs), "_order_quantities": sorted(quantities),
        # Per SKU: its calculated quantity and, where a supplier minimum applies, the MOQ-adjusted quantity
        # ("SKU=qty"), so a quantity can only be stated for the SKU it was calculated for.
        "_order_quantities_by_sku": sorted(
            {f"{r['sku']}={s(r['figures']['recommended_qty'])}" for r in all_recs}
            | {f"{r['sku']}={s(sup['moq']['adjusted_qty'])}" for r in all_recs
               if (sup := _supplier(r)) and sup.get("moq")}
            # buying the rest after a transfer option ("move 3 from X and buy the remaining 2")
            | {f"{i['sku']}={o['purchase_remaining_qty']}" for i in items for o in i["transfer_options"]
               if o["purchase_remaining_qty"] not in (None, "0")}),
        # Per SKU: the transfer quantities the calculation gives (transferable and suggested), the only ones a
        # transfer may be stated with; and the donor stores per SKU.
        "_transfer_quantities_by_sku": _transfer_evidence(items),
        "_transfer_donors_by_sku": sorted({f"{i['sku']}={o['store']}" for i in items for o in i["transfer_options"]}),
        "_stores": sorted(db.scalars(select(Store.name)).all())}  # to spot a store named as a donor it is not


def _transfer_evidence(items: list[dict]) -> list[str]:
    return sorted({f"{i['sku']}={o[k]}" for i in items for o in i["transfer_options"]
                   for k in ("transferable_qty", "suggested_qty") if o.get(k) is not None})


def _donors(db: Session, snap: dict) -> list:
    run = _run(db)
    with run.lock:
        if "donors" not in snap:
            snap["donors"] = rp.donor_contexts(db, snap["ctx"])
    return snap["donors"]


def _transfer_options(db: Session, snap: dict, r: dict) -> list[dict]:
    """Other stores that could transfer stock for this line (read-only; the purchase quantity is unchanged). Only
    what a manager may see: the transferable quantity and assumed arrival, not the other store's stock figures."""
    donors = _donors(db, snap)
    if not donors:
        return []
    t = rp.transfer_options(db, snap["ctx"], r, donors)
    return [_option(o, t) for o in t["options"][:3]]


def _option(o: dict, t: dict, admin: bool = False) -> dict:
    """One transfer option as the assistant may show it. Managers see what the other store could transfer and the
    assumed arrival, never its stock figures (decision A); administrators also get `details`."""
    out = {"store": o["store_name"], "transferable_qty": s(o["transferable_qty"]),
           "suggested_qty": s(o["suggested_qty"]), "purchase_remaining_qty": s(o["purchase_remaining_qty"]),
           "arrival_date": s(o["arrival_date"]), "required_arrival": s(t["required_arrival"]),
           "can_meet_date": o["can_meet_date"], "arrival_basis": t["arrival_basis"]}
    if admin:
        out["details"] = {k: s(v) if isinstance(v, Decimal) else v for k, v in o["details"].items()
                          if k != "location_balances"}
    return out


# ---------------------------------------------------------------- transfer evaluation (one SKU, one receiving store)


def transfer_evaluation(db: Session, a: TransferCheck) -> dict:
    """Can another store cover a SKU's shortage at a receiving store (the selected store, or another store named
    in the question)? Read-only and calculated by the replenishment engine: the receiving store's shortage from
    `analyse_variant`, each donor's spare from `transfer_options` (approved incoming orders and approved transfers
    already counted). Works whether or not a purchase line exists. Access to the receiving store is checked for
    the signed-in user before anything is calculated."""
    from app.ai.tools import ToolDenied, store_id
    run = _run(db)
    selected = db.get(Store, store_id(db))
    target = selected if a.store is None else db.scalar(
        select(Store).where(func.upper(Store.code) == a.store.strip().upper()))
    if target is None:
        raise ValueError(f"Store '{a.store}' was not found, so it was not evaluated")
    uid = db.info.get("ai_user_id")
    user = db.get(User, uid) if uid is not None else None
    if target.id != selected.id and (user is None or not can_access(db, user, target.id)):
        # an inactive store the user cannot access is named only as asked (its name is not revealed)
        raise ToolDenied(f"You don't have access to {target.name if target.is_active else a.store.strip()}, "
                         "so it was not evaluated")
    if not target.is_active:
        raise ValueError(f"{target.name} is not active, so it was not evaluated")
    admin = user is not None and user.role == "admin"
    if target.id == selected.id:
        snap = snapshot(db)
        ctx = snap["ctx"]
    else:
        snap = None
        ctx = rp.build_context(db, run.as_of, persist=False, store=target)
    out = {"as_of": run.as_of.isoformat(), "as_of_date": s(local_date(run.as_of)),
           "data": ctx.hist.data_label(run.as_of), "source": "deterministic replenishment calculation (not saved)",
           "receiving_store": _store_ref(target) | {"selected": target.id == selected.id},
           "selected_store": _store_ref(selected), "sku": a.sku.strip().upper(), "transfer_days": ctx.cfg.transfer_days,
           "arrival_basis": f"assumed transfer time of {ctx.cfg.transfer_days} day(s) (a configurable assumption)",
           "options": [], "no_option_reason": None,
           "_stores": sorted(db.scalars(select(Store.name)).all())}
    if out["data"] != "actual":
        out["data_note"] = rp.SIMULATED_LABEL
    v = db.scalar(select(ProductVariant).where(func.upper(ProductVariant.sku) == out["sku"]))
    if v is None or not v.is_active or v.id not in ctx.hist.variants:
        return out | {"status": "unknown_sku", "no_option_reason": "unknown_sku"}
    r = snap["results"][v.id] if snap and v.id in snap["results"] else rp.analyse_variant(ctx, v.id)
    f = r["figures"]
    out |= {"sku": r["sku"], "item": r["label"],
            "receiving": {"on_hand": s(f["on_hand"]), "incoming": s(f["incoming"]),
                          "stock_position": s(f["stock_position"]), "units_per_day": s(f["r"]),
                          "recommended_qty": s(f["recommended_qty"]),
                          "stock_out_date": s(r["stock_out"]["stock_out_date"]),
                          "required_arrival": s(r["required_arrival"])}}
    if not r["has_forecast"]:
        return out | {"status": "no_forecast", "no_option_reason": "no_forecast"}
    if f["recommended_qty"] <= 0:
        return out | {"status": "no_shortage", "no_option_reason": "no_purchase_requirement"}
    donors = _donors(db, snap) if snap else rp.donor_contexts(db, ctx)
    if not donors:
        return out | {"status": "shortage", "no_option_reason": "single_store"}
    t = rp.transfer_options(db, ctx, r, donors)
    opts = [_option(o, t, admin) for o in t["options"]]
    item = {"sku": r["sku"], "transfer_options": opts}
    return out | {"status": "shortage", "options": opts, "no_option_reason": None if opts else "no_eligible_donor",
                  "_transfer_quantities_by_sku": _transfer_evidence([item]),
                  "_transfer_donors_by_sku": sorted(f"{r['sku']}={o['store']}" for o in opts),
                  "_order_quantities_by_sku": sorted({f"{r['sku']}={s(f['recommended_qty'])}"}
                                                     | {f"{r['sku']}={o['purchase_remaining_qty']}" for o in opts
                                                        if o["purchase_remaining_qty"] not in (None, "0")})}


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
                    # Only a price list records a minimum order; purchase history has none. A price-list minimum
                    # of 1 is also the stored default, so it is reported as "no minimum", not a recorded minimum.
                    "min_order_qty": s(used["min_order_qty"]) if listed else None,
                    "moq_source": ("none recorded (purchase history)" if not listed
                                   else "no minimum (price list minimum 1)" if used["min_order_qty"] <= 1
                                   else "price list"),
                    "order_charge": s(x["order_charge"]), "goods_cost": s(x["goods_cost"]),
                    "total_cost": s(x["total_cost"]),
                    "moq": None if not x["moq"] else {k: s(v) for k, v in x["moq"].items()},
                    "on_time": x["on_time"]["note"]
                    or f"{x['on_time']['on_time']} of {x['on_time']['completed_orders']}"}
        rows.append(row)
    names = {x["supplier_id"]: x["supplier_name"] for x in cmp["suppliers"]}
    so_date = r["stock_out"]["stock_out_date"]
    return _header(snap) | {"sku": r["sku"], "required_date": s(cmp["required_date"]),
                            "stock_out_date": s(so_date) if so_date else None,
                            "recommended_qty": s(r["figures"]["recommended_qty"]),
                            "order_needed": r["figures"]["recommended_qty"] > 0, "suppliers": rows,
                            # Only a current quotation backs "recommended" (the engine's rule, same as plans).
                            "recommended": names.get(cmp["recommended"]),
                            "recommendation_basis": cmp["recommendation_basis"],
                            "price_confirmation_required": cmp["price_confirmation_required"],
                            "lowest_price": names.get(cmp["lowest_price"]),
                            "lowest_current_quotation": names.get(cmp["lowest_current_quotation"]),
                            "lowest_feasible": names.get(cmp["lowest_feasible"]),
                            "lowest_feasible_quotation": names.get(cmp["lowest_feasible_quotation"]),
                            "arrives_late": cmp["arrives_late"],
                            "tie_notes": cmp["tie_notes"], "total_cost_note": cmp["total_cost_note"],
                            "no_supplier_reason": cmp["no_supplier_reason"]}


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
    from app.ai.tools import store_id
    plan = db.scalars(select(ReplenishmentPlan).where(ReplenishmentPlan.store_id == store_id(db))
                      .order_by(ReplenishmentPlan.id.desc()).limit(1)).first()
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
    from app.ai.tools import store_id
    run = _run(db)
    # The selected store of this run (set by /ai/ask from the signed-in user's checked store; never a tool argument),
    # as the Replenishment page's forecast check does with its active store.
    store = db.get(Store, store_id(db))
    res = rp.backtest(db, now=run.as_of, max_origins=4, persist=False, store=store)
    out = {"store": _store_ref(store), "status": res["status"], "data": res["data"], "data_note": res["data_note"],
           "horizon_days": res["horizon_days"], "origins": res["origins"]}
    if res.get("point_in_time"):
        groups = res["point_in_time"]["groups"]
        out["groups"] = {g: {k: {m: s(v) for m, v in vals.items()}
                             for k, vals in body.items() if isinstance(vals, dict)} for g, body in groups.items()}
    return out
