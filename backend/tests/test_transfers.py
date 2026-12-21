"""Multi-store Phase 2: stock transfers between stores (approval, dispatch into In-transit, partial receipts, close
short) and immediate moves between locations of one store."""

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.orm.exc import StaleDataError

from app.models import AuditLog, InventoryBalance, ProductVariant, StockLocation, StockMovement, StockTransfer, User
from app.services import transfers as svc
from app.services.queries import today_local
from tests.test_stores import _balance, _stock_in, _totals_consistent, h

API = "/api/v1"
D = Decimal


@pytest.fixture
def net(client, admin_h, login, retail, db):
    """MAIN (manager, MAIN only) and B2 (manager mgr2, B2 only, with a backroom); 10 units of variant v at MAIN at
    cost 500 and 2 units of variant w at B2's floor."""
    b2 = client.post(f"{API}/stores", headers=admin_h, json={"code": "B2", "name": "Branch Two",
                                                             "invoice_prefix": "BTW"}).json()
    back = client.post(f"{API}/stores/{b2['id']}/locations", headers=admin_h,
                       json={"code": "B2-BACK", "name": "Backroom", "type": "backroom"}).json()
    r = client.post(f"{API}/users", headers=admin_h, json={"username": "mgr2", "full_name": "Manager Two",
                                                            "password": "password123", "role": "manager",
                                                            "store_ids": [b2["id"]]})
    assert r.status_code == 201, r.text
    main = db.scalar(select(StockLocation).where(StockLocation.code == "MAIN-STOCK"))
    locs = {loc["code"]: loc["id"] for loc in b2["locations"]}
    v, w = retail["variants"][0]["id"], retail["variants"][1]["id"]
    m = login("manager")
    m2 = h(login("mgr2"), b2["id"])
    assert _stock_in(client, m, v, 10).status_code == 200
    assert _stock_in(client, m2, w, 2, locs["B2-STOCK"]).status_code == 200
    return {"m": m, "m2": m2, "admin": admin_h, "main": main.store_id, "main_loc": main.id, "b2": b2["id"],
            "b2_floor": locs["B2-STOCK"], "b2_transit": locs["TRANSIT"], "b2_back": back["id"], "v": v, "w": w}


def _create(client, n, qty=4, headers=None, frm=None, to=None, variant=None):
    return client.post(f"{API}/transfers", headers=headers or n["m"], json={
        "from_location_id": frm or n["main_loc"], "to_location_id": to or n["b2_floor"], "notes": "for the sale",
        "items": [{"variant_id": variant or n["v"], "quantity": str(qty)}]})


def _approved(client, n, qty=4):
    t = _create(client, n, qty).json()
    for step in ("submit", "approve"):
        r = client.post(f"{API}/transfers/{t['id']}/{step}", headers=n["m"])
        assert r.status_code == 200, r.text
    return r.json()


def _dispatched(client, n, qty=4):
    t = _approved(client, n, qty)
    r = client.post(f"{API}/transfers/{t['id']}/dispatch", headers=n["m"])
    assert r.status_code == 200, r.text
    return r.json()


def _receive(client, n, tid, qty, ref="D1", headers=None, **extra):
    body = {"delivery_reference": ref, "received_date": today_local().isoformat(),
            "lines": [{"variant_id": n["v"], "quantity": str(qty)}]} | extra
    return client.post(f"{API}/transfers/{tid}/receive", headers=headers or n["m2"], json=body)


def _variant(db, vid) -> ProductVariant:
    db.expire_all()
    return db.get(ProductVariant, vid)


def _moves(db, tid):
    db.expire_all()
    return [(m.location_id, m.type, D(m.quantity)) for m in db.scalars(
        select(StockMovement).where(StockMovement.ref_type == "stock_transfer", StockMovement.ref_id == tid)
        .order_by(StockMovement.id))]


# ---------------------------------------------------------------- lifecycle


