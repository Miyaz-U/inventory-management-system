"""Confirmed incoming stock from approved purchase orders, and saved plans going out of date.

Reported case: approved PO for 2 × JKT100-OLI-L (received 0) to MAIN-STOCK, yet the Replenishment page still showed
incoming 0 and recommended 2. The calculation counts the order; the page was showing the plan saved before the order
was approved. Saved plans now say when the current data would give a different plan."""

import math
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select

from app.models import ProductVariant, StockLocation, User, utcnow
from app.seed import seed_demo
from app.services import replenishment as svc
from tests.test_ai_supplier_comparison import set_stock
from tests.test_purchase_orders import _approved, _po, _receive

API = "/api/v1"
SKU = "JKT100-OLI-L"


def _figures(client, h, vid):
    r = client.get(f"{API}/replenishment/variants/{vid}/analysis", headers=h)
    assert r.status_code == 200, r.text
    f = r.json()["figures"]
    return Decimal(f["on_hand"]), Decimal(f["incoming"]), Decimal(f["recommended_qty"])


def _rec(plan, sku=SKU):
    return next((r for r in plan["recommendations"] if r["data"]["sku"] == sku), None)


def _need_two(client, h, db):
    """Demo data with JKT100-OLI-L stock lowered (stock-out, as a manager would) until 2 units are recommended."""
    seed_demo(db)
    vid = db.scalar(select(ProductVariant.id).where(ProductVariant.sku == SKU))
    for left in range(9, -1, -1):
        set_stock(client, h, db, vid, left)
        if _figures(client, h, vid)[2] >= 2:
            break
    on_hand, incoming, qty = _figures(client, h, vid)
    assert qty == 2 and incoming == 0
    sid = client.get(f"{API}/suppliers", headers=h).json()["items"][0]["id"]
    return vid, sid, on_hand


def test_reported_case_approved_order_counts_and_the_old_plan_says_it_is_out_of_date(client, db, manager_h):
    vid, sid, on_hand = _need_two(client, manager_h, db)
    old = client.post(f"{API}/replenishment/plans", headers=manager_h).json()["plan"]
    rec = _rec(old)
    assert Decimal(rec["recommended_qty"]) == 2 and rec["data"]["figures"]["incoming"] == "0"
    assert old["out_of_date"] is False

    po = _approved(client, manager_h, sid, [(vid, 2, 1000)])
    assert po["status"] == "approved"
    main_stock = db.get(StockLocation, po["location_id"])
    assert main_stock.code == "MAIN-STOCK"

    # The calculation counts the 2 outstanding units and nothing is left to buy.
    assert _figures(client, manager_h, vid) == (on_hand, 2, 0)

    # Reopening the saved plan (a page refresh) shows the snapshot, now flagged as out of date.
    again = client.get(f"{API}/replenishment/plans/{old['id']}", headers=manager_h).json()
    assert _rec(again)["data"]["figures"]["incoming"] == "0"  # the snapshot is not rewritten
    assert again["out_of_date"] is True
    assert [c["kind"] for c in again["changes_since"]] == ["purchase_orders"]

    # Generating a plan recalculates: the variant is no longer recommended and its incoming order is shown.
    r = client.post(f"{API}/replenishment/plans", headers=manager_h)
    assert r.status_code == 201 and r.json()["created"] is True
    new = r.json()["plan"]
    assert new["id"] != old["id"] and _rec(new) is None and new["out_of_date"] is False
    assert client.get(f"{API}/replenishment/plans/{new['id']}", headers=manager_h).json()["out_of_date"] is False


def test_only_the_outstanding_quantity_counts_after_partial_receiving(client, db, manager_h):
    vid, sid, on_hand = _need_two(client, manager_h, db)
    po = _approved(client, manager_h, sid, [(vid, 2, 1000)])
    assert _receive(client, manager_h, po["id"], "DN-1", [(vid, 1)]).status_code == 201
    assert _figures(client, manager_h, vid)[:2] == (on_hand + 1, 1)  # 2 ordered − 1 received
    assert _receive(client, manager_h, po["id"], "DN-2", [(vid, 1)]).status_code == 201
    assert _figures(client, manager_h, vid)[:2] == (on_hand + 2, 0)  # fully received: on hand, not incoming


def test_close_short_writes_off_the_remainder(client, db, manager_h):
    vid, sid, on_hand = _need_two(client, manager_h, db)
    po = _approved(client, manager_h, sid, [(vid, 2, 1000)])
    assert _receive(client, manager_h, po["id"], "DN-1", [(vid, 1)]).status_code == 201
    r = client.post(f"{API}/purchase-orders/{po['id']}/close-short", headers=manager_h, json={"reason": "Discontinued"})
    assert r.status_code == 200, r.text
    assert _figures(client, manager_h, vid)[:2] == (on_hand + 1, 0)


