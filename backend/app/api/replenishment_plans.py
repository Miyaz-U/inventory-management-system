"""Replenishment plans, recommendations, supplier comparison and backtests (R2). Managers and administrators only.
Plans are generated on demand only (no scheduled jobs). All figures come from deterministic services."""

from fastapi import APIRouter, Depends, Response
from sqlalchemy import select

from app.api.pagination import PageParams, paginate
from app.core.deps import DB, ActiveStore, ManagerUser
from app.core.errors import NotFound
from app.models import ProductVariant, ReplenishmentPlan, ReplenishmentRecommendation
from app.schemas.replenishment import (
    RecommendationApproveIn,
    RecommendationDismissIn,
    RecommendationTransferIn,
)
from app.services import replenishment as svc

router = APIRouter(prefix="/replenishment", tags=["replenishment"])


def visible_data(data: dict | None, admin: bool) -> dict | None:
    """Decision A (multi-store Phase 3): managers see what another store could transfer, the arrival and the
    locations to send from, but not that store's full stock figures; administrators see everything."""
    if admin or not data or not (data.get("transfers") or {}).get("options"):
        return data
    tr = data["transfers"]
    return {**data, "transfers": {**tr, "options": [{k: v for k, v in o.items() if k != "details"}
                                                    for o in tr["options"]]}}


def _rec_out(r: ReplenishmentRecommendation, user=None, transfer=None) -> dict:
    return {"id": r.id, "plan_id": r.plan_id, "variant_id": r.variant_id, "status": r.status, "priority": r.priority,
            "recommended_qty": str(r.recommended_qty), "supplier_id": r.supplier_id,
            "lead_time_days": r.lead_time_days, "lead_time_source": r.lead_time_source,
            "order_charge": None if r.order_charge is None else str(r.order_charge), "moq_decision": r.moq_decision,
            "decided_by": r.decided_by, "decided_at": r.decided_at, "reason": r.reason,
            "data": visible_data(r.data, user is not None and user.role == "admin"),
            "transfer": None if transfer is None else {"id": transfer.id, "number": transfer.number,
                                                       "status": transfer.status}}


def _plan(db, plan_id: int, store) -> ReplenishmentPlan:
    """A plan of the active store; another store's plan reads as not found."""
    plan = db.get(ReplenishmentPlan, plan_id)
    if plan is None or plan.store_id != store.id:
        raise NotFound("Plan not found")
    return plan


def _rec(db, rec_id: int, store) -> None:
    rec = db.get(ReplenishmentRecommendation, rec_id)
    if rec is None or rec.plan.store_id != store.id:
        raise NotFound("Recommendation not found")


def _plan_out(p: ReplenishmentPlan, detail: bool = True, db=None, current: bool = False, user=None) -> dict:
    out = {"id": p.id, "store_id": p.store_id,
           "as_of": p.as_of, "as_of_date": p.as_of_date, "input_fingerprint": p.input_fingerprint,
           "created_by": p.created_by, "created_at": p.created_at, "summary": p.summary, "config": p.config,
           "recommendation_count": len(p.recommendations)}
    if detail:
        made = svc.transfer_for(db, [r.id for r in p.recommendations]) if db is not None else {}
        out["recommendations"] = [_rec_out(r, user, made.get(r.id)) for r in p.recommendations]
    if current:  # just generated or just matched by the current inputs
        out |= {"out_of_date": False, "changes_since": []}
    elif db is not None:  # a saved plan is a snapshot: report whether the current data would change it
        out |= svc.plan_status(db, p)
    return out


@router.post("/plans", status_code=201)
def generate_plan(user: ManagerUser, store: ActiveStore, db: DB, response: Response):
    """Generate a plan now for the active store. The same inputs on the same day return the existing plan (200)."""
    plan, created = svc.generate_plan(db, user, store=store)
    db.commit()
    if not created:
        response.status_code = 200
    return {"created": created, "plan": _plan_out(db.get(ReplenishmentPlan, plan.id), db=db, current=True, user=user)}


