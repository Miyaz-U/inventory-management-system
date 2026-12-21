"""R2: plans, recommendation actions, draft orders, frozen spike rows and read-only analysis over the real database."""

from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func, select

from app.models import (
    AuditLog,
    PurchaseOrder,
    PurchaseOrderItem,
    ReplenishmentPlan,
    ReplenishmentRecommendation,
    SpikeDayClassification,
    utcnow,
)
from app.schemas.replenishment import ReplenishmentConfig
from app.seed import seed_demo
from app.services.point_in_time import load_history
from app.services.queries import today_local
from app.services.spike_detection import compute_all, ensure_rows, load_rows
from tests.test_purchase_orders import _approved, _receive

API = "/api/v1"
D = Decimal


def _count(db, model):
    db.expire_all()
    return db.scalar(select(func.count()).select_from(model))


def _plan(client, h, status=201):
    r = client.post(f"{API}/replenishment/plans", headers=h)
    assert r.status_code == status, r.text
    return r.json()


def test_plan_on_demand_is_idempotent_and_manager_only(client, db, manager_h, cashier_h):
    seed_demo(db)
    assert client.post(f"{API}/replenishment/plans", headers=cashier_h).status_code == 403
    for path in ("/plans", "/backtest", "/variants/1/analysis", "/variants/1/suppliers"):
        assert client.get(f"{API}/replenishment{path}", headers=cashier_h).status_code == 403
    first = _plan(client, manager_h)
    assert first["created"] is True
    plan = first["plan"]
    assert plan["recommendation_count"] == len(plan["recommendations"]) > 0
    assert plan["summary"]["variants_analysed"] > 0 and plan["config"]["review_days"] == 14
    rec = plan["recommendations"][0]
    assert rec["status"] == "open" and D(rec["recommended_qty"]) > 0 and rec["data"]["figures"]["r"] is not None
    again = _plan(client, manager_h, 200)  # same inputs, same day → the same plan
    assert again["created"] is False and again["plan"]["id"] == plan["id"]
    assert _count(db, ReplenishmentPlan) == 1
    assert client.get(f"{API}/replenishment/plans", headers=manager_h).json()["total"] == 1
    assert client.get(f"{API}/replenishment/plans/{plan['id']}", headers=manager_h).json()["id"] == plan["id"]
    assert client.get(f"{API}/replenishment/plans/999", headers=manager_h).status_code == 404
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.entity == "replenishment_plan",
                                                                   AuditLog.action == "generate")) == 1


def test_spike_rows_are_frozen_and_match_a_full_rebuild(client, db, manager_h):
    seed_demo(db)
    _plan(client, manager_h)
    hist = load_history(db)
    stored = load_rows(db, hist.store_id)  # spike rows are per store
    yesterday = today_local() - timedelta(days=1)
    rebuilt = compute_all(hist, ReplenishmentConfig(), yesterday)
    assert stored and {c: {d: r.key() for d, r in rows.items()} for c, rows in stored.items()} == {
        c: {d: r.key() for d, r in rows.items()} for c, rows in rebuilt.items()}
    # Stored rows are never recomputed: an altered row stays as stored.
    row = db.scalars(select(SpikeDayClassification).order_by(SpikeDayClassification.id)).first()
    row.adjusted_units = D("999")
    db.commit()
    n = _count(db, SpikeDayClassification)
    ensure_rows(db, load_history(db), ReplenishmentConfig())
    db.expire_all()
    assert _count(db, SpikeDayClassification) == n and db.get(SpikeDayClassification, row.id).adjusted_units == 999