def test_full_lifecycle_keeps_the_business_total_and_average_cost(client, db, net):
    n = net
    t = _create(client, n).json()
    assert t["status"] == "draft" and t["number"].startswith("TRF/") and t["direction"] == "outgoing"
    assert set(t["actions"]) == {"edit", "submit", "cancel"}
    cost_before = D(_variant(db, n["v"]).avg_cost)
    t = _dispatched(client, n)
    assert t["status"] == "dispatched" and t["in_transit_qty"] == "4.000"
    assert _balance(db, n["v"], n["main_loc"]) == 6 and _balance(db, n["v"], n["b2_transit"]) == 4
    v = _variant(db, n["v"])
    assert D(v.stock_qty) == 10 and D(v.avg_cost) == cost_before and _totals_consistent(db)

    r = _receive(client, n, t["id"], 3)
    assert r.status_code == 201, r.text
    assert r.json()["transfer"]["status"] == "partially_received" and not r.json()["replayed"]
    assert _balance(db, n["v"], n["b2_floor"]) == 3 and _balance(db, n["v"], n["b2_transit"]) == 1
    r = _receive(client, n, t["id"], 1, ref="d2")
    done = r.json()["transfer"]
    assert done["status"] == "received" and done["closed_at"] and done["in_transit_qty"] == "0.000"
    assert [x["delivery_reference"] for x in done["receipts"]] == ["D1", "D2"]
    assert _balance(db, n["v"], n["b2_transit"]) == 0 and _balance(db, n["v"], n["b2_floor"]) == 4
    v = _variant(db, n["v"])
    assert D(v.stock_qty) == 10 and D(v.avg_cost) == cost_before and _totals_consistent(db)
    assert _moves(db, t["id"]) == [
        (n["main_loc"], "transfer_out", -4), (n["b2_transit"], "transfer_in", 4),
        (n["b2_transit"], "transfer_out", -3), (n["b2_floor"], "transfer_in", 3),
        (n["b2_transit"], "transfer_out", -1), (n["b2_floor"], "transfer_in", 1)]
    actions = list(db.scalars(select(AuditLog.action).where(AuditLog.entity == "stock_transfer",
                                                            AuditLog.entity_id == t["id"]).order_by(AuditLog.id)))
    assert actions == ["create", "submit", "approve", "dispatch", "receive", "receive"]
    approve = db.scalar(select(AuditLog).where(AuditLog.entity == "stock_transfer", AuditLog.action == "approve"))
    assert approve.details["self_approved"] is True


def test_draft_can_be_edited_and_cancel_or_reject_never_move_stock(client, db, net):
    n = net
    t = _create(client, n).json()
    r = client.put(f"{API}/transfers/{t['id']}", headers=n["m"], json={
        "from_location_id": n["main_loc"], "to_location_id": n["b2_back"], "notes": "",
        "items": [{"variant_id": n["v"], "quantity": "2"}]})
    assert r.status_code == 200 and r.json()["to_location_code"] == "B2-BACK" and r.json()["total_qty"] == "2.000"
    assert client.post(f"{API}/transfers/{t['id']}/cancel", headers=n["m"], json={"reason": "not needed"}
                       ).json()["status"] == "cancelled"
    t2 = _create(client, n).json()
    client.post(f"{API}/transfers/{t2['id']}/submit", headers=n["m"])
    assert client.post(f"{API}/transfers/{t2['id']}/reject", headers=n["m"], json={"reason": " "}).status_code == 422
    r = client.post(f"{API}/transfers/{t2['id']}/reject", headers=n["m"], json={"reason": "too few left"})
    assert r.json()["status"] == "rejected" and r.json()["status_reason"] == "too few left"
    assert r.json()["actions"] == []
    t3 = _approved(client, n)
    assert client.post(f"{API}/transfers/{t3['id']}/cancel", headers=n["m"]).json()["status"] == "cancelled"
    assert _balance(db, n["v"], n["main_loc"]) == 10 and _balance(db, n["v"], n["b2_transit"]) == 0
    assert not db.scalar(select(func.count()).select_from(StockMovement)
                         .where(StockMovement.ref_type == "stock_transfer"))
    # no edits, approvals or dispatch once cancelled or rejected
    for tid, step in ((t["id"], "submit"), (t2["id"], "approve"), (t3["id"], "dispatch")):
        assert client.post(f"{API}/transfers/{tid}/{step}", headers=n["m"]).status_code == 409