@router.get("/plans")
def list_plans(_: ManagerUser, store: ActiveStore, db: DB, p: PageParams = Depends()):
    out = paginate(db, select(ReplenishmentPlan).where(ReplenishmentPlan.store_id == store.id)
                   .order_by(ReplenishmentPlan.id.desc()), p)
    return out | {"items": [_plan_out(r, detail=False) for r in out["items"]]}


@router.get("/plans/{plan_id}")
def get_plan(plan_id: int, user: ManagerUser, store: ActiveStore, db: DB):
    return _plan_out(_plan(db, plan_id, store), db=db, user=user)


@router.post("/recommendations/{rec_id}/approve")
def approve_recommendation(rec_id: int, body: RecommendationApproveIn, user: ManagerUser, store: ActiveStore, db: DB):
    _rec(db, rec_id, store)
    rec = svc.approve(db, rec_id, user, body.supplier_id, body.accept_moq, body.reason, body.unit_price)
    db.commit()
    return _rec_out(db.get(ReplenishmentRecommendation, rec.id), user, svc.transfer_for(db, [rec.id]).get(rec.id))


@router.post("/recommendations/{rec_id}/dismiss")
def dismiss_recommendation(rec_id: int, body: RecommendationDismissIn, user: ManagerUser, store: ActiveStore, db: DB):
    _rec(db, rec_id, store)
    rec = svc.dismiss(db, rec_id, user, body.reason)
    db.commit()
    return _rec_out(db.get(ReplenishmentRecommendation, rec.id), user, svc.transfer_for(db, [rec.id]).get(rec.id))


@router.post("/recommendations/{rec_id}/transfer", status_code=201)
def create_transfer(rec_id: int, body: RecommendationTransferIn, user: ManagerUser, store: ActiveStore, db: DB):
    """Create a draft transfer from another store for this purchase line (the purchase quantity is unchanged)."""
    _rec(db, rec_id, store)
    t = svc.create_transfer(db, rec_id, user, body.from_location_id, body.quantity, body.notes)
    db.commit()
    rec = db.get(ReplenishmentRecommendation, rec_id)
    return {"transfer": {"id": t.id, "number": t.number, "status": t.status},
            "recommendation": _rec_out(rec, user, t)}


@router.post("/plans/{plan_id}/draft-orders", status_code=201)
def create_draft_orders(plan_id: int, user: ManagerUser, store: ActiveStore, db: DB):
    """Create draft purchase orders (one per supplier) from approved recommendations, received into the store's
    receiving location. Repeating it creates nothing new."""
    _plan(db, plan_id, store)
    ids = svc.create_draft_orders(db, plan_id, user)
    db.commit()
    return {"purchase_order_ids": ids}


@router.get("/variants/{variant_id}/analysis")
def variant_analysis(variant_id: int, _: ManagerUser, store: ActiveStore, db: DB):
    """Live calculation for one variant (forecast, quantity, supplier comparison, evidence). Saves nothing."""
    if db.get(ProductVariant, variant_id) is None:
        raise NotFound("Variant not found")
    ctx = svc.build_context(db, svc.utcnow(), store=store)
    return svc.jsonable(svc.analyse_variant(ctx, variant_id))


@router.get("/variants/{variant_id}/suppliers")
def supplier_comparison(variant_id: int, _: ManagerUser, store: ActiveStore, db: DB):
    """Supplier price comparison for one variant, with per-supplier quantities and feasibility."""
    if db.get(ProductVariant, variant_id) is None:
        raise NotFound("Variant not found")
    ctx = svc.build_context(db, svc.utcnow(), store=store)
    return svc.jsonable(svc.analyse_variant(ctx, variant_id)["suppliers"])


@router.get("/backtest")
def run_backtest(_: ManagerUser, store: ActiveStore, db: DB):
    """Point-in-time forecast check (the only accuracy measure) and, separately, the labelled retrospective report."""
    return svc.jsonable(svc.backtest(db, store=store))

