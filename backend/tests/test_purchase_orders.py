"""R1: purchase-order lifecycle, self-approval audit, partial receiving and delivery-reference idempotency."""

import threading
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from app.core.errors import DomainError
from app.models import AuditLog, ProductVariant, Purchase, PurchaseOrderReceipt, StockMovement, User
from app.schemas.replenishment import ReceiveIn
from app.services import purchase_orders as svc
from app.services.queries import today_local

API = "/api/v1"
D = Decimal


def _po(client, h, supplier_id, lines, **extra):
    r = client.post(f"{API}/purchase-orders", headers=h, json={
        "supplier_id": supplier_id, "items": [{"variant_id": v, "quantity": str(q), "unit_cost": str(c)}
                                              for v, q, c in lines]} | extra)
    assert r.status_code == 201, r.text
    return r.json()


def _approved(client, h, supplier_id, lines):
    po = _po(client, h, supplier_id, lines)
    assert client.post(f"{API}/purchase-orders/{po['id']}/submit", headers=h).status_code == 200
    r = client.post(f"{API}/purchase-orders/{po['id']}/approve", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def _receive(client, h, po_id, ref, lines, **extra):
    body = {"delivery_reference": ref, "received_date": str(today_local()),
            "lines": [{"variant_id": v, "quantity": str(q)} for v, q in lines]} | extra
    return client.post(f"{API}/purchase-orders/{po_id}/receive", headers=h, json=body)


def _stock(db, vid):
    db.expire_all()
    return db.get(ProductVariant, vid).stock_qty


def _count(db, model, *where):
    db.expire_all()
    return db.scalar(select(func.count()).select_from(model).where(*where))


def test_lifecycle_with_self_approval_is_audited(client, manager_h, retail, db):
    v = retail["variants"][0]["id"]
    sup = retail["suppliers"][0]["id"]
    po = _po(client, manager_h, sup, [(v, 10, 300)], notes="Diwali stock")
    assert po["status"] == "draft" and po["number"].startswith("PO/") and po["total"] == "3000.00"
    assert po["items"][0]["remaining_qty"] == "10.000"
    pend = client.post(f"{API}/purchase-orders/{po['id']}/submit", headers=manager_h).json()
    assert pend["status"] == "pending"
    appr = client.post(f"{API}/purchase-orders/{po['id']}/approve", headers=manager_h).json()  # same manager
    assert appr["status"] == "approved" and appr["approved_at"]
    # No supplier lead time: the configured default (14 days) is used and labelled as such.
    assert appr["expected_date"] == str(today_local() + timedelta(days=14))
    assert appr["expected_date_source"] == "default"
    mgr = db.scalar(select(User).where(User.username == "manager"))
    approve_log = db.scalar(select(AuditLog).where(AuditLog.entity == "purchase_order", AuditLog.action == "approve"))
    assert approve_log.user_id == mgr.id
    assert approve_log.details["created_by"] == mgr.id and approve_log.details["approved_by"] == mgr.id
    assert approve_log.details["self_approved"] is True and approve_log.created_at is not None
    actions = db.scalars(select(AuditLog.action).where(AuditLog.entity == "purchase_order",
                                                       AuditLog.entity_id == po["id"]).order_by(AuditLog.id)).all()
    assert actions == ["create", "submit", "approve"]


def test_expected_date_from_supplier_lead_time_or_manual(client, manager_h, admin_h, retail):
    v = retail["variants"][0]["id"]
    sup = retail["suppliers"][1]
    client.patch(f"{API}/suppliers/{sup['id']}", headers=manager_h, json={"name": sup["name"], "lead_time_days": 5})
    po = _approved(client, manager_h, sup["id"], [(v, 2, 100)])
    assert po["expected_date"] == str(today_local() + timedelta(days=5)) and po["expected_date_source"] == "supplier"
    po2 = _po(client, manager_h, sup["id"], [(v, 2, 100)])
    client.post(f"{API}/purchase-orders/{po2['id']}/submit", headers=manager_h)
    manual = str(today_local() + timedelta(days=3))
    r = client.post(f"{API}/purchase-orders/{po2['id']}/approve", headers=admin_h, json={"expected_date": manual})
    assert r.json()["expected_date"] == manual and r.json()["expected_date_source"] == "manual"
    assert r.json()["approved_by"] != r.json()["created_by"]


@pytest.mark.parametrize("action", ["approve", "reject", "cancel", "submit"])
def test_invalid_transitions_are_rejected(client, manager_h, retail, action):
    v, sup = retail["variants"][0]["id"], retail["suppliers"][0]["id"]
    po = _po(client, manager_h, sup, [(v, 1, 10)])
    body = {"reason": "no"} if action == "reject" else None
    if action in ("approve", "reject"):  # draft cannot be approved/rejected directly
        assert client.post(f"{API}/purchase-orders/{po['id']}/{action}", headers=manager_h,
                           json=body).status_code == 409
    client.post(f"{API}/purchase-orders/{po['id']}/submit", headers=manager_h)
    client.post(f"{API}/purchase-orders/{po['id']}/reject", headers=manager_h, json={"reason": "price too high"})
    r = client.post(f"{API}/purchase-orders/{po['id']}/{action}", headers=manager_h, json=body)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "invalid_status"  # rejected is final


def test_reject_needs_reason_and_draft_editing(client, manager_h, retail):
    v1, v2 = retail["variants"][0]["id"], retail["variants"][1]["id"]
    sup = retail["suppliers"][0]["id"]
    po = _po(client, manager_h, sup, [(v1, 1, 10)])
    r = client.put(f"{API}/purchase-orders/{po['id']}", headers=manager_h, json={
        "supplier_id": sup, "items": [{"variant_id": v1, "quantity": "3", "unit_cost": "10"},
                                      {"variant_id": v2, "quantity": "2", "unit_cost": "5"}]})
    assert r.status_code == 200 and r.json()["total"] == "40.00" and r.json()["item_count"] == 2
    client.post(f"{API}/purchase-orders/{po['id']}/submit", headers=manager_h)
    assert client.put(f"{API}/purchase-orders/{po['id']}", headers=manager_h, json={
        "supplier_id": sup, "items": [{"variant_id": v1, "quantity": "1", "unit_cost": "1"}]}).status_code == 409
    assert client.post(f"{API}/purchase-orders/{po['id']}/reject", headers=manager_h, json={}).status_code == 422
    r = client.post(f"{API}/purchase-orders/{po['id']}/reject", headers=manager_h, json={"reason": "wrong sizes"})
    assert r.json()["status"] == "rejected" and r.json()["status_reason"] == "wrong sizes"


def test_create_validation(client, manager_h, retail):
    v, sup = retail["variants"][0]["id"], retail["suppliers"][0]["id"]
    item = {"variant_id": v, "quantity": "1", "unit_cost": "10"}
    post = lambda body: client.post(f"{API}/purchase-orders", headers=manager_h, json=body)  # noqa: E731
    assert post({"supplier_id": sup, "items": []}).status_code == 422
    assert post({"supplier_id": sup, "items": [item | {"quantity": "0"}]}).status_code == 422
    assert post({"supplier_id": sup, "items": [item, item]}).json()["detail"]["code"] == "duplicate_item"
    assert post({"supplier_id": 999, "items": [item]}).status_code == 404
    assert post({"supplier_id": sup, "items": [item | {"variant_id": 999}]}).status_code == 404
    client.patch(f"{API}/suppliers/{sup}", headers=manager_h, json={"name": "Alpha Textiles", "is_active": False})
    assert post({"supplier_id": sup, "items": [item]}).json()["detail"]["code"] == "inactive_supplier"


def test_partial_receiving_updates_stock_once_per_delivery(client, manager_h, retail, db):
    v1, v2 = retail["variants"][0]["id"], retail["variants"][1]["id"]
    po = _approved(client, manager_h, retail["suppliers"][0]["id"], [(v1, 10, 300), (v2, 4, 120)])
    r = _receive(client, manager_h, po["id"], "dn-001", [(v1, 6)], supplier_invoice_no="INV-9")
    assert r.status_code == 201 and r.json()["replayed"] is False
    out = r.json()["purchase_order"]
    assert out["status"] == "partially_received"
    assert {i["variant_id"]: (i["received_qty"], i["remaining_qty"]) for i in out["items"]} == {
        v1: ("6.000", "4.000"), v2: ("0.000", "4.000")}
    assert r.json()["receipt"]["delivery_reference"] == "DN-001"  # normalised
    assert _stock(db, v1) == D("6")
    purchase = db.get(Purchase, r.json()["receipt"]["purchase_id"])
    assert purchase.purchase_order_id == po["id"] and purchase.supplier_invoice_no == "INV-9"
    mv = db.scalars(select(StockMovement).where(StockMovement.variant_id == v1)).all()
    assert [(m.type, m.quantity, m.unit_cost, m.ref_type, m.ref_id) for m in mv] == [
        ("purchase", D("6"), D("300"), "purchase", purchase.id)]
    r = _receive(client, manager_h, po["id"], "DN-002", [(v1, 4), (v2, 4)])
    assert r.status_code == 201 and r.json()["purchase_order"]["status"] == "received"
    assert _stock(db, v1) == D("10") and _stock(db, v2) == D("4")
    assert len(r.json()["purchase_order"]["receipts"]) == 2
    r = _receive(client, manager_h, po["id"], "DN-003", [(v1, 1)])
    assert r.status_code == 409 and r.json()["detail"]["code"] == "invalid_status"
    # A fully received order can no longer be cancelled; neither can a partly received one (tested below).
    assert client.post(f"{API}/purchase-orders/{po['id']}/cancel", headers=manager_h).status_code == 409


def test_over_receipt_and_bad_lines_change_nothing(client, manager_h, retail, db):
    v1, v2 = retail["variants"][0]["id"], retail["variants"][1]["id"]
    po = _approved(client, manager_h, retail["suppliers"][0]["id"], [(v1, 5, 100)])
    cases = [
        ([(v1, 6)], {}, "over_receipt"),
        ([(v2, 1)], {}, "not_on_order"),
        ([(v1, 1), (v1, 1)], {}, "duplicate_item"),
        ([(v1, 1)], {"received_date": str(today_local() + timedelta(days=1))}, "future_date"),
    ]
    for i, (lines, extra, code) in enumerate(cases):
        r = _receive(client, manager_h, po["id"], f"BAD-{i}", lines, **extra)
        assert r.status_code == 400 and r.json()["detail"]["code"] == code, (code, r.text)
    assert _receive(client, manager_h, po["id"], "  ", [(v1, 1)]).status_code == 422
    assert _stock(db, v1) == 0 and _count(db, PurchaseOrderReceipt) == 0 and _count(db, Purchase) == 0
    assert client.get(f"{API}/purchase-orders/{po['id']}", headers=manager_h).json()["status"] == "approved"


def test_receiving_requires_approval(client, manager_h, retail):
    v = retail["variants"][0]["id"]
    po = _po(client, manager_h, retail["suppliers"][0]["id"], [(v, 5, 100)])
    assert _receive(client, manager_h, po["id"], "X1", [(v, 1)]).status_code == 409  # draft
    client.post(f"{API}/purchase-orders/{po['id']}/submit", headers=manager_h)
    assert _receive(client, manager_h, po["id"], "X1", [(v, 1)]).status_code == 409  # pending


def test_delivery_reference_replay_and_conflicts(client, manager_h, admin_h, retail, db):
    v1, v2 = retail["variants"][0]["id"], retail["variants"][1]["id"]
    po = _approved(client, manager_h, retail["suppliers"][0]["id"], [(v1, 10, 300), (v2, 10, 100)])
    first = _receive(client, manager_h, po["id"], "DN-7", [(v1, 3), (v2, 2)], supplier_invoice_no="S-1")
    assert first.status_code == 201
    movements, audits = _count(db, StockMovement), _count(db, AuditLog, AuditLog.action == "receive")
    # Identical request (reference differently spaced/cased, lines in another order, another user): replay.
    again = _receive(client, admin_h, po["id"], "  dn-7 ", [(v2, "2.000"), (v1, 3)], supplier_invoice_no="S-1")
    assert again.status_code == 200 and again.json()["replayed"] is True
    assert again.json()["receipt"]["id"] == first.json()["receipt"]["id"]
    assert _stock(db, v1) == D("3") and _count(db, StockMovement) == movements
    assert _count(db, AuditLog, AuditLog.action == "receive") == audits
    assert _count(db, PurchaseOrderReceipt) == 1 and _count(db, Purchase) == 1
    # Same reference, different details: rejected, nothing changes.
    for lines, extra, field in (
        ([(v1, 4), (v2, 2)], {"supplier_invoice_no": "S-1"}, "lines"),
        ([(v1, 3), (v2, 2)], {"supplier_invoice_no": "S-2"}, "supplier_invoice_no"),
        ([(v1, 3), (v2, 2)], {"supplier_invoice_no": "S-1",
                              "received_date": str(today_local() - timedelta(days=1))}, "received_date"),
        ([(v1, 3), (v2, 2)], {"supplier_invoice_no": "S-1", "notes": "extra"}, "notes"),
    ):
        r = _receive(client, manager_h, po["id"], "DN-7", lines, **extra)
        assert r.status_code == 409 and r.json()["detail"]["code"] == "delivery_reference_conflict"
        assert field in r.json()["detail"]["message"]
    assert _stock(db, v1) == D("3") and _count(db, PurchaseOrderReceipt) == 1
    # The same reference on a different order is allowed (uniqueness is per order).
    po2 = _approved(client, manager_h, retail["suppliers"][1]["id"], [(v1, 2, 290)])
    assert _receive(client, manager_h, po2["id"], "DN-7", [(v1, 2)]).status_code == 201
    assert _stock(db, v1) == D("5")


def test_cancellation_rules(client, manager_h, retail):
    v = retail["variants"][0]["id"]
    sup = retail["suppliers"][0]["id"]
    for stage in ("draft", "pending", "approved"):
        po = _po(client, manager_h, sup, [(v, 2, 10)])
        if stage != "draft":
            client.post(f"{API}/purchase-orders/{po['id']}/submit", headers=manager_h)
        if stage == "approved":
            client.post(f"{API}/purchase-orders/{po['id']}/approve", headers=manager_h)
        r = client.post(f"{API}/purchase-orders/{po['id']}/cancel", headers=manager_h, json={"reason": "not needed"})
        assert r.status_code == 200 and r.json()["status"] == "cancelled", stage
    po = _approved(client, manager_h, sup, [(v, 2, 10)])
    _receive(client, manager_h, po["id"], "P1", [(v, 1)])
    assert client.post(f"{API}/purchase-orders/{po['id']}/cancel", headers=manager_h).status_code == 409


def test_direct_purchase_entry_is_unchanged(client, manager_h, retail, db):
    v = retail["variants"][0]["id"]
    sup = retail["suppliers"][0]["id"]
    po = _approved(client, manager_h, sup, [(v, 5, 100)])
    r = client.post(f"{API}/purchases", headers=manager_h, json={
        "supplier_id": sup, "purchase_date": str(today_local()),
        "items": [{"variant_id": v, "quantity": "3", "unit_cost": "100"}]})
    assert r.status_code == 201
    assert db.get(Purchase, r.json()["id"]).purchase_order_id is None
    assert _stock(db, v) == D("3")
    detail = client.get(f"{API}/purchase-orders/{po['id']}", headers=manager_h).json()
    assert detail["items"][0]["remaining_qty"] == "5.000" and detail["status"] == "approved"


def test_list_filters_and_permissions(client, manager_h, cashier_h, retail):
    v = retail["variants"][0]["id"]
    a = _po(client, manager_h, retail["suppliers"][0]["id"], [(v, 1, 1)])
    _approved(client, manager_h, retail["suppliers"][1]["id"], [(v, 1, 1)])
    assert client.get(f"{API}/purchase-orders?status=draft", headers=manager_h).json()["total"] == 1
    assert client.get(f"{API}/purchase-orders?q=beta", headers=manager_h).json()["total"] == 1
    assert client.get(f"{API}/purchase-orders/999", headers=manager_h).status_code == 404
    for method, url in (("get", "/purchase-orders"), ("post", "/purchase-orders"),
                        ("post", f"/purchase-orders/{a['id']}/approve"),
                        ("post", f"/purchase-orders/{a['id']}/receive")):
        assert getattr(client, method)(f"{API}{url}", headers=cashier_h).status_code == 403


def _threaded(engine, calls):
    """Run receive_and_commit calls simultaneously, each in its own session (as separate requests would)."""
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    barrier, results = threading.Barrier(len(calls)), [None] * len(calls)

    def run(i, po_id, body):
        with Session() as s:
            user = s.scalar(select(User).where(User.username == "manager"))
            barrier.wait()
            try:
                results[i] = ("ok",) + svc.receive_and_commit(s, po_id, body, user)
            except DomainError as e:
                results[i] = ("error", e.code)

    threads = [threading.Thread(target=run, args=(i, *c)) for i, c in enumerate(calls)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    return results


def test_concurrent_identical_deliveries_add_stock_once(client, manager_h, retail, db, engine):
    v = retail["variants"][0]["id"]
    po = _approved(client, manager_h, retail["suppliers"][0]["id"], [(v, 10, 100)])
    body = ReceiveIn(delivery_reference="DN-RACE", received_date=today_local(), lines=[{"variant_id": v,
                                                                                         "quantity": "6"}])
    results = _threaded(engine, [(po["id"], body)] * 4)
    assert all(r[0] == "ok" for r in results), results
    assert sorted(r[2] for r in results) == [False, True, True, True]  # one receipt, three replays
    assert len({r[1] for r in results}) == 1
    assert _count(db, PurchaseOrderReceipt) == 1 and _count(db, Purchase) == 1
    assert _count(db, StockMovement, StockMovement.variant_id == v) == 1 and _stock(db, v) == D("6")


def test_concurrent_different_deliveries_cannot_over_receive(client, manager_h, retail, db, engine):
    v = retail["variants"][0]["id"]
    po = _approved(client, manager_h, retail["suppliers"][0]["id"], [(v, 10, 100)])
    bodies = [ReceiveIn(delivery_reference=f"DN-{i}", received_date=today_local(),
                        lines=[{"variant_id": v, "quantity": "6"}]) for i in range(2)]
    results = _threaded(engine, [(po["id"], b) for b in bodies])
    ok = [r for r in results if r[0] == "ok"]
    failed = [r for r in results if r[0] == "error"]
    assert len(ok) == 1 and len(failed) == 1, results
    assert failed[0][1] in ("conflict", "over_receipt")  # lost the race, or saw the new remaining quantity
    assert _stock(db, v) == D("6") and _count(db, PurchaseOrderReceipt) == 1
    detail = client.get(f"{API}/purchase-orders/{po['id']}", headers=manager_h).json()
    assert detail["items"][0]["received_qty"] == "6.000" and detail["status"] == "partially_received"


# ---------- close short (R1 follow-up) ----------


def test_close_short_writes_off_remainder_and_keeps_received_goods(client, manager_h, retail, db):
    v1, v2 = retail["variants"][0]["id"], retail["variants"][1]["id"]
    po = _approved(client, manager_h, retail["suppliers"][0]["id"], [(v1, 10, 300), (v2, 4, 120)])
    assert _receive(client, manager_h, po["id"], "DN-1", [(v1, 6)]).status_code == 201
    purchases, movements = _count(db, Purchase), _count(db, StockMovement)
    r = client.post(f"{API}/purchase-orders/{po['id']}/close-short", headers=manager_h,
                    json={"reason": "Supplier discontinued the blue kurta"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "closed_short" and out["closed_at"] and out["closed_by"]
    assert out["status_reason"] == "Supplier discontinued the blue kurta"
    assert {i["variant_id"]: (i["received_qty"], i["short_closed_qty"], i["remaining_qty"]) for i in out["items"]} == {
        v1: ("6.000", "4.000", "0.000"), v2: ("0.000", "4.000", "0.000")}
    # Nothing already received is touched: stock, purchases, movements and the receipt all remain.
    assert _stock(db, v1) == D("6") and _stock(db, v2) == D("0")
    assert _count(db, Purchase) == purchases and _count(db, StockMovement) == movements
    assert len(out["receipts"]) == 1
    # Audit: who, when, why and the quantities affected per line.
    mgr = db.scalar(select(User).where(User.username == "manager"))
    log = db.scalar(select(AuditLog).where(AuditLog.action == "close_short"))
    assert log.user_id == mgr.id and log.entity_id == po["id"] and log.created_at is not None
    assert log.details["reason"] == "Supplier discontinued the blue kurta" and log.details["closed_at"]
    assert log.details["lines"] == [
        {"variant_id": v1, "ordered": "10", "received": "6", "closed_short": "4"},
        {"variant_id": v2, "ordered": "4", "received": "0", "closed_short": "4"}]
    actions = db.scalars(select(AuditLog.action).where(AuditLog.entity == "purchase_order",
                                                       AuditLog.entity_id == po["id"]).order_by(AuditLog.id)).all()
    assert actions == ["create", "submit", "approve", "receive", "close_short"]


def test_closed_short_order_rejects_receiving_and_other_actions(client, manager_h, retail, db):
    v = retail["variants"][0]["id"]
    po = _approved(client, manager_h, retail["suppliers"][0]["id"], [(v, 10, 300)])
    _receive(client, manager_h, po["id"], "DN-1", [(v, 6)])
    client.post(f"{API}/purchase-orders/{po['id']}/close-short", headers=manager_h, json={"reason": "short"})
    r = _receive(client, manager_h, po["id"], "DN-2", [(v, 1)])
    assert r.status_code == 409 and r.json()["detail"]["code"] == "invalid_status"
    # Retrying the delivery that was already recorded still just returns it (no stock change).
    again = _receive(client, manager_h, po["id"], "DN-1", [(v, 6)])
    assert again.status_code == 200 and again.json()["replayed"] is True
    assert _stock(db, v) == D("6") and _count(db, PurchaseOrderReceipt) == 1
    for action, body in (("close-short", {"reason": "again"}), ("cancel", None), ("approve", None),
                         ("submit", None), ("reject", {"reason": "x"})):
        r = client.post(f"{API}/purchase-orders/{po['id']}/{action}", headers=manager_h, json=body)
        assert r.status_code == 409, action
    assert client.get(f"{API}/purchase-orders?status=closed_short", headers=manager_h).json()["total"] == 1


@pytest.mark.parametrize("stage", ["draft", "pending", "approved", "received", "rejected", "cancelled"])
def test_close_short_only_from_partially_received(client, manager_h, retail, stage):
    v = retail["variants"][0]["id"]
    po = _po(client, manager_h, retail["suppliers"][0]["id"], [(v, 2, 10)])
    steps = {"pending": ["submit"], "approved": ["submit", "approve"], "received": ["submit", "approve"],
             "rejected": ["submit", "reject"], "cancelled": ["cancel"]}.get(stage, [])
    for s in steps:
        client.post(f"{API}/purchase-orders/{po['id']}/{s}", headers=manager_h,
                    json={"reason": "r"} if s == "reject" else None)
    if stage == "received":
        _receive(client, manager_h, po["id"], "ALL", [(v, 2)])
    assert client.get(f"{API}/purchase-orders/{po['id']}", headers=manager_h).json()["status"] == stage
    r = client.post(f"{API}/purchase-orders/{po['id']}/close-short", headers=manager_h, json={"reason": "r"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "invalid_status"


def test_close_short_needs_reason_and_manager(client, manager_h, cashier_h, retail):
    v = retail["variants"][0]["id"]
    po = _approved(client, manager_h, retail["suppliers"][0]["id"], [(v, 5, 10)])
    _receive(client, manager_h, po["id"], "DN-1", [(v, 1)])
    url = f"{API}/purchase-orders/{po['id']}/close-short"
    assert client.post(url, headers=manager_h, json={}).status_code == 422
    assert client.post(url, headers=manager_h, json={"reason": ""}).status_code == 422
    assert client.post(url, headers=manager_h).status_code == 422
    assert client.post(url, headers=cashier_h, json={"reason": "x"}).status_code == 403
    assert client.post(f"{API}/purchase-orders/999/close-short", headers=manager_h,
                       json={"reason": "x"}).status_code == 404
    assert client.get(f"{API}/purchase-orders/{po['id']}", headers=manager_h).json()["status"] == "partially_received"


def test_closed_quantity_cannot_exceed_order_in_database(client, manager_h, retail, db):
    """DB backstop: received + written-off quantity can never exceed the ordered quantity."""
    from sqlalchemy.exc import IntegrityError

    from app.models import PurchaseOrderItem
    v = retail["variants"][0]["id"]
    po = _approved(client, manager_h, retail["suppliers"][0]["id"], [(v, 5, 10)])
    _receive(client, manager_h, po["id"], "DN-1", [(v, 3)])
    item = db.scalar(select(PurchaseOrderItem).where(PurchaseOrderItem.purchase_order_id == po["id"]))
    item.short_closed_qty = D("3")
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_close_short_races_with_receiving(client, manager_h, retail, db, engine):
    """A delivery and a close-short submitted together: whichever commits second is refused, and the order's
    quantities stay consistent (received + written off never exceeds ordered)."""
    v = retail["variants"][0]["id"]
    po = _approved(client, manager_h, retail["suppliers"][0]["id"], [(v, 10, 100)])
    _receive(client, manager_h, po["id"], "DN-1", [(v, 2)])
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    barrier, results = threading.Barrier(2), {}

    def deliver():
        with Session() as s:
            user = s.scalar(select(User).where(User.username == "manager"))
            body = ReceiveIn(delivery_reference="DN-2", received_date=today_local(),
                             lines=[{"variant_id": v, "quantity": "3"}])
            barrier.wait()
            try:
                svc.receive_and_commit(s, po["id"], body, user)
                results["deliver"] = "ok"
            except DomainError as e:
                results["deliver"] = e.code

    def close():
        from sqlalchemy.orm.exc import StaleDataError

        from app.models import PurchaseOrder
        with Session() as s:
            user = s.scalar(select(User).where(User.username == "manager"))
            order = s.get(PurchaseOrder, po["id"])
            _ = order.items
            barrier.wait()
            try:
                svc.close_short(s, order, "race", user)
                s.commit()
                results["close"] = "ok"
            except DomainError as e:
                s.rollback()
                results["close"] = e.code
            except StaleDataError:
                s.rollback()
                results["close"] = "stale"

    threads = [threading.Thread(target=deliver), threading.Thread(target=close)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert list(results.values()).count("ok") >= 1, results
    detail = client.get(f"{API}/purchase-orders/{po['id']}", headers=manager_h).json()
    item = detail["items"][0]
    total = D(item["received_qty"]) + D(item["short_closed_qty"])
    assert total <= D("10") and D(item["remaining_qty"]) >= 0
    assert _stock(db, v) == D(item["received_qty"])
    if detail["status"] == "closed_short":
        assert total == D("10")