def test_cancel_after_dispatch_is_refused(client, net):
    t = _dispatched(client, net)
    r = client.post(f"{API}/transfers/{t['id']}/cancel", headers=net["m"])
    assert r.status_code == 409 and r.json()["detail"]["code"] == "invalid_status"


# ---------------------------------------------------------------- validation


def test_dispatch_is_all_or_nothing_when_source_stock_is_short(client, db, net):
    n = net
    t = client.post(f"{API}/transfers", headers=n["m"], json={
        "from_location_id": n["main_loc"], "to_location_id": n["b2_floor"],
        "items": [{"variant_id": n["v"], "quantity": "5"}, {"variant_id": n["w"], "quantity": "1"}]}).json()
    client.post(f"{API}/transfers/{t['id']}/submit", headers=n["m"])
    client.post(f"{API}/transfers/{t['id']}/approve", headers=n["m"])
    r = client.post(f"{API}/transfers/{t['id']}/dispatch", headers=n["m"])  # w has no stock at MAIN
    assert r.status_code == 409 and r.json()["detail"]["code"] == "insufficient_stock"
    assert client.get(f"{API}/transfers/{t['id']}", headers=n["m"]).json()["status"] == "approved"
    assert _balance(db, n["v"], n["main_loc"]) == 10 and _balance(db, n["v"], n["b2_transit"]) == 0
    assert _totals_consistent(db)


@pytest.mark.parametrize("frm,to,code", [
    ("main_loc", "main_loc", "same_store"), ("b2_floor", "b2_back", "same_store"),
    ("b2_transit", "main_loc", "location_system"), ("main_loc", "b2_transit", "location_system")])
def test_invalid_locations_are_refused(client, net, frm, to, code):
    r = _create(client, net, frm=net[frm], to=net[to], headers=h(net["admin"], net["main"]))
    assert r.status_code == 400 and r.json()["detail"]["code"] == code


def test_duplicate_items_whole_units_and_unknown_variants_are_refused(client, net):
    n = net
    body = {"from_location_id": n["main_loc"], "to_location_id": n["b2_floor"]}
    r = client.post(f"{API}/transfers", headers=n["m"], json=body | {
        "items": [{"variant_id": n["v"], "quantity": "1"}, {"variant_id": n["v"], "quantity": "2"}]})
    assert r.json()["detail"]["code"] == "duplicate_item"
    assert _create(client, n, qty="1.5").json()["detail"]["code"] == "invalid_quantity"
    assert _create(client, n, variant=999999).status_code == 404


def test_inactive_destination_location_is_refused_at_dispatch(client, admin_h, net):
    n = net
    t = _approved(client, n)
    assert client.patch(f"{API}/locations/{n['b2_back']}", headers=admin_h, json={"is_active": False}
                        ).status_code == 200
    # the destination is B2-STOCK (still active); retarget a second transfer to the inactive backroom: refused
    assert _create(client, n, to=n["b2_back"]).json()["detail"]["code"] == "location_inactive"
    assert client.post(f"{API}/transfers/{t['id']}/dispatch", headers=n["m"]).status_code == 200


# ---------------------------------------------------------------- receiving


