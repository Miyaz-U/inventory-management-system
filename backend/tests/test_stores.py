"""Multi-store Phase 1: stores, stock locations, per-location balances, store access and store-scoped workflows."""

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.orm.exc import StaleDataError

from app.ai import tools as ai_tools
from app.models import (
    AuditLog,
    InventoryBalance,
    ProductVariant,
    StockLocation,
    StockMovement,
    Store,
    User,
    UserStoreAccess,
)
from app.services.stores import ensure_default_store

API = "/api/v1"
D = Decimal


def h(headers, store_id):
    return {**headers, "X-Store-Id": str(store_id)}


@pytest.fixture
def two_stores(client, admin_h, manager_h, retail, db):
    """MAIN (id 1, one location) and store B2 with a second location; the manager may use both stores, the cashier
    only MAIN; a second cashier only B2."""
    main = db.scalar(select(Store).where(Store.code == "MAIN"))
    r = client.post(f"{API}/stores", headers=admin_h, json={"code": "B2", "name": "Branch Two", "invoice_prefix": "BTW",
                                                            "state_code": "KA"})
    assert r.status_code == 201, r.text
    b2 = r.json()
    back = client.post(f"{API}/stores/{b2['id']}/locations", headers=admin_h,
                       json={"code": "B2-BACK", "name": "Backroom", "type": "backroom"}).json()
    mgr = db.scalar(select(User).where(User.username == "manager"))
    assert client.patch(f"{API}/users/{mgr.id}", headers=admin_h,
                        json={"store_ids": [main.id, b2["id"]]}).status_code == 200
    r = client.post(f"{API}/users", headers=admin_h, json={"username": "cashier2", "full_name": "Cashier Two",
                                                            "password": "password123", "role": "cashier",
                                                            "store_ids": [b2["id"]]})
    assert r.status_code == 201, r.text
    return {"main": main.id, "main_loc": main.locations[0].id, "b2": b2["id"],
            "b2_floor": b2["locations"][0]["id"], "b2_back": back["id"], "variants": retail["variants"],
            "suppliers": retail["suppliers"]}


def _stock_in(client, headers, variant_id, qty, location_id=None, cost="500"):
    body = {"variant_id": variant_id, "quantity": str(qty), "unit_cost": cost}
    if location_id is not None:
        body["location_id"] = location_id
    return client.post(f"{API}/inventory/stock-in", headers=headers, json=body)


def _checkout(client, headers, variant_id, qty=1):
    return client.post(f"{API}/pos/checkout", headers=headers, json={
        "lines": [{"variant_id": variant_id, "quantity": str(qty)}],
        "payments": [{"method": "cash", "amount": "100000"}], "idempotency_key": uuid.uuid4().hex})


def _balance(db, variant_id, location_id) -> D:
    db.expire_all()
    return D(db.scalar(select(InventoryBalance.quantity).where(InventoryBalance.variant_id == variant_id,
                                                               InventoryBalance.location_id == location_id)) or 0)


def _totals_consistent(db) -> bool:
    db.expire_all()
    return not db.scalar(select(func.count()).select_from(ProductVariant).where(
        ProductVariant.stock_qty != select(func.coalesce(func.sum(InventoryBalance.quantity), 0))
        .where(InventoryBalance.variant_id == ProductVariant.id).correlate(ProductVariant).scalar_subquery()))


# ---------------------------------------------------------------- default store


def test_default_store_is_created_once_with_one_sales_and_receiving_location(db):
    first = ensure_default_store(db)
    again = ensure_default_store(db)
    assert first.id == again.id and first.code == "MAIN"
    locs = db.scalars(select(StockLocation).where(StockLocation.store_id == first.id)).all()
    usable = [loc for loc in locs if not loc.is_system]
    assert len(usable) == 1 and usable[0].is_sales_location and usable[0].is_receiving_location
    # plus exactly one In-transit system location (multi-store Phase 2), which neither sells nor receives
    transit = [loc for loc in locs if loc.is_system]
    assert len(transit) == 1 and transit[0].type == "transit"
    assert not transit[0].is_sales_location and not transit[0].is_receiving_location
    assert db.scalar(select(func.count()).select_from(Store)) == 1


