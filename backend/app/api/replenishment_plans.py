"""Replenishment plans, recommendations, supplier comparison and backtests (R2). Managers and administrators only.
Plans are generated on demand only (no scheduled jobs). All figures come from deterministic services."""

from fastapi import APIRouter, Depends, Response
from sqlalchemy import select

from app.api.pagination import PageParams, paginate
from app.core.deps import DB, ManagerUser
from app.core.errors import NotFound
from app.models import ProductVariant, ReplenishmentPlan, ReplenishmentRecommendation
from app.schemas.replenishment import RecommendationApproveIn, RecommendationDismissIn
from app.services import replenishment as svc

router = APIRouter(prefix="/replenishment", tags=["replenishment"])


def _rec_out(r: ReplenishmentRecommendation) -> dict:
    return {"id": r.id, "plan_id": r.plan_id, "variant_id": r.variant_id, "status": r.status, "priority": r.priority,
            "recommended_qty": str(r.recommended_qty), "supplier_id": r.supplier_id,
            "lead_time_days": r.lead_time_days, "lead_time_source": r.lead_time_source,
            "order_charge": None if r.order_charge is None else str(r.order_charge), "moq_decision": r.moq_decision,
            "decided_by": r.decided_by, "decided_at": r.decided_at, "reason": r.reason, "data": r.data}


def _plan_out(p: ReplenishmentPlan, detail: bool = True) -> dict:
    out = {"id": p.id, "as_of": p.as_of, "as_of_date": p.as_of_date, "input_fingerprint": p.input_fingerprint,
           "created_by": p.created_by, "created_at": p.created_at, "summary": p.summary, "config": p.config,
           "recommendation_count": len(p.recommendations)}
    if detail:
        out["recommendations"] = [_rec_out(r) for r in p.recommendations]
    return out


@router.post("/plans", status_code=201)
def generate_plan(user: ManagerUser, db: DB, response: Response):
    """Generate a plan now. The same inputs on the same day return the existing plan (200)."""
    plan, created = svc.generate_plan(db, user)
    db.commit()
    if not created:
        response.status_code = 200
    return {"created": created, "plan": _plan_out(db.get(ReplenishmentPlan, plan.id))}


@router.get("/plans")
def list_plans(_: ManagerUser, db: DB, p: PageParams = Depends()):
    out = paginate(db, select(ReplenishmentPlan).order_by(ReplenishmentPlan.id.desc()), p)
    return out | {"items": [_plan_out(r, detail=False) for r in out["items"]]}


@router.get("/plans/{plan_id}")
def get_plan(plan_id: int, _: ManagerUser, db: DB):
    plan = db.get(ReplenishmentPlan, plan_id)
    if plan is None:
        raise NotFound("Plan not found")
    return _plan_out(plan)


@router.post("/recommendations/{rec_id}/approve")
def approve_recommendation(rec_id: int, body: RecommendationApproveIn, user: ManagerUser, db: DB):
    rec = svc.approve(db, rec_id, user, body.supplier_id, body.accept_moq, body.reason, body.unit_price)
    db.commit()
    return _rec_out(db.get(ReplenishmentRecommendation, rec.id))


@router.post("/recommendations/{rec_id}/dismiss")
def dismiss_recommendation(rec_id: int, body: RecommendationDismissIn, user: ManagerUser, db: DB):
    rec = svc.dismiss(db, rec_id, user, body.reason)
    db.commit()
    return _rec_out(db.get(ReplenishmentRecommendation, rec.id))


@router.post("/plans/{plan_id}/draft-orders", status_code=201)
def create_draft_orders(plan_id: int, user: ManagerUser, db: DB):
    """Create draft purchase orders (one per supplier) from approved recommendations.
    Repeating it creates nothing new."""
    if db.get(ReplenishmentPlan, plan_id) is None:
        raise NotFound("Plan not found")
    ids = svc.create_draft_orders(db, plan_id, user)
    db.commit()
    return {"purchase_order_ids": ids}


@router.get("/variants/{variant_id}/analysis")
def variant_analysis(variant_id: int, _: ManagerUser, db: DB):
    """Live calculation for one variant (forecast, quantity, supplier comparison, evidence). Saves nothing."""
    if db.get(ProductVariant, variant_id) is None:
        raise NotFound("Variant not found")
    ctx = svc.build_context(db, svc.utcnow())
    return svc.jsonable(svc.analyse_variant(ctx, variant_id))


@router.get("/variants/{variant_id}/suppliers")
def supplier_comparison(variant_id: int, _: ManagerUser, db: DB):
    """Supplier price comparison for one variant, with per-supplier quantities and feasibility."""
    if db.get(ProductVariant, variant_id) is None:
        raise NotFound("Variant not found")
    ctx = svc.build_context(db, svc.utcnow())
    return svc.jsonable(svc.analyse_variant(ctx, variant_id)["suppliers"])


@router.get("/backtest")
def run_backtest(_: ManagerUser, db: DB):
    """Point-in-time forecast check (the only accuracy measure) and, separately, the labelled retrospective report."""
    return svc.jsonable(svc.backtest(db))