def test_unapproved_rejected_and_cancelled_orders_do_not_count(client, db, manager_h):
    vid, sid, on_hand = _need_two(client, manager_h, db)
    base = (on_hand, 0, 2)
    _po(client, manager_h, sid, [(vid, 2, 1000)])  # draft
    assert _figures(client, manager_h, vid) == base
    pending = _po(client, manager_h, sid, [(vid, 2, 1000)])
    assert client.post(f"{API}/purchase-orders/{pending['id']}/submit", headers=manager_h).status_code == 200
    assert _figures(client, manager_h, vid) == base  # pending approval
    rejected = _po(client, manager_h, sid, [(vid, 2, 1000)])
    client.post(f"{API}/purchase-orders/{rejected['id']}/submit", headers=manager_h)
    r = client.post(f"{API}/purchase-orders/{rejected['id']}/reject", headers=manager_h, json={"reason": "Price"})
    assert r.status_code == 200, r.text
    assert _figures(client, manager_h, vid) == base
    cancelled = _approved(client, manager_h, sid, [(vid, 2, 1000)])
    assert _figures(client, manager_h, vid) == (on_hand, 2, 0)
    r = client.post(f"{API}/purchase-orders/{cancelled['id']}/cancel", headers=manager_h, json={"reason": "Not needed"})
    assert r.status_code == 200, r.text
    assert _figures(client, manager_h, vid) == base


def test_an_order_for_another_stores_location_does_not_count(client, db, manager_h, admin_h):
    vid, sid, on_hand = _need_two(client, manager_h, db)
    b2 = client.post(f"{API}/stores", headers=admin_h, json={"code": "B2", "name": "Branch Two"}).json()
    main_id = db.scalar(select(StockLocation.store_id).where(StockLocation.code == "MAIN-STOCK"))
    po = _po(client, {**admin_h, "X-Store-Id": str(b2["id"])}, sid, [(vid, 2, 1000)])
    assert db.get(StockLocation, po["location_id"]).store_id == b2["id"]
    h2 = {**admin_h, "X-Store-Id": str(b2["id"])}
    assert client.post(f"{API}/purchase-orders/{po['id']}/submit", headers=h2).status_code == 200
    assert client.post(f"{API}/purchase-orders/{po['id']}/approve", headers=h2).status_code == 200
    h1 = {**manager_h, "X-Store-Id": str(main_id)}
    assert _figures(client, h1, vid) == (on_hand, 0, 2)  # MAIN still needs 2: the order goes to Branch Two


def test_a_change_that_does_not_alter_the_plan_leaves_it_current(client, db, manager_h):
    seed_demo(db)
    plan = client.post(f"{API}/replenishment/plans", headers=manager_h).json()["plan"]
    vid = db.scalar(select(ProductVariant.id).where(ProductVariant.sku == SKU))
    assert _rec(plan) is None
    # Stock out one unit and put it back at the same cost: movements exist, the result is unchanged.
    cost = str(db.get(ProductVariant, vid).avg_cost)
    assert client.post(f"{API}/inventory/stock-out", headers=manager_h,
                       json={"variant_id": vid, "quantity": "1", "reason": "other"}).status_code == 200
    assert client.post(f"{API}/inventory/stock-in", headers=manager_h,
                       json={"variant_id": vid, "quantity": "1", "unit_cost": cost}).status_code == 200
    again = client.get(f"{API}/replenishment/plans/{plan['id']}", headers=manager_h).json()
    assert again["out_of_date"] is False and again["changes_since"] == []
    assert svc.plan_changes(db, db.get(svc.ReplenishmentPlan, plan["id"]))  # the cheap check did see movements


def test_a_plan_from_an_earlier_day_is_out_of_date(client, db, manager_h):
    seed_demo(db)
    user = db.scalar(select(User).where(User.username == "manager"))
    plan, _ = svc.generate_plan(db, user, now=utcnow() - timedelta(days=1))
    db.commit()
    got = client.get(f"{API}/replenishment/plans/{plan.id}", headers=manager_h).json()
    assert got["out_of_date"] is True and got["changes_since"][0]["kind"] == "earlier_day"


# ---------- regression: supplier lead time shortens the planning window (reported case KUR100-MAR-XL) ----------


def _set_lead_times(client, h, days):
    for s in client.get(f"{API}/suppliers", headers=h).json()["items"]:
        r = client.patch(f"{API}/suppliers/{s['id']}", headers=h, json={"name": s["name"], "lead_time_days": days})
        assert r.status_code == 200, r.text


