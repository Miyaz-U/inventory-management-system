"""Option A: a plan line names a supplier only when a current quotation (valid price list) backs it. With historical
purchase prices only, the supplier stays unassigned ("price confirmation required"); a manager chooses a supplier and
confirms the unit price (validated by the backend) before a draft purchase order is created, and the draft order uses
the confirmed price, never the historical reference. Saved plans approved before this rule are not overwritten: their
lines must be confirmed again before ordering. Receiving and stock valuation use the confirmed price."""
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func, select

from app.models import (
    AuditLog,
    ProductVariant,
    PurchaseOrder,
    PurchaseOrderItem,
    ReplenishmentRecommendation,
    StockMovement,
)
from app.seed import seed_demo
from app.services.queries import today_local
from tests.test_purchase_orders import _receive

API = "/api/v1"
D = Decimal


def _plan(client, h):
    r = client.post(f"{API}/replenishment/plans", headers=h)
    assert r.status_code in (200, 201), r.text
    return r.json()["plan"]


def _price(client, h, sid, vid, price, moq=None, days_ago=1):
    body = {"variant_id": vid, "unit_price": str(price), "valid_from": str(today_local() - timedelta(days=days_ago))}
    if moq is not None:
        body["min_order_qty"] = str(moq)
    r = client.post(f"{API}/suppliers/{sid}/prices", headers=h, json=body)
    assert r.status_code == 201, r.text


def _supplier(client, h, name, **kw):
    r = client.post(f"{API}/suppliers", headers=h, json={"name": name, **kw})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _eligible(rec):
    return [s for s in rec["data"]["suppliers"]["suppliers"] if s["eligible"]]


def _count(db, model):
    db.expire_all()
    return db.scalar(select(func.count()).select_from(model))


# ---------- plan creation ----------
def test_plan_with_historical_prices_only_leaves_the_supplier_unassigned(client, db, manager_h):
    seed_demo(db)
    recs = _plan(client, manager_h)["recommendations"]
    assert recs and all(r["supplier_id"] is None for r in recs)
    for r in recs:
        s = r["data"]["suppliers"]
        assert s["recommended"] is None and s["price_confirmation_required"] is True
        assert s["no_supplier_reason"].startswith("No supplier can be recommended based on current pricing")
        assert all(x["used"]["source"] == "purchase_history" for x in _eligible(r))   # reference evidence kept
        assert D(r["recommended_qty"]) > 0                                               # quantity still calculated
        assert r["data"]["lead_time_source"] == "default"                                # configured default lead


def test_plan_assigns_the_lowest_current_quotation(client, db, manager_h):
    seed_demo(db)
    rec = _plan(client, manager_h)["recommendations"][0]
    vid = rec["variant_id"]
    hi, lo = _supplier(client, manager_h, "Quote High"), _supplier(client, manager_h, "Quote Low", lead_time_days=3)
    _price(client, manager_h, hi, vid, 260)
    _price(client, manager_h, lo, vid, 240)
    rec = next(r for r in _plan(client, manager_h)["recommendations"] if r["variant_id"] == vid)
    s = rec["data"]["suppliers"]
    assert rec["supplier_id"] == lo == s["recommended"] == s["lowest_current_quotation"]
    assert s["price_confirmation_required"] is False
    assert rec["lead_time_days"] == 3 and rec["data"]["lead_time_source"] == "supplier"


# ---------- manager confirmation (backend validated) ----------
def test_confirmation_is_validated_by_the_backend(client, db, manager_h, cashier_h):
    seed_demo(db)
    rec = _plan(client, manager_h)["recommendations"][0]
    sid = _eligible(rec)[0]["supplier_id"]
    url = f"{API}/replenishment/recommendations/{rec['id']}/approve"
    assert client.post(url, headers=cashier_h, json={"supplier_id": sid, "unit_price": "250"}).status_code == 403
    assert client.post(url, headers=manager_h, json={}).json()["detail"]["code"] == "supplier_required"
    assert client.post(url, headers=manager_h, json={"supplier_id": sid}).json()["detail"]["code"] == \
        "price_confirmation_required"
    for bad in ("0", "-5", "abc"):
        assert client.post(url, headers=manager_h, json={"supplier_id": sid, "unit_price": bad}).status_code == 422
    assert client.post(url, headers=manager_h, json={"supplier_id": 9999, "unit_price": "250"}).json()[
        "detail"]["code"] == "supplier_not_eligible"
    db.expire_all()
    assert db.get(ReplenishmentRecommendation, rec["id"]).status == "open"   # nothing changed by the refusals