def test_approve_dismiss_and_draft_orders_once(client, db, manager_h):
    seed_demo(db)
    recs = _plan(client, manager_h)["plan"]["recommendations"]
    a, b = recs[0], recs[1]
    # Demo data has purchase history only (no current quotation): no supplier is assigned.
    assert a["supplier_id"] is None and a["data"]["suppliers"]["price_confirmation_required"] is True
    sid = next(s["supplier_id"] for s in a["data"]["suppliers"]["suppliers"] if s["eligible"])
    url = f"{API}/replenishment/recommendations/{a['id']}/approve"
    assert client.post(url, headers=manager_h, json={"reason": "ok"}).json()["detail"]["code"] == "supplier_required"
    assert client.post(url, headers=manager_h, json={"supplier_id": sid}).json()["detail"]["code"] == \
        "price_confirmation_required"
    r = client.post(url, headers=manager_h, json={"supplier_id": sid, "unit_price": "275.5", "reason": "ok"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved" and r.json()["supplier_id"] == sid
    assert client.post(f"{API}/replenishment/recommendations/{a['id']}/approve", headers=manager_h,
                       json={}).json()["detail"]["code"] == "invalid_status"
    assert client.post(f"{API}/replenishment/recommendations/{b['id']}/dismiss", headers=manager_h,
                       json={"reason": ""}).status_code == 422  # reason required
    r = client.post(f"{API}/replenishment/recommendations/{b['id']}/dismiss", headers=manager_h,
                    json={"reason": "Enough stock in the back room"})
    assert r.json()["status"] == "dismissed"
    assert client.post(f"{API}/replenishment/recommendations/{recs[2]['id']}/approve", headers=manager_h,
                       json={"supplier_id": 9999}).json()["detail"]["code"] == "supplier_not_eligible"
    pos_before = _count(db, PurchaseOrder)
    r = client.post(f"{API}/replenishment/plans/{a['plan_id']}/draft-orders", headers=manager_h)
    assert r.status_code == 201 and len(r.json()["purchase_order_ids"]) == 1
    po = db.get(PurchaseOrder, r.json()["purchase_order_ids"][0])
    assert po.status == "draft" and po.supplier_id == sid
    item = db.scalars(select(PurchaseOrderItem).where(PurchaseOrderItem.recommendation_id == a["id"])).one()
    assert item.variant_id == a["variant_id"] and item.quantity == D(a["recommended_qty"])
    assert item.unit_cost == D("275.5")  # the confirmed price, never the historical reference price
    assert db.get(ReplenishmentRecommendation, a["id"]).status == "ordered"
    # Repeating creates nothing; the stock-on-order only counts once the draft is approved (R1 rules).
    assert client.post(f"{API}/replenishment/plans/{a['plan_id']}/draft-orders",
                       headers=manager_h).json()["purchase_order_ids"] == []
    assert _count(db, PurchaseOrder) == pos_before + 1
    assert load_history(db).incoming(utcnow()).get(a["variant_id"], []) == []
    actions = set(db.scalars(select(AuditLog.action).where(AuditLog.entity == "replenishment_recommendation")))
    assert {"approve", "dismiss"} <= actions


def test_moq_decision_required_and_declining_leaves_it_open(client, db, manager_h):
    seed_demo(db)
    rec = _plan(client, manager_h)["plan"]["recommendations"][0]
    sup = client.post(f"{API}/suppliers", headers=manager_h, json={"name": "Bulk Mills", "lead_time_days": 1}).json()
    client.post(f"{API}/suppliers/{sup['id']}/prices", headers=manager_h, json={
        "variant_id": rec["variant_id"], "unit_price": "1", "min_order_qty": "5000",
        "valid_from": str(today_local() - timedelta(days=1))}).raise_for_status()
    rec = _plan(client, manager_h)["plan"]  # the new price changes the inputs → a new plan
    rec = next(r for r in rec["recommendations"] if r["supplier_id"] == sup["id"])
    moq = next(s for s in rec["data"]["suppliers"]["suppliers"] if s["supplier_id"] == sup["id"])["moq"]
    assert D(moq["adjusted_qty"]) == 5000 and D(moq["extra_units"]) == 5000 - D(rec["recommended_qty"])
    url = f"{API}/replenishment/recommendations/{rec['id']}/approve"
    assert client.post(url, headers=manager_h, json={}).json()["detail"]["code"] == "price_confirmation_required"
    price = {"unit_price": "1"}
    assert client.post(url, headers=manager_h, json=price).json()["detail"]["code"] == "moq_decision_required"
    r = client.post(url, headers=manager_h, json={**price, "accept_moq": False}).json()
    assert (r["status"], r["moq_decision"]) == ("open", "declined")
    r = client.post(url, headers=manager_h, json={**price, "accept_moq": True}).json()
    assert (r["status"], r["moq_decision"], D(r["recommended_qty"])) == ("approved", "accepted", D(5000))


def test_actions_on_a_superseded_plan_are_refused(client, db, manager_h):
    seed_demo(db)
    old = _plan(client, manager_h)["plan"]
    vid = old["recommendations"][0]["variant_id"]
    client.post(f"{API}/inventory/stock-in", headers=manager_h,
                json={"variant_id": vid, "quantity": "3", "unit_cost": "100", "reason": "found"}).raise_for_status()
    new = _plan(client, manager_h)
    assert new["created"] is True and new["plan"]["id"] != old["id"]
    r = client.post(f"{API}/replenishment/recommendations/{old['recommendations'][0]['id']}/approve",
                    headers=manager_h, json={})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "superseded_plan"
    assert client.post(f"{API}/replenishment/plans/{old['id']}/draft-orders",
                       headers=manager_h).json()["detail"]["code"] == "superseded_plan"


def test_analysis_endpoints_are_read_only(client, db, manager_h):
    seed_demo(db)
    vid = 1
    before = (_count(db, ReplenishmentPlan), _count(db, ReplenishmentRecommendation), _count(db, PurchaseOrder),
              _count(db, AuditLog))
    a = client.get(f"{API}/replenishment/variants/{vid}/analysis", headers=manager_h)
    assert a.status_code == 200 and a.json()["variant_id"] == vid and "figures" in a.json()
    s = client.get(f"{API}/replenishment/variants/{vid}/suppliers", headers=manager_h).json()
    assert {"suppliers", "recommended", "lowest_price", "tie_notes"} <= set(s)
    bt = client.get(f"{API}/replenishment/backtest", headers=manager_h).json()
    assert {"status", "point_in_time", "retrospective"} <= set(bt)
    assert client.get(f"{API}/replenishment/variants/99999/analysis", headers=manager_h).status_code == 404
    assert before == (_count(db, ReplenishmentPlan), _count(db, ReplenishmentRecommendation),
                      _count(db, PurchaseOrder), _count(db, AuditLog))


def test_load_history_maps_orders_receipts_and_close_short(client, db, manager_h, retail):
    v = retail["variants"][0]["id"]
    sid = retail["suppliers"][0]["id"]
    po = _approved(client, manager_h, sid, [(v, 10, 100)])
    assert _receive(client, manager_h, po["id"], "DEL-1", [(v, 4)]).status_code == 201
    inc = load_history(db).incoming(utcnow())
    assert [(q, oid) for _, q, oid in inc[v]] == [(D(6), po["id"])]  # 10 ordered − 4 received
    hist = load_history(db)
    assert hist.on_hand(utcnow())[v] == D(4)
    r = client.post(f"{API}/purchase-orders/{po['id']}/close-short", headers=manager_h, json={"reason": "Mill shut"})
    assert r.status_code == 200, r.text
    assert load_history(db).incoming(utcnow()).get(v, []) == []  # 10 − 4 − 6 written off = 0