def _analysis(client, h, vid):
    r = client.get(f"{API}/replenishment/variants/{vid}/analysis", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def _cover(f):
    return Decimal(f["window_demand"]) + Decimal(f["safety_stock"])


def test_a_recorded_lead_time_shorter_than_the_default_shortens_the_window_and_can_remove_a_line(client, db, manager_h):
    """Default lead time 14 days → 28-day window (14 + 14-day review). Suppliers then record 10 days → 24-day
    window, less demand to cover, and a variant whose stock covers the shorter window is no longer recommended."""
    seed_demo(db)
    vids = db.scalars(select(ProductVariant.id).where(ProductVariant.is_active).order_by(ProductVariant.id)).all()
    default = {v: _analysis(client, manager_h, v)["figures"] for v in vids}
    _set_lead_times(client, manager_h, 10)
    short = {v: _analysis(client, manager_h, v)["figures"] for v in vids}
    _set_lead_times(client, manager_h, None)
    # A variant with a whole stock level S that covers the 24-day window but not the 28-day one. Lowering stock
    # can itself move the forecast slightly (days in stock), so each candidate is measured again after the change.
    pick = None
    for v in vids:
        a, b = default[v], short[v]
        if a.get("window_days") != 28 or b.get("window_days") != 24 or a["r"] is None:
            continue
        stock = math.ceil(_cover(b))
        if not (stock < _cover(a) - Decimal("0.1") and stock <= Decimal(a["on_hand"])):
            continue
        set_stock(client, manager_h, db, v, stock)
        a2 = _analysis(client, manager_h, v)["figures"]
        _set_lead_times(client, manager_h, 10)
        b2 = _analysis(client, manager_h, v)["figures"]
        _set_lead_times(client, manager_h, None)
        if _cover(b2) <= stock < _cover(a2):
            pick = v
            break
    assert pick is not None, "demo data should contain a suitable variant"
    sku = db.get(ProductVariant, pick).sku

    f = _analysis(client, manager_h, pick)["figures"]  # default lead time: 28-day window, stock short of it
    assert (f["window_days"], f["required_qty_lead_time_days"]) == (28, 14)
    assert Decimal(f["on_hand"]) == stock < _cover(f) and Decimal(f["required_qty"]) > 0
    plan = client.post(f"{API}/replenishment/plans", headers=manager_h).json()["plan"]
    line = _rec(plan, sku)
    assert line is not None and line["data"]["figures"]["window_days"] == 28
    assert line["data"]["lead_time_days"] == 14 and line["data"]["lead_time_source"] == "default"

    _set_lead_times(client, manager_h, 10)
    f = _analysis(client, manager_h, pick)["figures"]
    assert (f["window_days"], f["required_qty_lead_time_days"]) == (24, 10)
    assert Decimal(f["window_demand"]) < Decimal(line["data"]["figures"]["window_demand"])  # fewer days of demand
    assert Decimal(f["safety_stock"]) == Decimal(line["data"]["figures"]["safety_stock"])  # not lead-time based
    assert _cover(f) <= Decimal(f["on_hand"]) and Decimal(f["required_qty"]) == 0
    assert Decimal(f["recommended_qty"]) == 0 and Decimal(f["on_hand"]) == stock  # stock itself unchanged
    r = client.post(f"{API}/replenishment/plans", headers=manager_h)
    assert r.status_code == 201 and r.json()["created"] is True
    assert _rec(r.json()["plan"], sku) is None


# ---------- regression: receiving moves quantity from incoming to on hand, counted once (JKT100-BLA-XL) ----------


def test_receiving_moves_quantity_from_incoming_to_on_hand_without_double_counting(client, db, manager_h):
    vid, sid, on_hand = _need_two(client, manager_h, db)
    before = _analysis(client, manager_h, vid)["figures"]
    need_before = Decimal(before["required_qty"])
    po = _approved(client, manager_h, sid, [(vid, 3, 1000)])

    def check(received):
        f = _analysis(client, manager_h, vid)["figures"]
        assert Decimal(f["on_hand"]) == on_hand + received
        assert Decimal(f["incoming"]) == 3 - received
        assert [Decimal(o["quantity"]) for o in f["incoming_orders"]] == ([3 - received] if received < 3 else [])
        # The order adds 3 to the stock position once, whether still incoming or already received.
        assert Decimal(f["stock_position"]) == on_hand + 3
        assert Decimal(f["required_qty"]) == max(Decimal(0), need_before - 3)
        return f

    check(0)
    assert _receive(client, manager_h, po["id"], "DN-1", [(vid, 1)]).status_code == 201
    check(1)
    assert _receive(client, manager_h, po["id"], "DN-2", [(vid, 2)]).status_code == 201
    f = check(3)
    assert Decimal(f["recommended_qty"]) == 0
    plan = client.post(f"{API}/replenishment/plans", headers=manager_h).json()["plan"]
    assert _rec(plan) is None