def test_delivery_reference_replay_conflict_and_over_receipt(client, db, net):
    n = net
    t = _dispatched(client, n)
    assert _receive(client, n, t["id"], 2).status_code == 201
    moves = len(_moves(db, t["id"]))
    r = _receive(client, n, t["id"], 2, ref=" d1 ")  # normalised to D1: identical request
    assert r.status_code == 200 and r.json()["replayed"] and len(_moves(db, t["id"])) == moves
    r = _receive(client, n, t["id"], 1)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "delivery_reference_conflict"
    r = _receive(client, n, t["id"], 3, ref="D3")
    assert r.status_code == 400 and r.json()["detail"]["code"] == "over_receipt"
    future = (today_local() + timedelta(days=1)).isoformat()
    assert _receive(client, n, t["id"], 1, ref="D4", received_date=future).json()["detail"]["code"] == "future_date"
    r = client.post(f"{API}/transfers/{t['id']}/receive", headers=n["m2"], json={
        "delivery_reference": "D5", "received_date": today_local().isoformat(),
        "lines": [{"variant_id": n["w"], "quantity": "1"}]})
    assert r.json()["detail"]["code"] == "not_on_transfer"
    assert _balance(db, n["v"], n["b2_transit"]) == 2 and _totals_consistent(db)


def test_receiving_into_another_destination_location_and_refusals(client, db, net):
    n = net
    t = _dispatched(client, n)
    r = _receive(client, n, t["id"], 1, location_id=n["b2_back"])
    assert r.status_code == 201 and r.json()["receipt"]["location_code"] == "B2-BACK"
    assert _balance(db, n["v"], n["b2_back"]) == 1
    for loc, code in ((n["b2_transit"], "location_system"), (n["main_loc"], "location_store_mismatch")):
        r = _receive(client, n, t["id"], 1, ref=f"X{loc}", location_id=loc)
        assert r.status_code == 400 and r.json()["detail"]["code"] == code


def test_receipt_before_dispatch_is_refused(client, net):
    t = _approved(client, net)
    r = _receive(client, net, t["id"], 1)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "invalid_status"