def test_confirmed_price_is_audited_and_used_for_the_draft_order(client, db, manager_h):
    seed_demo(db)
    rec = _plan(client, manager_h)["recommendations"][0]
    row = _eligible(rec)[0]
    url = f"{API}/replenishment/recommendations/{rec['id']}/approve"
    r = client.post(url, headers=manager_h, json={"supplier_id": row["supplier_id"], "unit_price": "312.75"})
    assert r.status_code == 200, r.text
    approved = r.json()["data"]["approved"]
    assert approved["price_confirmed"] is True and approved["unit_price"] == "312.75"
    assert (approved["reference_price"], approved["reference_source"]) == (row["used"]["unit_price"],
                                                                           "purchase_history")
    log = db.scalar(select(AuditLog).where(AuditLog.entity == "replenishment_recommendation",
                                           AuditLog.action == "approve"))
    assert log.details["price_confirmed"] is True and D(log.details["unit_price"]) == D("312.75")
    assert log.details["planned_supplier_id"] is None and log.details["supplier_id"] == row["supplier_id"]
    assert log.details["reference_source"] == "purchase_history"
    r = client.post(f"{API}/replenishment/plans/{rec['plan_id']}/draft-orders", headers=manager_h)
    assert r.status_code == 201, r.text
    item = db.scalars(select(PurchaseOrderItem).where(PurchaseOrderItem.recommendation_id == rec["id"])).one()
    assert item.unit_cost == D("312.75") and item.unit_cost != D(row["used"]["unit_price"])
    po_log = db.scalar(select(AuditLog).where(AuditLog.entity == "purchase_order", AuditLog.action == "create"))
    assert po_log is not None


def test_quoted_supplier_still_needs_price_confirmation(client, db, manager_h):
    seed_demo(db)
    vid = _plan(client, manager_h)["recommendations"][0]["variant_id"]
    q = _supplier(client, manager_h, "Quote Co", lead_time_days=2)
    _price(client, manager_h, q, vid, 255)
    rec = next(r for r in _plan(client, manager_h)["recommendations"] if r["variant_id"] == vid)
    assert rec["supplier_id"] == q
    url = f"{API}/replenishment/recommendations/{rec['id']}/approve"
    assert client.post(url, headers=manager_h, json={}).json()["detail"]["code"] == "price_confirmation_required"
    r = client.post(url, headers=manager_h, json={"unit_price": "255"}).json()
    assert r["status"] == "approved" and r["supplier_id"] == q
    assert r["data"]["approved"]["reference_source"] == "price_list_variant"


# ---------- saved plans approved before price confirmation ----------
def _legacy_approved(client, db, manager_h):
    """A line approved under the previous rule: historical supplier and price stored, no price confirmation."""
    seed_demo(db)
    rec = _plan(client, manager_h)["recommendations"][0]
    row = _eligible(rec)[0]
    obj = db.get(ReplenishmentRecommendation, rec["id"])
    obj.status, obj.supplier_id = "approved", row["supplier_id"]
    obj.data = {**obj.data, "approved": {"supplier_id": row["supplier_id"], "unit_price": row["used"]["unit_price"],
                                         "quantity": rec["recommended_qty"], "moq_decision": None}}
    db.commit()
    return rec, row


