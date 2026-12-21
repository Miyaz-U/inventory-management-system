"""Supplier order charges on purchase orders and purchases (supplier comparison fix, decision B).

One charge per purchase order, stored on the order and included in its total; billed once, on the purchase record of
the first delivery; never added to any item's unit cost or to stock valuation. Draft orders created from a
replenishment plan carry the supplier's recorded charge."""
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from app.models import AuditLog, Purchase, PurchaseOrder, PurchaseOrderItem, ReplenishmentRecommendation, StockMovement
from app.seed import seed_demo
from app.services.queries import today_local
from tests.test_purchase_orders import _po, _receive
from tests.test_replenishment_price_confirmation import _plan, _price, _supplier

API = "/api/v1"
D = Decimal


def _approve_po(client, h, po_id):
    assert client.post(f"{API}/purchase-orders/{po_id}/submit", headers=h).status_code == 200
    r = client.post(f"{API}/purchase-orders/{po_id}/approve", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def test_order_charge_is_part_of_the_order_total_and_audited(client, manager_h, retail, db):
    v1 = retail["variants"][0]["id"]
    po = _po(client, manager_h, retail["suppliers"][0]["id"], [(v1, 3, 100)], order_charge="45.50")
    assert (po["order_charge"], po["total"]) == ("45.50", "345.50")
    r = client.put(f"{API}/purchase-orders/{po['id']}", headers=manager_h, json={
        "supplier_id": retail["suppliers"][0]["id"], "order_charge": "20",
        "items": [{"variant_id": v1, "quantity": "2", "unit_cost": "100"}]})
    assert r.status_code == 200 and (r.json()["order_charge"], r.json()["total"]) == ("20.00", "220.00")
    log = db.scalars(select(AuditLog).where(AuditLog.entity == "purchase_order").order_by(AuditLog.id)).all()
    assert [D(str(a.details["order_charge"])) for a in log[-2:]] == [D("45.50"), D("20.00")]
    # No charge given: 0, and the total is the goods value exactly as before.
    plain = _po(client, manager_h, retail["suppliers"][0]["id"], [(v1, 1, 100)])
    assert (plain["order_charge"], plain["total"]) == ("0.00", "100.00")


def test_negative_order_charge_is_rejected(client, manager_h, retail):
    r = client.post(f"{API}/purchase-orders", headers=manager_h, json={
        "supplier_id": retail["suppliers"][0]["id"], "order_charge": "-1",
        "items": [{"variant_id": retail["variants"][0]["id"], "quantity": "1", "unit_cost": "1"}]})
    assert r.status_code == 422


def test_charge_is_billed_with_the_first_delivery_only_and_not_in_stock_cost(client, manager_h, retail, db):
    v1 = retail["variants"][0]["id"]
    po = _po(client, manager_h, retail["suppliers"][0]["id"], [(v1, 10, 300)], order_charge="150")
    _approve_po(client, manager_h, po["id"])
    first = _receive(client, manager_h, po["id"], "DN-1", [(v1, 4)]).json()
    second = _receive(client, manager_h, po["id"], "DN-2", [(v1, 6)]).json()
    p1, p2 = (db.get(Purchase, x["receipt"]["purchase_id"]) for x in (first, second))
    assert (p1.order_charge, p1.total) == (D("150"), D("1350"))  # 4 × 300 + 150
    assert (p2.order_charge, p2.total) == (D("0"), D("1800"))  # 6 × 300, charge already billed
    assert second["purchase_order"]["status"] == "received" and second["purchase_order"]["order_charge"] == "150.00"
    costs = db.scalars(select(StockMovement.unit_cost).where(StockMovement.variant_id == v1)).all()
    assert costs == [D("300"), D("300")]  # the charge never changes the item's unit cost
    r = client.get(f"{API}/purchases/{p1.id}", headers=manager_h)
    assert r.status_code == 200 and (r.json()["order_charge"], r.json()["total"]) == ("150.00", "1350.00")


def test_replayed_first_delivery_does_not_bill_the_charge_twice(client, manager_h, retail, db):
    v1 = retail["variants"][0]["id"]
    po = _po(client, manager_h, retail["suppliers"][0]["id"], [(v1, 2, 50)], order_charge="10")
    _approve_po(client, manager_h, po["id"])
    a = _receive(client, manager_h, po["id"], "DN-9", [(v1, 1)])
    b = _receive(client, manager_h, po["id"], "DN-9", [(v1, 1)])
    assert a.status_code == 201 and b.status_code == 200 and b.json()["replayed"] is True
    rows = db.scalars(select(Purchase).where(Purchase.purchase_order_id == po["id"])).all()
    assert [(p.order_charge, p.total) for p in rows] == [(D("10"), D("60"))]


def test_direct_purchase_can_record_a_charge_and_defaults_to_none(client, manager_h, retail, db):
    v1 = retail["variants"][0]["id"]
    body = {"supplier_id": retail["suppliers"][0]["id"], "purchase_date": str(today_local()),
            "items": [{"variant_id": v1, "quantity": "2", "unit_cost": "100"}]}
    r = client.post(f"{API}/purchases", headers=manager_h, json=body)
    assert r.status_code == 201 and (r.json()["order_charge"], r.json()["total"]) == ("0.00", "200.00")
    r = client.post(f"{API}/purchases", headers=manager_h, json=body | {"order_charge": "35"})
    assert r.status_code == 201 and (r.json()["order_charge"], r.json()["total"]) == ("35.00", "235.00")


def test_draft_order_from_a_plan_carries_supplier_quantity_price_and_charge(client, db, manager_h):
    seed_demo(db)
    vid = _plan(client, manager_h)["recommendations"][0]["variant_id"]
    q = _supplier(client, manager_h, "Charge Co", lead_time_days=2, order_charge="75")
    _price(client, manager_h, q, vid, 255)
    rec = next(r for r in _plan(client, manager_h)["recommendations"] if r["variant_id"] == vid)
    row = next(s for s in rec["data"]["suppliers"]["suppliers"] if s["supplier_id"] == q)
    assert rec["supplier_id"] == q and D(row["goods_cost"]) == D(row["quantity"]) * 255
    # The demo suppliers have no recorded charge, so totals are not comparable and are not shown.
    assert row["total_cost"] is None and "order charge missing" in rec["data"]["suppliers"]["total_cost_note"]
    r = client.post(f"{API}/replenishment/recommendations/{rec['id']}/approve", headers=manager_h,
                    json={"unit_price": "255"})
    assert r.status_code == 200, r.text
    assert client.post(f"{API}/replenishment/plans/{rec['plan_id']}/draft-orders", headers=manager_h).status_code == 201
    item = db.scalars(select(PurchaseOrderItem).where(PurchaseOrderItem.recommendation_id == rec["id"])).one()
    po = db.get(PurchaseOrder, item.purchase_order_id)
    assert (po.supplier_id, item.quantity, item.unit_cost) == (q, D(row["quantity"]), D("255"))
    assert (po.order_charge, po.total) == (D("75"), D(row["quantity"]) * 255 + 75)


def test_supplier_without_a_recorded_charge_gives_a_zero_charge_draft(client, db, manager_h):
    seed_demo(db)
    vid = _plan(client, manager_h)["recommendations"][0]["variant_id"]
    q = _supplier(client, manager_h, "No Charge Co", lead_time_days=2)
    _price(client, manager_h, q, vid, 255)
    rec = next(r for r in _plan(client, manager_h)["recommendations"] if r["variant_id"] == vid)
    client.post(f"{API}/replenishment/recommendations/{rec['id']}/approve", headers=manager_h, json={"unit_price": "255"})
    assert client.post(f"{API}/replenishment/plans/{rec['plan_id']}/draft-orders", headers=manager_h).status_code == 201
    item = db.scalars(select(PurchaseOrderItem).where(PurchaseOrderItem.recommendation_id == rec["id"])).one()
    assert db.get(PurchaseOrder, item.purchase_order_id).order_charge == D("0")


def test_approval_refuses_a_zero_quantity(client, db, manager_h):
    seed_demo(db)
    rec = _plan(client, manager_h)["recommendations"][0]
    row = rec["data"]["suppliers"]["suppliers"][0]
    saved = db.get(ReplenishmentRecommendation, rec["id"])
    for s in saved.data["suppliers"]["suppliers"]:
        if s["supplier_id"] == row["supplier_id"]:
            s["quantity"] = s["base_quantity"] = "0"  # a supplier row with nothing to order
    flag_modified(saved, "data")
    db.commit()
    r = client.post(f"{API}/replenishment/recommendations/{rec['id']}/approve", headers=manager_h,
                    json={"supplier_id": row["supplier_id"], "unit_price": "100"})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "zero_quantity"


def test_draft_order_uses_the_moq_quantity_only_after_the_manager_accepts_it(client, db, manager_h):
    seed_demo(db)
    vid = _plan(client, manager_h)["recommendations"][0]["variant_id"]
    q = _supplier(client, manager_h, "Min Co", lead_time_days=2, order_charge="150")
    _price(client, manager_h, q, vid, 1480, moq=500)
    rec = next(r for r in _plan(client, manager_h)["recommendations"] if r["variant_id"] == vid)
    row = next(s for s in rec["data"]["suppliers"]["suppliers"] if s["supplier_id"] == q)
    base = D(rec["recommended_qty"])
    assert D(row["base_quantity"]) == base < 500 and D(row["quantity"]) == 500  # the plan line is not raised
    assert D(row["goods_cost"]) == 500 * 1480 and D(row["moq"]["extra_units"]) == 500 - base
    url = f"{API}/replenishment/recommendations/{rec['id']}/approve"
    body = {"supplier_id": q, "unit_price": "1480"}
    assert client.post(url, headers=manager_h, json=body).json()["detail"]["code"] == "moq_decision_required"
    assert client.post(url, headers=manager_h, json=body | {"accept_moq": False}).json()["status"] == "open"
    r = client.post(f"{API}/replenishment/plans/{rec['plan_id']}/draft-orders", headers=manager_h)
    assert r.status_code == 201 and r.json()["purchase_order_ids"] == []  # nothing ordered without a decision
    assert client.post(url, headers=manager_h, json=body | {"accept_moq": True}).json()["status"] == "approved"
    assert client.post(f"{API}/replenishment/plans/{rec['plan_id']}/draft-orders", headers=manager_h).status_code == 201
    item = db.scalars(select(PurchaseOrderItem).where(PurchaseOrderItem.recommendation_id == rec["id"])).one()
    po = db.get(PurchaseOrder, item.purchase_order_id)
    assert (item.quantity, item.unit_cost, po.order_charge, po.total) == (D(500), D(1480), D(150), D(500 * 1480 + 150))