def test_single_store_workflows_need_no_store_or_location(client, manager_h, cashier_h, retail, db):
    v = retail["variants"][0]["id"]
    assert _stock_in(client, manager_h, v, 5).status_code == 200
    assert _checkout(client, cashier_h, v, 2).status_code == 201
    main_loc = db.scalar(select(StockLocation.id).where(StockLocation.code == "MAIN-STOCK"))
    assert _balance(db, v, main_loc) == 3 and _totals_consistent(db)
    moves = db.scalars(select(StockMovement).where(StockMovement.variant_id == v)).all()
    assert {m.location_id for m in moves} == {main_loc}


# ---------------------------------------------------------------- stores and locations API


def test_only_admins_create_and_edit_stores(client, admin_h, manager_h):
    assert client.post(f"{API}/stores", headers=manager_h, json={"code": "X1", "name": "X"}).status_code == 403
    assert client.post(f"{API}/stores", headers=admin_h, json={"code": "X1", "name": "X"}).status_code == 201
    r = client.post(f"{API}/stores", headers=admin_h, json={"code": "x1", "name": "Dup"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "duplicate_code"
    assert client.patch(f"{API}/stores/1", headers=manager_h, json={"name": "Y"}).status_code == 403


def test_users_list_only_their_stores(client, two_stores, admin_h, manager_h, cashier_h, login):
    codes = lambda hd: [s["code"] for s in client.get(f"{API}/stores", headers=hd).json()]  # noqa: E731
    assert codes(admin_h) == ["MAIN", "B2"] and codes(manager_h) == ["MAIN", "B2"]
    assert codes(cashier_h) == ["MAIN"] and codes(login("cashier2")) == ["B2"]


def test_location_codes_are_unique_per_store_and_roles_move(client, two_stores, admin_h, manager_h, db):
    b2 = two_stores["b2"]
    r = client.post(f"{API}/stores/{b2}/locations", headers=manager_h, json={"code": "b2-back", "name": "Dup"})
    assert r.status_code == 409
    # the same code in another store is fine
    assert client.post(f"{API}/stores/{two_stores['main']}/locations", headers=manager_h,
                       json={"code": "B2-BACK", "name": "Other"}).status_code == 201
    # moving the sales role takes it from the previous location; removing it directly is refused
    r = client.patch(f"{API}/locations/{two_stores['b2_back']}", headers=manager_h, json={"is_sales_location": True})
    assert r.status_code == 200 and r.json()["is_sales_location"] is True
    db.expire_all()
    assert db.get(StockLocation, two_stores["b2_floor"]).is_sales_location is False
    r = client.patch(f"{API}/locations/{two_stores['b2_back']}", headers=manager_h, json={"is_sales_location": False})
    assert r.json()["detail"]["code"] == "location_role_required"


def test_cashiers_and_other_stores_managers_cannot_manage_locations(client, two_stores, cashier_h, login, admin_h):
    assert client.post(f"{API}/stores/{two_stores['main']}/locations", headers=cashier_h,
                       json={"code": "Z1", "name": "Z"}).status_code == 403
    r = client.post(f"{API}/users", headers=admin_h, json={"username": "mgr2", "full_name": "M2",
                                                            "password": "password123", "role": "manager",
                                                            "store_ids": [two_stores["b2"]]})
    assert r.status_code == 201
    m2 = login("mgr2")
    assert client.post(f"{API}/stores/{two_stores['main']}/locations", headers=m2,
                       json={"code": "Z1", "name": "Z"}).status_code == 404  # another store reads as not found
    assert client.post(f"{API}/stores/{two_stores['b2']}/locations", headers=m2,
                       json={"code": "Z1", "name": "Z"}).status_code == 201


def test_locations_and_stores_holding_stock_cannot_be_deactivated(client, two_stores, admin_h, manager_h):
    v, back = two_stores["variants"][0]["id"], two_stores["b2_back"]
    assert _stock_in(client, h(manager_h, two_stores["b2"]), v, 3, back).status_code == 200
    r = client.patch(f"{API}/locations/{back}", headers=manager_h, json={"is_active": False})
    assert r.json()["detail"]["code"] == "location_has_stock"
    r = client.patch(f"{API}/locations/{two_stores['b2_floor']}", headers=manager_h, json={"is_active": False})
    assert r.json()["detail"]["code"] == "location_role_required"
    r = client.patch(f"{API}/stores/{two_stores['b2']}", headers=admin_h, json={"is_active": False})
    assert r.json()["detail"]["code"] == "store_has_stock"


# ---------------------------------------------------------------- location-level stock


def test_manual_changes_need_a_location_when_a_store_has_several(client, two_stores, manager_h):
    hb = h(manager_h, two_stores["b2"])
    v = two_stores["variants"][0]["id"]
    r = _stock_in(client, hb, v, 5)
    assert r.status_code == 400 and r.json()["detail"]["code"] == "location_required"
    # a location of another store is refused, never silently used
    r = _stock_in(client, hb, v, 5, two_stores["main_loc"])
    assert r.json()["detail"]["code"] == "location_store_mismatch"


def test_balances_are_independent_per_location_and_never_negative(client, two_stores, manager_h, db):
    hb, v = h(manager_h, two_stores["b2"]), two_stores["variants"][0]["id"]
    floor, back = two_stores["b2_floor"], two_stores["b2_back"]
    assert _stock_in(client, hb, v, 4, floor).status_code == 200
    assert _stock_in(client, hb, v, 10, back).status_code == 200
    assert _stock_in(client, h(manager_h, two_stores["main"]), v, 7).status_code == 200
    assert (_balance(db, v, floor), _balance(db, v, back), _balance(db, v, two_stores["main_loc"])) == (4, 10, 7)
    assert db.get(ProductVariant, v).stock_qty == 21 and _totals_consistent(db)
    # 6 from the floor fails although the store holds 14: stock elsewhere does not count
    r = client.post(f"{API}/inventory/stock-out", headers=hb,
                    json={"variant_id": v, "quantity": "6", "reason": "damaged", "location_id": floor})
    assert r.status_code == 409 and "at " in r.json()["detail"]["message"]
    # a physical count adjusts one location only
    r = client.post(f"{API}/inventory/adjust", headers=hb, json={"variant_id": v, "counted_qty": "8",
                                                                 "location_id": back})
    assert r.status_code == 200
    assert (_balance(db, v, floor), _balance(db, v, back)) == (4, 8) and _totals_consistent(db)
    m = db.scalar(select(StockMovement).where(StockMovement.type == "adjustment").order_by(StockMovement.id.desc()))
    assert m.location_id == back and m.balance_after == 8 and m.quantity == -2


def test_stock_views_are_per_store_location_and_consolidated(client, two_stores, manager_h, admin_h, cashier_h):
    hb, hm, v = h(manager_h, two_stores["b2"]), h(manager_h, two_stores["main"]), two_stores["variants"][0]["id"]
    _stock_in(client, hb, v, 4, two_stores["b2_floor"])
    _stock_in(client, hb, v, 6, two_stores["b2_back"])
    _stock_in(client, hm, v, 2)
    qty = lambda hd, **p: next(x["stock_qty"] for x in client.get(f"{API}/inventory", headers=hd,  # noqa: E731
                                                                  params=p).json()["items"] if x["id"] == v)
    assert D(qty(hb)) == 10 and D(qty(hm)) == 2 and D(qty(hb, location_id=two_stores["b2_back"])) == 6
    assert client.get(f"{API}/inventory", headers=hm, params={"location_id": two_stores["b2_back"]}).status_code == 404
    bal = client.get(f"{API}/inventory/balances", headers=hb).json()["items"]
    assert {(b["location_code"], D(b["quantity"])) for b in bal if b["variant_id"] == v} == {("B2-STOCK", 4),
                                                                                            ("B2-BACK", 6)}
    cons = client.get(f"{API}/inventory/balances/consolidated", headers=admin_h).json()
    row = next(i for i in cons["items"] if i["variant_id"] == v)
    assert {k: D(x) for k, x in row["by_store"].items()} == {"MAIN": 2, "B2": 10} and D(row["total"]) == 12
    # a cashier's view of a product shows only their store's stock
    detail = client.get(f"{API}/products/{two_stores['variants'][0]['product_id']}", headers=cashier_h).json()
    assert D(next(x["stock_qty"] for x in detail["variants"] if x["id"] == v)) == 2
    # movements are those of the active store
    moves = client.get(f"{API}/inventory/movements", headers=hm, params={"variant_id": v}).json()["items"]
    assert [m["location_code"] for m in moves] == ["MAIN-STOCK"]


def test_low_stock_uses_each_stores_total(client, two_stores, manager_h, admin_h, db):
    v = two_stores["variants"][0]["id"]
    db.get(ProductVariant, v).reorder_level = D(5)
    db.commit()
    _stock_in(client, h(manager_h, two_stores["b2"]), v, 3, two_stores["b2_floor"])
    _stock_in(client, h(manager_h, two_stores["b2"]), v, 3, two_stores["b2_back"])
    _stock_in(client, h(manager_h, two_stores["main"]), v, 4)
    low = lambda hd, **p: [x["id"] for x in client.get(f"{API}/inventory/low-stock", headers=hd,  # noqa: E731
                                                       params=p).json()]
    assert v not in low(h(manager_h, two_stores["b2"]))  # 6 in B2 is not below 5
    assert v in low(h(manager_h, two_stores["main"]))  # 4 in MAIN is
    assert v not in low(admin_h, all_stores="true")  # 10 combined
    assert client.get(f"{API}/inventory/low-stock", headers=manager_h,
                      params={"all_stores": "true"}).status_code == 403


# ---------------------------------------------------------------- store access


def test_store_header_is_checked_against_access(client, two_stores, cashier_h, manager_h, admin_h, login):
    assert client.get(f"{API}/sales", headers=h(cashier_h, two_stores["b2"])).status_code == 403
    assert client.get(f"{API}/sales", headers=h(login("cashier2"), two_stores["main"])).status_code == 403
    assert client.get(f"{API}/sales", headers=h(cashier_h, 999)).status_code == 403
    # a user with several stores must say which one
    r = client.get(f"{API}/sales", headers=manager_h)
    assert r.status_code == 400 and r.json()["detail"]["code"] == "store_required"
    assert client.get(f"{API}/sales", headers=h(admin_h, two_stores["b2"])).status_code == 200


def test_user_store_assignment_rules(client, two_stores, admin_h, db):
    base = {"full_name": "U", "password": "password123"}
    r = client.post(f"{API}/users", headers=admin_h, json={**base, "username": "cash3", "role": "cashier",
                                                            "store_ids": [two_stores["main"], two_stores["b2"]]})
    assert r.json()["detail"]["code"] == "cashier_one_store"
    r = client.post(f"{API}/users", headers=admin_h, json={**base, "username": "cash3", "role": "cashier"})
    assert r.json()["detail"]["code"] == "store_required"  # two stores: no silent default
    r = client.post(f"{API}/users", headers=admin_h, json={**base, "username": "adm3", "role": "admin",
                                                            "store_ids": [two_stores["b2"]]})
    assert r.status_code == 201 and r.json()["store_ids"] == []  # administrators use every store
    mgr = db.scalar(select(User).where(User.username == "manager"))
    r = client.patch(f"{API}/users/{mgr.id}", headers=admin_h, json={"role": "cashier"})
    assert r.json()["detail"]["code"] == "cashier_one_store"
    r = client.patch(f"{API}/users/{mgr.id}", headers=admin_h, json={"role": "cashier",
                                                                      "store_ids": [two_stores["b2"]]})
    assert r.status_code == 200 and r.json()["store_ids"] == [two_stores["b2"]]


def test_profile_edit_cannot_change_store_assignment(client, two_stores, login):
    r = client.patch(f"{API}/auth/me", headers=login("cashier2"), json={"store_ids": [two_stores["main"]]})
    assert r.status_code == 422


# ---------------------------------------------------------------- POS, returns, purchases per store


def test_sales_are_made_and_seen_per_store(client, two_stores, manager_h, cashier_h, login, db):
    v = two_stores["variants"][0]["id"]
    _stock_in(client, h(manager_h, two_stores["b2"]), v, 5, two_stores["b2_floor"])
    _stock_in(client, h(manager_h, two_stores["b2"]), v, 9, two_stores["b2_back"])
    _stock_in(client, h(manager_h, two_stores["main"]), v, 2)
    c2 = login("cashier2")
    store = client.get(f"{API}/pos/store", headers=c2).json()
    assert store["store_code"] == "B2" and store["sales_location_id"] == two_stores["b2_floor"]
    r = _checkout(client, c2, v, 5)
    assert r.status_code == 201 and r.json()["invoice_no"].startswith("BTW/")
    sale = r.json()
    # only the sales location is sold from: the backroom's 9 are not available at the till
    r = _checkout(client, c2, v, 1)
    assert r.status_code == 400 and "only 0 in stock" in r.json()["detail"]["message"]
    assert (_balance(db, v, two_stores["b2_floor"]), _balance(db, v, two_stores["b2_back"])) == (0, 9)
    # MAIN's cashier cannot see or return B2's sale
    assert client.get(f"{API}/sales/{sale['id']}", headers=cashier_h).status_code == 404
    assert sale["id"] not in [s["id"] for s in client.get(f"{API}/sales", headers=cashier_h).json()["items"]]
    r = client.post(f"{API}/sales/{sale['id']}/returns", headers=h(manager_h, two_stores["main"]),
                    json={"items": [{"sale_item_id": sale["items"][0]["id"], "quantity": "1"}], "reason": "x",
                          "refund_method": "cash"})
    assert r.status_code == 404
    # returned goods go back to the location the sale was made from
    r = client.post(f"{API}/sales/{sale['id']}/returns", headers=h(manager_h, two_stores["b2"]),
                    json={"items": [{"sale_item_id": sale["items"][0]["id"], "quantity": "2"}], "reason": "x",
                          "refund_method": "cash"})
    assert r.status_code == 201
    assert _balance(db, v, two_stores["b2_floor"]) == 2 and _totals_consistent(db)


def test_purchases_and_orders_arrive_at_the_receiving_or_chosen_location(client, two_stores, manager_h, db):
    hb, v, sup = h(manager_h, two_stores["b2"]), two_stores["variants"][1]["id"], two_stores["suppliers"][0]["id"]
    r = client.post(f"{API}/purchases", headers=hb, json={"supplier_id": sup, "purchase_date": "2026-12-01",
                                                          "items": [{"variant_id": v, "quantity": "4",
                                                                     "unit_cost": "500"}]})
    assert r.status_code == 201 and r.json()["location_code"] == "B2-STOCK"
    r = client.post(f"{API}/purchases", headers=hb, json={"supplier_id": sup, "purchase_date": "2026-12-01",
                                                          "location_id": two_stores["b2_back"],
                                                          "items": [{"variant_id": v, "quantity": "3",
                                                                     "unit_cost": "500"}]})
    assert r.status_code == 201
    assert (_balance(db, v, two_stores["b2_floor"]), _balance(db, v, two_stores["b2_back"])) == (4, 3)
    # purchases are listed per store
    hm = h(manager_h, two_stores["main"])
    assert client.get(f"{API}/purchases", headers=hm).json()["total"] == 0
    assert client.get(f"{API}/purchases", headers=hb).json()["total"] == 2
    # a purchase order belongs to its store and receives into its location
    po = client.post(f"{API}/purchase-orders", headers=hb, json={
        "supplier_id": sup, "location_id": two_stores["b2_back"],
        "items": [{"variant_id": v, "quantity": "5", "unit_cost": "500"}]}).json()
    assert po["location_code"] == "B2-BACK"
    assert client.get(f"{API}/purchase-orders/{po['id']}", headers=hm).status_code == 404
    for step in ("submit", "approve"):
        assert client.post(f"{API}/purchase-orders/{po['id']}/{step}", headers=hb).status_code == 200
    r = client.post(f"{API}/purchase-orders/{po['id']}/receive", headers=hb, json={
        "delivery_reference": "D-1", "received_date": "2026-12-02", "lines": [{"variant_id": v, "quantity": "5"}]})
    assert r.status_code == 201, r.text
    assert _balance(db, v, two_stores["b2_back"]) == 8 and _totals_consistent(db)


# ---------------------------------------------------------------- figures per store


def test_dashboard_and_reports_are_per_store(client, two_stores, manager_h, admin_h, login):
    v = two_stores["variants"][0]["id"]
    _stock_in(client, h(manager_h, two_stores["b2"]), v, 5, two_stores["b2_floor"])
    assert _checkout(client, login("cashier2"), v, 2).status_code == 201
    bills = lambda hd, **p: client.get(f"{API}/dashboard", headers=hd, params=p).json()["today"]["bills"]  # noqa
    assert bills(h(manager_h, two_stores["b2"])) == 1 and bills(h(manager_h, two_stores["main"])) == 0
    assert bills(admin_h, all_stores="true") == 1
    assert client.get(f"{API}/dashboard", headers=manager_h, params={"all_stores": "true"}).status_code == 403
    rep = client.get(f"{API}/reports/daily-sales", headers=h(manager_h, two_stores["main"])).json()
    assert rep["totals"]["bills"] == 0
    inv = client.get(f"{API}/reports/inventory", headers=h(manager_h, two_stores["b2"])).json()
    assert D(next(r["stock_qty"] for r in inv["rows"] if r["sku"] == two_stores["variants"][0]["sku"])) == 3


def test_ai_tools_read_only_the_asking_stores_figures(client, two_stores, manager_h, db):
    v = two_stores["variants"][0]
    _stock_in(client, h(manager_h, two_stores["b2"]), v["id"], 5, two_stores["b2_floor"])
    _stock_in(client, h(manager_h, two_stores["main"]), v["id"], 2)
    for sid, expected in ((two_stores["b2"], "5"), (two_stores["main"], "2")):
        db.info["ai_store_id"] = sid
        rows = ai_tools.variant_stock(db, ai_tools.VariantQuery(query=v["sku"]))["variants"]
        assert [r["stock"] for r in rows] == [expected]
    db.info.pop("ai_store_id")


def test_replenishment_plans_are_per_store(client, two_stores, manager_h):
    hb, hm = h(manager_h, two_stores["b2"]), h(manager_h, two_stores["main"])
    pb = client.post(f"{API}/replenishment/plans", headers=hb).json()["plan"]
    pm = client.post(f"{API}/replenishment/plans", headers=hm).json()["plan"]
    assert pb["store_id"] == two_stores["b2"] and pm["store_id"] == two_stores["main"] and pb["id"] != pm["id"]
    assert client.get(f"{API}/replenishment/plans/{pb['id']}", headers=hm).status_code == 404
    assert [p["id"] for p in client.get(f"{API}/replenishment/plans", headers=hb).json()["items"]] == [pb["id"]]


def test_settings_keep_working_and_edit_the_first_store(client, admin_h, db):
    s = client.get(f"{API}/settings", headers=admin_h).json()
    r = client.put(f"{API}/settings", headers=admin_h, json={**s, "store_name": "Renamed", "invoice_prefix": "RN"})
    assert r.status_code == 200 and r.json()["store_name"] == "Renamed"
    db.expire_all()
    main = db.scalar(select(Store).where(Store.code == "MAIN"))
    assert (main.name, main.invoice_prefix) == ("Renamed", "RN")


# ---------------------------------------------------------------- concurrency


def test_concurrent_balance_updates_conflict_instead_of_overwriting(engine, client, manager_h, retail, db):
    v = retail["variants"][0]["id"]
    _stock_in(client, manager_h, v, 5)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    with Session() as a, Session() as b:
        ba = a.scalar(select(InventoryBalance).where(InventoryBalance.variant_id == v))
        bb = b.scalar(select(InventoryBalance).where(InventoryBalance.variant_id == v))
        ba.quantity = D(4)
        a.commit()
        bb.quantity = D(3)
        with pytest.raises(StaleDataError):
            b.commit()
    assert _balance(db, v, ba.location_id) == 4


# --- Store assignment edits: no duplicate session identities (SAWarning regression) ---

SAWARNING_AS_ERROR = pytest.mark.filterwarnings("error::sqlalchemy.exc.SAWarning")


def _access_rows(db, user_id):
    db.expire_all()
    return sorted(db.scalars(select(UserStoreAccess.store_id).where(UserStoreAccess.user_id == user_id)))


def _last_user_audit(db, user_id):
    return db.scalars(select(AuditLog).where(AuditLog.entity == "user", AuditLog.entity_id == user_id)
                      .order_by(AuditLog.id.desc())).first()


@SAWARNING_AS_ERROR
def test_store_assignment_edits_keep_one_row_per_store_without_session_conflicts(client, admin_h, db, two_stores):
    m, b = two_stores["main"], two_stores["b2"]  # the fixture already moved the manager from {MAIN} to {MAIN, B2}
    mgr = db.scalar(select(User).where(User.username == "manager"))
    assert _access_rows(db, mgr.id) == [m, b]
    for ids, expected in (([b], [b]), ([b, m, b], [m, b]), ([m], [m]), ([b, m], [m, b])):
        r = client.patch(f"{API}/users/{mgr.id}", headers=admin_h, json={"store_ids": ids})
        assert r.status_code == 200, r.text
        assert r.json()["store_ids"] == expected  # sorted by store id
        assert _access_rows(db, mgr.id) == expected  # exactly one row per store, no duplicates
        assert _last_user_audit(db, mgr.id).details["store_ids"] == expected
    assert db.scalar(select(func.count()).select_from(UserStoreAccess).where(UserStoreAccess.user_id == mgr.id)) == 2


@SAWARNING_AS_ERROR
def test_unchanged_store_list_writes_nothing(client, admin_h, db, two_stores):
    m, b = two_stores["main"], two_stores["b2"]
    mgr = db.scalar(select(User).where(User.username == "manager"))
    r = client.patch(f"{API}/users/{mgr.id}", headers=admin_h, json={"store_ids": [b, m]})  # same stores, other order
    assert r.status_code == 200 and r.json()["store_ids"] == [m, b]
    assert "store_ids" not in _last_user_audit(db, mgr.id).details
    assert _access_rows(db, mgr.id) == [m, b]


@SAWARNING_AS_ERROR
def test_role_changes_clear_and_restore_store_rows(client, admin_h, db, two_stores):
    m, b = two_stores["main"], two_stores["b2"]
    mgr = db.scalar(select(User).where(User.username == "manager"))
    r = client.patch(f"{API}/users/{mgr.id}", headers=admin_h, json={"role": "admin"})
    assert r.status_code == 200 and r.json()["store_ids"] == []
    assert _access_rows(db, mgr.id) == []
    assert _last_user_audit(db, mgr.id).details == {"role": "admin", "store_ids": [], "password_reset": False}
    r = client.patch(f"{API}/users/{mgr.id}", headers=admin_h, json={"role": "manager"})  # two stores: must choose
    assert r.status_code == 400 and r.json()["detail"]["code"] == "store_required"
    r = client.patch(f"{API}/users/{mgr.id}", headers=admin_h, json={"role": "manager", "store_ids": [b, m]})
    assert r.status_code == 200 and r.json()["store_ids"] == [m, b]
    r = client.patch(f"{API}/users/{mgr.id}", headers=admin_h, json={"role": "cashier", "store_ids": [m]})
    assert r.status_code == 200 and r.json()["store_ids"] == [m]
    r = client.patch(f"{API}/users/{mgr.id}", headers=admin_h, json={"role": "manager"})  # keeps its one store
    assert r.status_code == 200 and r.json()["store_ids"] == [m]
    assert "store_ids" not in _last_user_audit(db, mgr.id).details
    assert _access_rows(db, mgr.id) == [m]