def test_draft_orders_are_refused_for_unconfirmed_saved_lines(client, db, manager_h):
    rec, row = _legacy_approved(client, db, manager_h)
    before = _count(db, PurchaseOrder)
    r = client.post(f"{API}/replenishment/plans/{rec['plan_id']}/draft-orders", headers=manager_h)
    assert r.status_code == 400 and r.json()["detail"]["code"] == "price_confirmation_required"
    assert rec["data"]["sku"] in r.json()["detail"]["message"]
    assert _count(db, PurchaseOrder) == before
    db.expire_all()
    obj = db.get(ReplenishmentRecommendation, rec["id"])
    # The saved supplier and price are kept as they were (not silently overwritten).
    assert (obj.status, obj.supplier_id, obj.data["approved"]["unit_price"]) == (
        "approved", row["supplier_id"], row["used"]["unit_price"])


def test_saved_line_can_be_confirmed_then_ordered_once(client, db, manager_h):
    rec, row = _legacy_approved(client, db, manager_h)
    url = f"{API}/replenishment/recommendations/{rec['id']}/approve"
    r = client.post(url, headers=manager_h, json={"unit_price": "299"})
    assert r.status_code == 200 and r.json()["data"]["approved"]["price_confirmed"] is True
    assert client.post(url, headers=manager_h, json={"unit_price": "299"}).json()["detail"]["code"] == \
        "invalid_status"                                                     # confirmed lines are not re-approved
    log = db.scalars(select(AuditLog).where(AuditLog.entity == "replenishment_recommendation",
                                            AuditLog.action == "approve")).one()
    assert log.details["reconfirmed"] is True and log.details["planned_supplier_id"] == row["supplier_id"]
    ids = client.post(f"{API}/replenishment/plans/{rec['plan_id']}/draft-orders", headers=manager_h).json()[
        "purchase_order_ids"]
    assert len(ids) == 1
    assert client.post(f"{API}/replenishment/plans/{rec['plan_id']}/draft-orders", headers=manager_h).json()[
        "purchase_order_ids"] == []


# ---------- receiving uses the confirmed price ----------
def test_receiving_a_confirmed_order_updates_stock_and_valuation(client, db, manager_h):
    seed_demo(db)
    rec = _plan(client, manager_h)["recommendations"][0]
    row = _eligible(rec)[0]
    vid = rec["variant_id"]
    client.post(f"{API}/replenishment/recommendations/{rec['id']}/approve", headers=manager_h,
                json={"supplier_id": row["supplier_id"], "unit_price": "320"}).raise_for_status()
    po_id = client.post(f"{API}/replenishment/plans/{rec['plan_id']}/draft-orders",
                        headers=manager_h).json()["purchase_order_ids"][0]
    item = db.scalars(select(PurchaseOrderItem).where(PurchaseOrderItem.purchase_order_id == po_id)).one()
    client.put(f"{API}/purchase-orders/{po_id}", headers=manager_h, json={
        "supplier_id": row["supplier_id"],
        "items": [{"variant_id": vid, "quantity": "4", "unit_cost": str(item.unit_cost)}]}).raise_for_status()
    assert client.post(f"{API}/purchase-orders/{po_id}/submit", headers=manager_h).status_code == 200
    assert client.post(f"{API}/purchase-orders/{po_id}/approve", headers=manager_h).status_code == 200
    db.expire_all()
    v = db.get(ProductVariant, vid)
    stock0, cost0, moves0 = v.stock_qty, v.avg_cost, _count(db, StockMovement)
    assert _receive(client, manager_h, po_id, "DLV-1", [(vid, 1)]).status_code == 201          # partial
    db.expire_all()
    assert db.get(PurchaseOrder, po_id).status == "partially_received"
    assert db.get(ProductVariant, vid).stock_qty == stock0 + 1
    assert _receive(client, manager_h, po_id, "DLV-2", [(vid, 3)]).status_code == 201
    db.expire_all()
    v = db.get(ProductVariant, vid)
    assert db.get(PurchaseOrder, po_id).status == "received" and v.stock_qty == stock0 + 4
    assert _count(db, StockMovement) == moves0 + 2
    expected = ((stock0 * cost0 + 4 * D(320)) / (stock0 + 4)).quantize(D("0.0001"))
    assert D(v.avg_cost).quantize(D("0.0001")) == expected                  # weighted average at the confirmed price