def test_close_short_writes_off_only_the_remainder(client, db, net):
    n = net
    t = _dispatched(client, n)
    _receive(client, n, t["id"], 1)
    assert client.post(f"{API}/transfers/{t['id']}/close-short", headers=n["m2"], json={"reason": ""}
                       ).status_code == 422
    r = client.post(f"{API}/transfers/{t['id']}/close-short", headers=n["m2"], json={"reason": "carton damaged"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "closed_short" and body["items"][0]["lost_qty"] == "3.000"
    assert body["in_transit_qty"] == "0.000" and body["actions"] == []
    assert _balance(db, n["v"], n["b2_transit"]) == 0 and _balance(db, n["v"], n["b2_floor"]) == 1
    assert D(_variant(db, n["v"]).stock_qty) == 7 and _totals_consistent(db)
    assert _moves(db, t["id"])[-1] == (n["b2_transit"], "transit_loss", -3)
    audit = db.scalar(select(AuditLog).where(AuditLog.action == "close_short", AuditLog.entity == "stock_transfer"))
    assert audit.details["reason"] == "carton damaged" and audit.details["lines"][0]["lost"] == "3"
    assert _receive(client, n, t["id"], 1, ref="D9").status_code == 409


def test_close_short_with_nothing_received(client, db, net):
    t = _dispatched(client, net, qty=2)
    r = client.post(f"{API}/transfers/{t['id']}/close-short", headers=net["m2"], json={"reason": "lost in transit"})
    assert r.json()["status"] == "closed_short" and D(_variant(db, net["v"]).stock_qty) == 8


# ---------------------------------------------------------------- permissions


def test_each_step_needs_the_right_store(client, login, admin_h, net):
    n = net
    t = _create(client, n, headers=n["m2"]).json()  # destination manager may request stock
    assert t["direction"] == "incoming" and "submit" in t["actions"]
    assert client.post(f"{API}/transfers/{t['id']}/submit", headers=n["m2"]).status_code == 200
    r = client.post(f"{API}/transfers/{t['id']}/approve", headers=n["m2"])
    assert r.status_code == 403
    assert set(client.get(f"{API}/transfers/{t['id']}", headers=n["m"]).json()["actions"]) == {
        "approve", "reject", "cancel"}
    assert client.post(f"{API}/transfers/{t['id']}/approve", headers=n["m"]).status_code == 200
    assert client.post(f"{API}/transfers/{t['id']}/dispatch", headers=n["m2"]).status_code == 403
    assert client.post(f"{API}/transfers/{t['id']}/dispatch", headers=n["m"]).status_code == 200
    assert _receive(client, n, t["id"], 1, headers=n["m"]).status_code == 403
    assert client.post(f"{API}/transfers/{t['id']}/close-short", headers=n["m"],
                       json={"reason": "x"}).status_code == 403
    assert client.get(f"{API}/transfers/{t['id']}", headers=n["m"]).json()["actions"] == []
    assert _receive(client, n, t["id"], 4, headers=h(admin_h, n["b2"])).status_code == 201  # admins may act anywhere


def test_unrelated_managers_and_cashiers_cannot_see_or_act(client, admin_h, login, cashier_h, net):
    n = net
    s3 = client.post(f"{API}/stores", headers=admin_h, json={"code": "S3", "name": "Third",
                                                             "invoice_prefix": "S3"}).json()
    client.post(f"{API}/users", headers=admin_h, json={"username": "mgr3", "full_name": "Manager Three",
                                                        "password": "password123", "role": "manager",
                                                        "store_ids": [s3["id"]]})
    m3 = login("mgr3")
    t = _create(client, n).json()
    assert client.get(f"{API}/transfers/{t['id']}", headers=m3).status_code == 404
    assert client.post(f"{API}/transfers/{t['id']}/submit", headers=m3).status_code == 404
    assert client.get(f"{API}/transfers", headers=m3).json()["total"] == 0
    r = _create(client, n, headers=m3)
    assert r.status_code == 403
    assert client.get(f"{API}/transfers", headers=cashier_h).status_code == 403
    assert client.post(f"{API}/inventory/move", headers=cashier_h, json={
        "variant_id": n["v"], "from_location_id": n["main_loc"], "to_location_id": n["main_loc"],
        "quantity": "1"}).status_code == 403


def test_list_by_direction_and_directory(client, net):
    n = net
    out = _create(client, n).json()
    inc = client.post(f"{API}/transfers", headers=n["m2"], json={
        "from_location_id": n["b2_floor"], "to_location_id": n["main_loc"],
        "items": [{"variant_id": n["w"], "quantity": "1"}]}).json()
    lst = lambda d: [x["id"] for x in client.get(f"{API}/transfers?direction={d}", headers=n["m"]).json()["items"]]  # noqa: E731
    assert lst("outgoing") == [out["id"]] and lst("incoming") == [inc["id"]] and lst("") == [inc["id"], out["id"]]
    assert client.get(f"{API}/transfers?status=received", headers=n["m"]).json()["total"] == 0
    d = client.get(f"{API}/transfers/directory", headers=n["m"]).json()
    codes = {s["code"]: [loc["code"] for loc in s["locations"]] for s in d}
    assert codes == {"MAIN": ["MAIN-STOCK"], "B2": ["B2-STOCK", "B2-BACK"]}  # In-transit locations left out


# ---------------------------------------------------------------- concurrency


def test_concurrent_dispatch_moves_stock_once(engine, client, db, net):
    n = net
    t = _approved(client, n)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with Session() as a, Session() as b:
        ua, ub = a.scalar(select(User).where(User.username == "manager")), b.scalar(
            select(User).where(User.username == "admin"))
        ta, tb = a.get(StockTransfer, t["id"]), b.get(StockTransfer, t["id"])
        for x in (ta, tb):  # load everything first, as a request would
            _ = [(i.variant.sku, i.quantity) for i in x.items], x.from_location.store, x.to_location.store
            _ = x.transit_location
        svc.dispatch(a, ta, ua)
        a.commit()
        with pytest.raises(StaleDataError):
            svc.dispatch(b, tb, ub)
        b.rollback()
    assert _balance(db, n["v"], n["main_loc"]) == 6 and _balance(db, n["v"], n["b2_transit"]) == 4
    assert len(_moves(db, t["id"])) == 2 and _totals_consistent(db)


# ---------------------------------------------------------------- In-transit location is a system location


def test_transit_location_cannot_be_used_by_hand_or_edited(client, admin_h, net):
    n = net
    r = _stock_in(client, n["m2"], n["w"], 1, n["b2_transit"])
    assert r.status_code == 400 and r.json()["detail"]["code"] == "location_system"
    r = client.patch(f"{API}/locations/{n['b2_transit']}", headers=admin_h, json={"name": "x"})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "location_system"
    locs = client.get(f"{API}/stores/{n['b2']}/locations", headers=admin_h).json()
    assert [(loc["code"], loc["is_system"]) for loc in locs if loc["type"] == "transit"] == [("TRANSIT", True)]


def test_single_location_store_still_needs_no_location_for_manual_changes(client, db, net):
    """MAIN has one ordinary location plus In-transit: stock-in without a location still goes to MAIN-STOCK."""
    assert _stock_in(client, net["m"], net["v"], 1).status_code == 200
    assert _balance(db, net["v"], net["main_loc"]) == 11


def test_store_with_stock_in_transit_cannot_be_deactivated(client, admin_h, db, net):
    n = net
    client.post(f"{API}/inventory/stock-out", headers=n["m2"], json={
        "variant_id": n["w"], "location_id": n["b2_floor"], "quantity": "2", "reason": "other"})
    _dispatched(client, n, qty=1)
    r = client.patch(f"{API}/stores/{n['b2']}", headers=admin_h, json={"is_active": False})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "store_has_stock"


# ---------------------------------------------------------------- moves inside one store


def test_move_between_locations_of_one_store(client, db, net):
    n = net
    r = client.post(f"{API}/inventory/move", headers=n["m2"], json={
        "variant_id": n["w"], "from_location_id": n["b2_floor"], "to_location_id": n["b2_back"], "quantity": "2",
        "reason": "restock shelf"})
    assert r.status_code == 200, r.text
    assert (r.json()["from_qty"], r.json()["to_qty"], r.json()["store_total"]) == (
        "0.000", "2.000", "2.000")
    assert _balance(db, n["w"], n["b2_floor"]) == 0 and _balance(db, n["w"], n["b2_back"]) == 2
    assert D(_variant(db, n["w"]).stock_qty) == 2 and _totals_consistent(db)
    db.expire_all()
    out, inn = db.scalars(select(StockMovement).where(StockMovement.ref_type == "move").order_by(StockMovement.id))
    assert (out.type, D(out.quantity), inn.type, D(inn.quantity)) == ("transfer_out", -2, "transfer_in", 2)
    assert out.ref_id == inn.id and inn.ref_id == out.id and "restock shelf" in out.reason
    assert db.scalar(select(AuditLog).where(AuditLog.action == "move")).details["destination"] == "B2-BACK"


@pytest.mark.parametrize("frm,to,qty,status,code", [
    ("b2_floor", "b2_floor", "1", 400, "same_location"),
    ("b2_floor", "b2_back", "3", 409, "insufficient_stock"),
    ("b2_floor", "b2_transit", "1", 400, "location_system"),
    ("b2_floor", "main_loc", "1", 400, "location_store_mismatch")])
def test_move_refusals(client, db, net, frm, to, qty, status, code):
    n = net
    r = client.post(f"{API}/inventory/move", headers=n["m2"], json={
        "variant_id": n["w"], "from_location_id": n[frm], "to_location_id": n[to], "quantity": qty})
    assert r.status_code == status and r.json()["detail"]["code"] == code
    assert _balance(db, n["w"], n["b2_floor"]) == 2
    assert not db.scalar(select(func.count()).select_from(InventoryBalance).where(
        InventoryBalance.location_id == n["b2_transit"], InventoryBalance.quantity != 0))


# ---------------------------------------------------------------- stock in transit in reads


def test_stock_list_consolidated_and_dashboard_show_transit_apart_from_on_hand(client, admin_h, db, net):
    n = net
    _dispatched(client, n)
    b2 = {r["id"]: r for r in client.get(f"{API}/inventory", headers=n["m2"]).json()["items"]}
    assert (b2[n["v"]]["stock_qty"], b2[n["v"]]["in_transit"]) == ("0.000", "4.000")  # not on hand yet
    low = [r["id"] for r in client.get(f"{API}/inventory/low-stock", headers=n["m2"]).json()]
    assert n["v"] in low  # low stock is about stock on the shelves
    main = {r["id"]: r for r in client.get(f"{API}/inventory", headers=n["m"]).json()["items"]}
    assert (main[n["v"]]["stock_qty"], main[n["v"]]["in_transit"]) == ("6.000", "0.000")
    c = client.get(f"{API}/inventory/balances/consolidated?q={b2[n['v']]['sku']}", headers=admin_h).json()
    row = c["items"][0]
    assert (row["by_store"], row["in_transit"], row["total"]) == ({"MAIN": "6.000", "B2": "0"}, "4.000", "10.000")
    assert D(row["total"]) == D(_variant(db, n["v"]).stock_qty)
    dash = client.get(f"{API}/dashboard", headers=n["m2"]).json()
    assert D(dash["stock_value"]) == D(2) * D(_variant(db, n["w"]).avg_cost)  # on hand only
    _receive(client, n, _dispatched(client, n, qty=1)["id"], 1, ref="R1")
    b2 = {r["id"]: r for r in client.get(f"{API}/inventory", headers=n["m2"]).json()["items"]}
    assert (b2[n["v"]]["stock_qty"], b2[n["v"]]["in_transit"]) == ("1.000", "4.000")


def test_replenishment_counts_transit_in_the_position_but_not_as_in_stock_days(client, db, net):
    from app.models import Store, utcnow
    from app.services.point_in_time import load_history
    from app.services.queries import as_utc

    n = net
    _dispatched(client, n)
    hist = load_history(db, db.get(Store, n["b2"]))
    now = as_utc(utcnow())
    assert hist.in_transit(now) == {n["v"]: 4}
    assert hist.on_hand(now).get(n["v"], 0) == 0  # transit is not on hand
    assert n["v"] not in hist.stock_weights(now, D("0.5"))  # no in-stock days from transit movements
    main = load_history(db, db.get(Store, n["main"]))
    assert main.on_hand(now)[n["v"]] == 6 and main.in_transit(now) == {}

    r = client.get(f"{API}/replenishment/variants/{n['v']}/analysis", headers=n["m2"])
    assert r.status_code == 200, r.text
    f = r.json()["figures"]
    assert (D(f["on_hand"]), D(f["in_transit"]), D(f["incoming"]), D(f["stock_position"])) == (0, 4, 4, 4)


def test_ai_tools_report_transit_separately(db, net, client):
    from app.ai import replenishment_tools as rt
    from app.ai import tools as ai_tools

    n = net
    _dispatched(client, n)
    db.info["ai_store_id"] = n["b2"]
    try:
        summary = ai_tools.stock_summary(db, ai_tools.NoArgs())
        assert (summary["units"], summary["in_transit_units"]) == ("2.000", "4.000")
        rows = ai_tools.variant_stock(db, ai_tools.VariantQuery(query="*"))["variants"]
        assert {r["sku"]: r["stock"] for r in rows}[_variant(db, n["v"]).sku] == "0"
        pos = rt.inventory_position(db, rt.Pick(query=_variant(db, n["v"]).sku))
        item = pos["variants"][0]
        assert (item["on_hand"], item["in_transit"], item["incoming"]) == ("0", "4", "4")
    finally:
        db.info.pop("ai_store_id")
