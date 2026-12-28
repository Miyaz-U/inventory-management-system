"""Multi-store Phase 3: transfer suggestions in the replenishment plan.

Hand-calculated scenarios run on in-memory histories (tests/rp_builder.py) through the production calculation; the
API tests use real stores, with each store's history replaced by a built one, so every figure is known exactly.

Decisions under test: (A) managers see transferable quantities, not another store's full figures; administrators see
everything · (B) the purchase quantity never changes · (C) approved, not yet dispatched transfers are incoming for the
receiving store and reserved at the sending store · (D) arrival = today + transfer_days (2, an assumption) · (E) at
most one transfer per recommendation."""

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from app.models import AuditLog, StockLocation, StockTransfer, StockTransferItem, Store
from app.schemas.replenishment import ReplenishmentConfig
from app.services import replenishment as svc
from app.services.queries import as_utc, today_local
from tests.rp_builder import Builder, context, midnight
from tests.test_stores import h
from tests.test_transfers import _stock_in

API = "/api/v1"
D = Decimal
CFG = ReplenishmentConfig()


def built(store_id: int, vid: int, rate, end_stock, d0, n=120) -> Builder:
    """`rate` a day for n days before d0 at one store, ending with `end_stock` on hand (no supplier: the default
    14-day lead time applies)."""
    b = Builder(store_id=store_id).variant(vid)
    start = d0 - timedelta(days=n)
    b.stock(vid, start - timedelta(days=1), n * rate + D(str(end_stock)), hour=6)
    b.daily(vid, start, n, rate)
    return b


# ---------------------------------------------------------------- calculation (hand-calculated)

T0 = today_local() - timedelta(days=400)  # any fixed past day; neutral seasonality (under 12 months of history)


def test_spare_hand_calculation():
    """Donor: 2 a day, 300 on hand. r = 2, t = 1, SI = 1 → look-ahead 60 days × 2 = 120; safety 7 × 2 = 14.
    spare = min(available 300, 300 + 0 − 120 − 14 = 166) = 166."""
    sp = svc._spare(context(built(2, 1, 2, 300, T0).build(), midnight(T0)), 1)
    assert sp["spare"] == D(166)
    d = sp["details"]
    assert (d["on_hand"], d["available"], d["incoming"]) == (D(300), D(300), D(0))
    assert (d["lookahead_demand"], d["lookahead_days"], d["safety_stock"]) == (D(120), 60, D(14))


def test_spare_is_whole_units_never_negative_and_needs_a_forecast():
    # 140 on hand: 140 − 134 = 6 · 130: 130 − 134 < 0 → 0 · 3 units a day and 150.5 on hand: 150.5 − 180 − 21 → 0
    assert svc._spare(context(built(2, 1, 2, 140, T0).build(), midnight(T0)), 1)["spare"] == D(6)
    assert svc._spare(context(built(2, 1, 2, 130, T0).build(), midnight(T0)), 1)["spare"] == D(0)
    b = built(2, 1, 2, "134.6", T0)  # 0.6 spare → 0 whole units
    assert svc._spare(context(b.build(), midnight(T0)), 1)["spare"] == D(0)
    # No sales history → no forecast → never a source, however much stock it holds.
    nothing = Builder(store_id=2).variant(1).stock(1, T0 - timedelta(days=5), 500)
    assert svc._spare(context(nothing.build(), midnight(T0)), 1) is None


def test_approved_transfer_in_counts_as_incoming_and_reduces_the_requirement_by_its_quantity():
    """Decision C, receiving store (id 1). 10 a day, 100 on hand. Approved before T, not dispatched: +30 incoming,
    required − 30 exactly. Approved after T, dispatched or cancelled before T: not counted."""
    def figures(**tr):
        b = built(1, 1, 10, 100, T0)
        if tr:
            b.transfer(1, 2, 1, {1: 30}, **tr)
        return svc.analyse_variant(context(b.build(), midnight(T0)), 1)["figures"]

    base = figures()
    approved = figures(approved=midnight(T0 - timedelta(days=1)))
    assert approved["transfer_in"] == D(30) and approved["incoming"] == base["incoming"] + 30
    assert base["required_qty"] - approved["required_qty"] == 30
    for late in ({"approved": midnight(T0 + timedelta(days=1))},
                 {"approved": midnight(T0 - timedelta(days=2)), "dispatched": midnight(T0 - timedelta(days=1))},
                 {"approved": midnight(T0 - timedelta(days=2)), "cancelled": midnight(T0 - timedelta(days=1))}):
        f = figures(**late)
        assert f["transfer_in"] == 0 and f["required_qty"] == base["required_qty"], late


def test_approved_transfer_out_is_reserved_at_the_sending_store():
    """Decision C, sending store (id 2): 30 reserved. Available 300 − 30 = 270 → spare min(270, 270 − 134) = 136.
    The store's own requirement sees 270 available; dead stock still counts the 300 on the shelf."""
    b = built(2, 1, 2, 300, T0).transfer(1, 2, 1, {1: 30}, approved=midnight(T0 - timedelta(days=1)))
    ctx = context(b.build(), midnight(T0))
    assert svc._spare(ctx, 1)["spare"] == D(136)
    r = svc.analyse_variant(ctx, 1)
    assert (r["figures"]["on_hand"], r["figures"]["reserved_out"], r["figures"]["available"]) == (D(300), D(30), D(270))
    assert r["indicators"]["dead_stock"]["stock"] == D(300)
    # The same transfer, viewed by a third store: neither incoming nor reserved.
    other = built(3, 1, 2, 300, T0).transfer(1, 2, 1, {1: 30}, approved=midnight(T0 - timedelta(days=1)))
    assert svc._spare(context(other.build(), midnight(T0)), 1)["spare"] == D(166)


def test_stock_out_counts_an_approved_transfer_from_its_assumed_arrival():
    """10 a day from 25 on hand: 15, 5, then short on day 2 without the transfer. 30 approved, arriving after the
    assumed 2 days (day 2): 5 + 30 − 10 = 25 at the end of day 2, then 15, 5, short on day 5."""
    def so(transfer):
        b = built(1, 1, 10, 25, T0)
        if transfer:
            b.transfer(1, 2, 1, {1: 30}, approved=midnight(T0 - timedelta(days=1)))
        return svc.analyse_variant(context(b.build(), midnight(T0)), 1)["stock_out"]["stock_out_date"]
    assert so(False) == T0 + timedelta(days=2)
    assert so(True) == T0 + timedelta(days=5)


# ---------------------------------------------------------------- options for a plan line (real stores)


@pytest.fixture
def stores(client, admin_h, db):
    """MAIN (the plan's store) and two more stores, created in name order Alpha, Beta."""
    out = {}
    for code, name in (("ALP", "Alpha Store"), ("BET", "Beta Store")):
        r = client.post(f"{API}/stores", headers=admin_h, json={"code": code, "name": name, "invoice_prefix": code})
        assert r.status_code == 201, r.text
        out[code] = db.get(Store, r.json()["id"])
    out["MAIN"] = db.scalar(select(Store).where(Store.code == "MAIN"))
    return out


def _options(db, stores, need_end=100, donors=(("ALP", 2, 300),), cfg=CFG, vid=1):
    d0 = T0
    main = svc.Context(built(stores["MAIN"].id, vid, 10, need_end, d0).build(), cfg, midnight(d0), {})
    rec = svc.analyse_variant(main, vid)
    dctx = [(stores[c], svc.Context(built(stores[c].id, vid, rate, end, d0).build(), cfg, midnight(d0), {}))
            for c, rate, end in donors]
    return rec, svc.transfer_options(db, main, rec, dctx)


def test_options_never_change_the_purchase_quantity_and_split_the_rest(db, stores):
    """Need: 10 a day, 100 on hand, default lead 14 → 28-day window: 280 + 70 − 100 = 250. Alpha can spare 166:
    move 166 and buy the remaining 84; the purchase line itself stays 250 (decision B)."""
    rec, t = _options(db, stores)
    assert rec["figures"]["recommended_qty"] == D(250)
    o = t["options"][0]
    assert (o["store_code"], o["transferable_qty"], o["suggested_qty"]) == ("ALP", D(166), D(166))
    assert (o["covers_need"], o["purchase_remaining_qty"]) == (False, D(84))
    assert t["purchase_qty"] == D(250) and rec["figures"]["recommended_qty"] == D(250)


def test_ranking_covers_first_then_most_spare_then_name(db, stores):
    """Need 250. Alpha spares 166 (300 on hand); Beta, 2 a day with 500: min(500, 500 − 134) = 366 ≥ 250, covers.
    Covering beats a larger partial; between equal stores the name decides."""
    _, t = _options(db, stores, donors=(("ALP", 2, 300), ("BET", 2, 500)))
    assert [(o["store_code"], o["suggested_qty"], o["covers_need"]) for o in t["options"]] == [
        ("BET", D(250), True), ("ALP", D(166), False)]
    _, t = _options(db, stores, donors=(("BET", 2, 300), ("ALP", 2, 300)))
    assert [o["store_code"] for o in t["options"]] == ["ALP", "BET"]
    # A store with nothing to spare is not offered.
    _, t = _options(db, stores, donors=(("ALP", 2, 130),))
    assert t["options"] == []


def test_transfer_days_setting_changes_arrival_and_feasibility(db, stores):
    """Arrival = today + transfer_days, labelled as an assumption. The line's required arrival (25 on hand at 10 a
    day: stock-out on day 2, needed by then) is met with 2 days, not with 5."""
    _, t = _options(db, stores, need_end=25)
    assert t["required_arrival"] == T0 + timedelta(days=2)
    assert (t["transfer_days"], t["arrival_date"]) == (2, T0 + timedelta(days=2))
    assert "assum" in t["arrival_basis"] and t["options"][0]["can_meet_date"] is True
    _, t = _options(db, stores, need_end=25, cfg=CFG.model_copy(update={"transfer_days": 5}))
    assert (t["transfer_days"], t["arrival_date"]) == (5, T0 + timedelta(days=5))
    assert t["options"][0]["can_meet_date"] is False


def test_source_location_defaults_to_the_largest_balance(client, admin_h, db, stores, retail):
    vid = retail["variants"][0]["id"]
    alp = stores["ALP"]
    back = client.post(f"{API}/stores/{alp.id}/locations", headers=admin_h,
                       json={"code": "ALP-BACK", "name": "Backroom", "type": "backroom"}).json()
    floor = db.scalar(select(StockLocation).where(StockLocation.code == "ALP-STOCK"))
    assert _stock_in(client, h(admin_h, alp.id), vid, 3, floor.id).status_code == 200
    assert _stock_in(client, h(admin_h, alp.id), vid, 7, back["id"]).status_code == 200
    _, t = _options(db, stores, vid=vid)
    o = t["options"][0]
    assert {x["code"] for x in o["source_locations"]} == {"ALP-STOCK", "ALP-BACK"}  # never the transit location
    assert o["default_location_id"] == back["id"]
    assert o["details"]["location_balances"] == {"ALP-STOCK": D(3), "ALP-BACK": D(7)}


# ---------------------------------------------------------------- API: plan, visibility, draft transfer


@pytest.fixture
def scenario(client, admin_h, login, db, stores, retail, monkeypatch):
    """The plan's store (MAIN) needs variant v (10 a day, 100 on hand → 250); Alpha can spare 166. Each store's
    history is a built one ending today, so the plan has exactly one line with one transfer option."""
    vid = retail["variants"][0]["id"]
    d0 = today_local()
    by_store = {stores["MAIN"].id: built(stores["MAIN"].id, vid, 10, 100, d0),
                stores["ALP"].id: built(stores["ALP"].id, vid, 2, 300, d0),
                stores["BET"].id: Builder(store_id=stores["BET"].id).variant(vid)}  # no history: not a source

    def load(db_, store=None):
        hist = by_store[(store or stores["MAIN"]).id].build()
        return hist

    monkeypatch.setattr(svc, "load_history", load)
    monkeypatch.setattr(svc, "ensure_rows", lambda db_, hist, cfg: {})
    monkeypatch.setattr(svc, "read_rows", lambda db_, hist, cfg: {})
    r = client.post(f"{API}/users", headers=admin_h, json={"username": "alpmgr", "full_name": "Alpha Manager",
                                                            "password": "password123", "role": "manager",
                                                            "store_ids": [stores["ALP"].id]})
    assert r.status_code == 201, r.text
    alp_floor = db.scalar(select(StockLocation).where(StockLocation.code == "ALP-STOCK"))
    assert _stock_in(client, h(admin_h, stores["ALP"].id), vid, 200, alp_floor.id).status_code == 200
    return {"vid": vid, "by_store": by_store, "alp_floor": alp_floor.id, "m": login("manager"), "admin": admin_h,
            "alpmgr": h(login("alpmgr"), stores["ALP"].id), "stores": stores}


def _plan(client, headers):
    r = client.post(f"{API}/replenishment/plans", headers=headers)
    assert r.status_code in (200, 201), r.text
    return r.json()["plan"]


def test_plan_line_carries_options_managers_without_the_other_stores_figures(client, scenario):
    s = scenario
    rec = _plan(client, s["m"])["recommendations"][0]
    assert D(rec["recommended_qty"]) == 250 and rec["transfer"] is None
    tr = rec["data"]["transfers"]
    assert tr["transfer_days"] == 2 and tr["purchase_qty"] == "250"
    (o,) = tr["options"]
    assert (o["store_code"], o["transferable_qty"], o["suggested_qty"], o["purchase_remaining_qty"]) == (
        "ALP", "166", "166", "84")
    assert "details" not in o  # decision A: no on hand, demand or balances of another store for managers
    admin = client.get(f"{API}/replenishment/plans/{rec['plan_id']}",
                       headers=h(s["admin"], s["stores"]["MAIN"].id)).json()
    d = admin["recommendations"][0]["data"]["transfers"]["options"][0]["details"]
    assert (d["on_hand"], d["lookahead_demand"], d["safety_stock"]) == ("300", "120", "14")
    # Reopened by the manager: still stripped.
    again = client.get(f"{API}/replenishment/plans/{rec['plan_id']}", headers=s["m"]).json()
    assert "details" not in again["recommendations"][0]["data"]["transfers"]["options"][0]


def test_single_store_plans_have_no_transfer_options(client, db, manager_h, retail, monkeypatch):
    vid = retail["variants"][0]["id"]
    main = db.scalar(select(Store).where(Store.code == "MAIN"))
    monkeypatch.setattr(svc, "load_history", lambda db_, store=None: built(main.id, vid, 10, 100, today_local()).build())
    monkeypatch.setattr(svc, "ensure_rows", lambda db_, hist, cfg: {})
    rec = _plan(client, manager_h)["recommendations"][0]
    assert rec["data"]["transfers"] is None and D(rec["recommended_qty"]) == 250


def test_create_draft_transfer_from_a_line(client, db, scenario):
    s = scenario
    rec = _plan(client, s["m"])["recommendations"][0]
    r = client.post(f"{API}/replenishment/recommendations/{rec['id']}/transfer", headers=s["m"],
                    json={"from_location_id": s["alp_floor"]})
    assert r.status_code == 201, r.text
    out = r.json()
    t = db.get(StockTransfer, out["transfer"]["id"])
    main_recv = db.scalar(select(StockLocation).where(StockLocation.code == "MAIN-STOCK"))
    assert t.status == "draft" and t.from_location_id == s["alp_floor"] and t.to_location_id == main_recv.id
    (item,) = t.items
    assert (item.variant_id, item.quantity, item.recommendation_id) == (s["vid"], D(166), rec["id"])
    assert out["recommendation"]["transfer"]["number"] == t.number
    assert D(out["recommendation"]["recommended_qty"]) == 250  # decision B: the purchase line is unchanged
    assert out["recommendation"]["status"] == "open"
    log = db.scalar(select(AuditLog).where(AuditLog.action == "create_transfer").order_by(AuditLog.id.desc()))
    assert log.entity == "replenishment_recommendation" and log.entity_id == rec["id"]
    assert log.details["quantity"] == "166" and log.details["from_store"] == "ALP"
    # The plan shows the transfer on reopening.
    plan = client.get(f"{API}/replenishment/plans/{rec['plan_id']}", headers=s["m"]).json()
    assert plan["recommendations"][0]["transfer"]["status"] == "draft"
    # No stock moved: transfers move stock only at dispatch, after the source store approves.
    assert sum(i.quantity for i in t.items) == D(166) and t.dispatched_at is None


def test_duplicate_and_invalid_requests_are_refused(client, db, scenario):
    s = scenario
    rec = _plan(client, s["m"])["recommendations"][0]
    url = f"{API}/replenishment/recommendations/{rec['id']}/transfer"
    main_recv = db.scalar(select(StockLocation).where(StockLocation.code == "MAIN-STOCK"))
    alp_transit = db.scalar(select(StockLocation).where(StockLocation.store_id == s["stores"]["ALP"].id,
                                                        StockLocation.type == "transit"))
    bet_floor = db.scalar(select(StockLocation).where(StockLocation.code == "BET-STOCK"))
    cases = [({"from_location_id": main_recv.id}, "not_a_transfer_option"),  # its own store
             ({"from_location_id": bet_floor.id}, "not_a_transfer_option"),  # no forecast: not offered
             ({"from_location_id": alp_transit.id}, "location_not_offered"),
             ({"from_location_id": s["alp_floor"], "quantity": "167"}, "above_transferable"),
             ({"from_location_id": 99999}, None)]
    for body, code in cases:
        r = client.post(url, headers=s["m"], json=body)
        assert r.status_code in (400, 404, 409), (body, r.text)
        if code:
            assert r.json()["detail"]["code"] == code, (body, r.text)
    assert client.post(url, headers=s["m"], json={"from_location_id": s["alp_floor"], "quantity": "40"}).status_code == 201
    again = client.post(url, headers=s["m"], json={"from_location_id": s["alp_floor"]})
    assert again.status_code == 409 and again.json()["detail"]["code"] == "transfer_exists"
    assert db.scalar(select(func.count()).select_from(StockTransferItem)
                     .where(StockTransferItem.recommendation_id == rec["id"])) == 1


def test_concurrent_requests_create_one_transfer(client, db, scenario, engine, monkeypatch):
    """Decision E: two requests that both passed the "already created?" check before either committed. The unique
    index on the recommendation refuses the second; it gets the same transfer_exists answer and nothing is left."""
    from app.core.errors import Conflict
    from app.models import User
    s = scenario
    rec = _plan(client, s["m"])["recommendations"][0]
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with Session() as a, Session() as b:
        ua, ub = (x.scalar(select(User).where(User.username == "manager")) for x in (a, b))
        svc.create_transfer(a, rec["id"], ua, s["alp_floor"])
        a.commit()
        monkeypatch.setattr(svc, "transfer_for", lambda db_, ids: {})  # b checked before a committed
        with pytest.raises(Conflict) as e:
            svc.create_transfer(b, rec["id"], ub, s["alp_floor"])
        assert e.value.code == "transfer_exists"
        b.rollback()
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(StockTransfer)) == 1
    assert db.scalar(select(func.count()).select_from(StockTransferItem)
                     .where(StockTransferItem.recommendation_id == rec["id"])) == 1


def test_a_store_manager_without_the_plans_store_cannot_use_it(client, scenario):
    s = scenario
    rec = _plan(client, s["m"])["recommendations"][0]
    r = client.post(f"{API}/replenishment/recommendations/{rec['id']}/transfer", headers=s["alpmgr"],
                    json={"from_location_id": s["alp_floor"]})
    assert r.status_code in (403, 404), r.text


def test_dismissed_line_cannot_get_a_transfer(client, scenario):
    s = scenario
    rec = _plan(client, s["m"])["recommendations"][0]
    assert client.post(f"{API}/replenishment/recommendations/{rec['id']}/dismiss", headers=s["m"],
                       json={"reason": "not needed"}).status_code == 200
    r = client.post(f"{API}/replenishment/recommendations/{rec['id']}/transfer", headers=s["m"],
                    json={"from_location_id": s["alp_floor"]})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "invalid_status"


def test_approving_the_transfer_reserves_and_counts_it_and_marks_the_plan_out_of_date(client, db, scenario):
    """After the source store approves: MAIN counts 166 incoming (needs 84 more), Alpha has 166 reserved; the saved
    plan says it is out of date."""
    s = scenario
    rec = _plan(client, s["m"])["recommendations"][0]
    tid = client.post(f"{API}/replenishment/recommendations/{rec['id']}/transfer", headers=s["m"],
                      json={"from_location_id": s["alp_floor"]}).json()["transfer"]["id"]
    for step in ("submit", "approve"):
        r = client.post(f"{API}/transfers/{tid}/{step}", headers=h(s["admin"], s["stores"]["ALP"].id))
        assert r.status_code == 200, r.text
    t = db.get(StockTransfer, tid)
    db.refresh(t)
    main, alp = s["stores"]["MAIN"].id, s["stores"]["ALP"].id
    for sid in (main, alp):
        s["by_store"][sid].transfer(tid, alp, main, {s["vid"]: 166}, approved=as_utc(t.approved_at))
    plan = client.get(f"{API}/replenishment/plans/{rec['plan_id']}", headers=s["m"]).json()
    assert plan["out_of_date"] is True and "transfers" in [c["kind"] for c in plan["changes_since"]]
    new = _plan(client, s["m"])["recommendations"][0]
    f = new["data"]["figures"]
    assert (D(f["transfer_in"]), D(f["incoming"]), D(new["recommended_qty"])) == (166, 166, 84)
    # Alpha: 300 − 166 reserved = 134 available → min(134, 134 − 134) = 0 spare: no longer offered.
    assert new["data"]["transfers"]["options"] == []


def test_ai_tool_lists_transfer_options_without_the_other_stores_figures(client, db, scenario):
    from app.ai import replenishment_tools as rt
    from app.ai.replenishment_tools import PickPriority
    s = scenario
    db.info["ai_store_id"] = s["stores"]["MAIN"].id
    out = rt.replenishment_recommendations(db, PickPriority())
    (item,) = out["recommendations"]
    (o,) = item["transfer_options"]
    assert (o["store"], o["transferable_qty"], o["suggested_qty"], o["purchase_remaining_qty"]) == (
        "Alpha Store", "166", "166", "84")
    assert set(o) == {"store", "transferable_qty", "suggested_qty", "purchase_remaining_qty", "arrival_date",
                      "required_arrival", "can_meet_date", "arrival_basis"}
    assert item["recommended_qty"] == "250"
    assert f"{item['sku']}=84" in out["_order_quantities_by_sku"]
    assert db.scalar(select(func.count()).select_from(StockTransfer)) == 0  # read-only


# ---------------------------------------------------------------- live donor and location checks at creation
# The plan saved Alpha's spare as 166 (2 a day, 300 on hand: min(300, 300 − 120 − 14)). Creating a draft recalculates
# it from Alpha's current data, and the chosen location must physically hold the quantity (ALP-STOCK holds 200).


def _line(client, s):
    rec = _plan(client, s["m"])["recommendations"][0]
    assert rec["data"]["transfers"]["options"][0]["transferable_qty"] == "166"
    return rec, f"{API}/replenishment/recommendations/{rec['id']}/transfer"


def _alpha(s, end_stock, transfer_out=None):
    """Replace Alpha's current history: same 2 a day, ending with `end_stock` on hand (optionally an approved,
    undispatched transfer out)."""
    alp, bet = s["stores"]["ALP"].id, s["stores"]["BET"].id
    b = built(alp, s["vid"], 2, end_stock, today_local())
    if transfer_out:
        b.transfer(999, alp, bet, {s["vid"]: transfer_out}, approved=midnight(today_local() - timedelta(days=1)))
    s["by_store"][alp] = b


def _no_transfer_written(db, rec_id):
    assert db.scalar(select(func.count()).select_from(StockTransfer)) == 0
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "create_transfer",
                                                                      AuditLog.entity_id == rec_id)) == 0


def _created(client, db, s, rec, r, qty):
    """The draft exists for `qty`, is linked to the line, and the purchase line still says 250."""
    assert r.status_code == 201, r.text
    t = db.get(StockTransfer, r.json()["transfer"]["id"])
    (item,) = t.items
    assert (item.variant_id, item.quantity, item.recommendation_id) == (s["vid"], D(qty), rec["id"])
    assert D(r.json()["recommendation"]["recommended_qty"]) == 250  # the purchase quantity is unchanged
    assert r.json()["recommendation"]["transfer"]["number"] == t.number
    return t


def _audit(db, rec_id):
    return db.scalar(select(AuditLog).where(AuditLog.action == "create_transfer", AuditLog.entity_id == rec_id))


def test_donor_stock_fell_after_the_plan_limits_the_transfer_to_its_spare_now(client, db, scenario):
    """Alpha down to 150: spare now min(150, 150 − 134) = 16, not the saved 166."""
    s = scenario
    rec, url = _line(client, s)
    _alpha(s, 150)
    r = client.post(url, headers=s["m"], json={"from_location_id": s["alp_floor"], "quantity": "166"})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "above_transferable"
    assert "At most 16 can be transferred from Alpha Store now" in r.json()["detail"]["message"]
    r = client.post(url, headers=s["m"], json={"from_location_id": s["alp_floor"], "quantity": "17"})
    assert r.json()["detail"]["code"] == "above_transferable"
    _no_transfer_written(db, rec["id"])
    # Without a quantity: min(purchase 250, spare now 16) = 16.
    _created(client, db, s, rec, client.post(url, headers=s["m"], json={"from_location_id": s["alp_floor"]}), 16)
    log = _audit(db, rec["id"])
    assert (log.details["transferable_saved"], log.details["transferable_now"], log.details["quantity"],
            log.details["location_on_hand"], log.details["purchase_qty_unchanged"]) == ("166", "16", "16", "200",
                                                                                        "250.000")


def test_donor_stock_rose_after_the_plan_allows_more_than_the_saved_spare(client, admin_h, db, scenario):
    """Alpha up to 400: spare now min(400, 400 − 134) = 266, so 200 (above the saved 166) is allowed; the shelf at
    ALP-STOCK is raised to 300 so the location can hold it."""
    s = scenario
    rec, url = _line(client, s)
    _alpha(s, 400)
    assert _stock_in(client, h(admin_h, s["stores"]["ALP"].id), s["vid"], 100, s["alp_floor"]).status_code == 200
    t = _created(client, db, s, rec, client.post(url, headers=s["m"], json={"from_location_id": s["alp_floor"],
                                                                            "quantity": "200"}), 200)
    assert t.status == "draft"
    assert (_audit(db, rec["id"]).details["transferable_saved"], _audit(db, rec["id"]).details["transferable_now"]) == (
        "166", "266")


def test_default_quantity_uses_the_spare_now_capped_by_the_purchase_quantity(client, admin_h, db, scenario):
    """Spare now 266 > purchase 250: the default moves 250 (ALP-STOCK raised to 300 so it can)."""
    s = scenario
    rec, url = _line(client, s)
    _alpha(s, 400)
    assert _stock_in(client, h(admin_h, s["stores"]["ALP"].id), s["vid"], 100, s["alp_floor"]).status_code == 200
    _created(client, db, s, rec, client.post(url, headers=s["m"], json={"from_location_id": s["alp_floor"]}), 250)


def test_an_approved_transfer_out_reduces_the_spare_now(client, db, scenario):
    """Alpha 300 on hand with 100 approved to another store and not dispatched: available 200, spare now
    min(200, 200 − 134) = 66. 67 is refused, 66 is created."""
    s = scenario
    rec, url = _line(client, s)
    _alpha(s, 300, transfer_out=100)
    r = client.post(url, headers=s["m"], json={"from_location_id": s["alp_floor"], "quantity": "67"})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "above_transferable"
    assert "At most 66 " in r.json()["detail"]["message"]
    _no_transfer_written(db, rec["id"])
    _created(client, db, s, rec, client.post(url, headers=s["m"], json={"from_location_id": s["alp_floor"],
                                                                        "quantity": "66"}), 66)
    assert _audit(db, rec["id"]).details["transferable_now"] == "66"


def test_no_spare_now_refuses_and_writes_nothing(client, db, scenario):
    """Alpha down to 134: spare now min(134, 134 − 134) = 0."""
    s = scenario
    rec, url = _line(client, s)
    _alpha(s, 134)
    for body in ({"from_location_id": s["alp_floor"]}, {"from_location_id": s["alp_floor"], "quantity": "1"}):
        r = client.post(url, headers=s["m"], json=body)
        assert r.status_code == 400 and r.json()["detail"]["code"] == "no_longer_transferable", r.text
        assert "Alpha Store can no longer spare any units of SKU-1" in r.json()["detail"]["message"]
    _no_transfer_written(db, rec["id"])
    assert D(client.get(f"{API}/replenishment/plans/{rec['plan_id']}", headers=s["m"]).json()
             ["recommendations"][0]["recommended_qty"]) == 250


def test_enough_spare_now_still_creates_the_draft(client, db, scenario):
    """Unchanged donor data: spare now = saved 166; 100 is created as a draft, linked and audited."""
    s = scenario
    rec, url = _line(client, s)
    t = _created(client, db, s, rec, client.post(url, headers=s["m"], json={"from_location_id": s["alp_floor"],
                                                                            "quantity": "100"}), 100)
    assert t.status == "draft" and t.dispatched_at is None  # no stock moves until dispatch
    log = _audit(db, rec["id"])
    assert (log.details["transferable_saved"], log.details["transferable_now"], log.details["transfer_id"]) == (
        "166", "166", t.id)
    plan = client.get(f"{API}/replenishment/plans/{rec['plan_id']}", headers=s["m"]).json()
    assert plan["recommendations"][0]["transfer"]["id"] == t.id


def test_quantity_above_the_locations_physical_stock_is_refused(client, db, scenario):
    """Spare now 266 (Alpha up to 400) but ALP-STOCK physically holds 200: 210 is refused, 200 is created."""
    s = scenario
    rec, url = _line(client, s)
    _alpha(s, 400)
    r = client.post(url, headers=s["m"], json={"from_location_id": s["alp_floor"], "quantity": "210"})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "location_insufficient"
    assert r.json()["detail"]["message"] == ("Location ALP-STOCK holds only 200 of SKU-1; choose a smaller quantity "
                                            "or another location of that store.")
    # Without a quantity the default (250) is also more than the shelf holds.
    assert client.post(url, headers=s["m"], json={"from_location_id": s["alp_floor"]}).json()["detail"]["code"] == (
        "location_insufficient")
    _no_transfer_written(db, rec["id"])
    _created(client, db, s, rec, client.post(url, headers=s["m"], json={"from_location_id": s["alp_floor"],
                                                                        "quantity": "200"}), 200)


def test_offered_location_deactivated_after_the_plan_is_refused(client, db, scenario):
    s = scenario
    rec, url = _line(client, s)
    loc = db.get(StockLocation, s["alp_floor"])
    loc.is_active = False
    db.commit()
    r = client.post(url, headers=s["m"], json={"from_location_id": s["alp_floor"]})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "location_inactive", r.text
    _no_transfer_written(db, rec["id"])


def test_only_an_offered_location_of_the_donor_store_can_be_chosen(client, db, scenario):
    """Another store's location (the plan's own store, or a store that was not offered) and the donor's In-transit
    location are refused before any stock is checked."""
    s = scenario
    rec, url = _line(client, s)
    main_recv = db.scalar(select(StockLocation).where(StockLocation.code == "MAIN-STOCK"))
    bet_floor = db.scalar(select(StockLocation).where(StockLocation.code == "BET-STOCK"))
    alp_transit = db.scalar(select(StockLocation).where(StockLocation.store_id == s["stores"]["ALP"].id,
                                                        StockLocation.type == "transit"))
    for loc_id, code in ((main_recv.id, "not_a_transfer_option"), (bet_floor.id, "not_a_transfer_option"),
                         (alp_transit.id, "location_not_offered")):
        r = client.post(url, headers=s["m"], json={"from_location_id": loc_id, "quantity": "1"})
        assert r.status_code == 400 and r.json()["detail"]["code"] == code, r.text
    _no_transfer_written(db, rec["id"])
    _created(client, db, s, rec, client.post(url, headers=s["m"], json={"from_location_id": s["alp_floor"],
                                                                        "quantity": "1"}), 1)


def test_concurrent_requests_after_a_stock_change_create_one_transfer_of_the_spare_now(client, db, scenario, engine,
                                                                                       monkeypatch):
    """Both requests pass the live checks (Alpha down to 150: spare now 16) before either commits; the unique index
    refuses the second with transfer_exists, so one transfer of 16 exists, linked to the line."""
    from app.core.errors import Conflict
    from app.models import User
    s = scenario
    rec, _ = _line(client, s)
    _alpha(s, 150)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with Session() as a, Session() as b:
        ua, ub = (x.scalar(select(User).where(User.username == "manager")) for x in (a, b))
        svc.create_transfer(a, rec["id"], ua, s["alp_floor"])
        a.commit()
        monkeypatch.setattr(svc, "transfer_for", lambda db_, ids: {})  # b checked before a committed
        with pytest.raises(Conflict) as e:
            svc.create_transfer(b, rec["id"], ub, s["alp_floor"])
        assert e.value.code == "transfer_exists"
        b.rollback()
    db.expire_all()
    (item,) = db.scalars(select(StockTransferItem).where(StockTransferItem.recommendation_id == rec["id"])).all()
    assert item.quantity == D(16)
    assert db.scalar(select(func.count()).select_from(StockTransfer)) == 1
    assert D(client.get(f"{API}/replenishment/plans/{rec['plan_id']}", headers=s["m"]).json()
             ["recommendations"][0]["recommended_qty"]) == 250


# ---------------------------------------------------------------- saved-plan freshness through the transfer lifecycle
# Each store's history is rebuilt from `Live` state, so the recalculation sees exactly what the real transfer and
# order records say: MAIN sells 10 a day (100 on hand), Alpha 2 a day (300), Beta has no forecast.


class Live:
    def __init__(self, s):
        self.s, self.main_end, self.alp_end = s, 100, 300
        self.transfers, self.transit, self.alp_orders = [], [], []

    def load(self, db_, store=None):
        st, vid, d0 = self.s["stores"], self.s["vid"], today_local()
        sid = (store or st["MAIN"]).id
        if sid == st["MAIN"].id:
            b = built(sid, vid, 10, self.main_end, d0)
        elif sid == st["ALP"].id:
            b = built(sid, vid, 2, self.alp_end, d0)
            for oid, sup, v, qty, ts in self.alp_orders:
                b.supplier(sup, "Supplier").order(oid, sup, {v: (qty, 0)}, approved=ts)
        else:
            b = Builder(store_id=sid).variant(vid)
        for tr in self.transfers:
            b.transfer(**tr)
        hist = b.build()
        if sid == st["MAIN"].id:
            hist.transit_movements = sorted(self.transit)
        return hist


@pytest.fixture
def live(scenario, monkeypatch):
    lv = Live(scenario)
    monkeypatch.setattr(svc, "load_history", lv.load)
    return lv


def _fresh(client, s):
    return _plan(client, s["m"])["recommendations"][0]


def _state(client, s, rec):
    p = client.get(f"{API}/replenishment/plans/{rec['plan_id']}", headers=s["m"]).json()
    return p["out_of_date"], [c["kind"] for c in p["changes_since"]]


def _to_main(client, s, qty, variant=None):
    """A transfer from Alpha's floor to MAIN's receiving location, created by MAIN's manager."""
    main_recv = s["main_recv"]
    r = client.post(f"{API}/transfers", headers=s["m"], json={
        "from_location_id": s["alp_floor"], "to_location_id": main_recv,
        "items": [{"variant_id": variant or s["vid"], "quantity": str(qty)}]})
    assert r.status_code == 201, r.text
    return r.json()


def _act(client, headers, tid, action, body=None):
    r = client.post(f"{API}/transfers/{tid}/{action}", headers=headers, json=body)
    assert r.status_code in (200, 201), (action, r.text)
    return r.json()


def _approved_at(db, tid):
    t = db.get(StockTransfer, tid)
    db.refresh(t)
    return as_utc(t.approved_at), (as_utc(t.dispatched_at) if t.dispatched_at else None)


@pytest.fixture
def life(client, db, live, scenario):
    s = scenario
    s["main_recv"] = db.scalar(select(StockLocation).where(StockLocation.code == "MAIN-STOCK")).id
    return s


def test_drafts_edits_submissions_rejections_and_unapproved_cancellations_leave_the_plan_current(client, db, life):
    s = life
    rec = _fresh(client, s)
    assert _state(client, s, rec) == (False, [])
    t = _to_main(client, s, 50)
    assert _state(client, s, rec) == (False, [])  # draft
    r = client.put(f"{API}/transfers/{t['id']}", headers=s["m"], json={
        "from_location_id": s["alp_floor"], "to_location_id": s["main_recv"],
        "items": [{"variant_id": s["vid"], "quantity": "40"}]})
    assert r.status_code == 200, r.text
    assert _state(client, s, rec) == (False, [])  # edited draft
    _act(client, s["m"], t["id"], "submit")
    assert _state(client, s, rec) == (False, [])  # submitted
    _act(client, s["alpmgr"], t["id"], "reject", {"reason": "Not now"})
    assert _state(client, s, rec) == (False, [])  # rejected: it never reserved stock
    u = _to_main(client, s, 30)
    _act(client, s["m"], u["id"], "submit")
    _act(client, s["m"], u["id"], "cancel", {"reason": "Changed mind"})
    # Cancelled before approval: a reason to recalculate, but the recalculated plan is the same.
    assert "transfers" in [c["kind"] for c in svc.plan_changes(db, db.get(svc.ReplenishmentPlan, rec["plan_id"]))]
    assert _state(client, s, rec) == (False, [])
    # The same holds for a draft created from the plan line itself.
    r = client.post(f"{API}/replenishment/recommendations/{rec['id']}/transfer", headers=s["m"],
                    json={"from_location_id": s["alp_floor"], "quantity": "20"})
    assert r.status_code == 201, r.text
    assert _state(client, s, rec) == (False, [])


def test_approval_dispatch_receipt_and_close_short_each_make_the_saved_plan_out_of_date(client, db, life):
    s = life
    lv = svc.load_history.__self__
    st = s["stores"]
    t = _to_main(client, s, 40)
    _act(client, s["m"], t["id"], "submit")
    rec = _fresh(client, s)
    _act(client, s["alpmgr"], t["id"], "approve")
    approved, _ = _approved_at(db, t["id"])
    tr = {"tid": t["id"], "frm": st["ALP"].id, "to": st["MAIN"].id, "items": {s["vid"]: 40}, "approved": approved}
    lv.transfers = [tr]
    out, kinds = _state(client, s, rec)
    assert out is True and "transfers" in kinds  # approval: incoming for MAIN, reserved at Alpha
    rec = _fresh(client, s)
    assert _state(client, s, rec) == (False, [])

    _act(client, s["alpmgr"], t["id"], "dispatch")
    _, dispatched = _approved_at(db, t["id"])
    tr["dispatched"] = dispatched
    lv.alp_end, lv.transit = 260, [(dispatched, 1, s["vid"], D(40))]
    out, kinds = _state(client, s, rec)
    assert out is True and "transfers" in kinds and "stock_movements" in kinds
    rec = _fresh(client, s)
    assert _state(client, s, rec) == (False, [])

    r = client.post(f"{API}/transfers/{t['id']}/receive", headers=s["m"], json={
        "delivery_reference": "DN-L1", "received_date": today_local().isoformat(),
        "lines": [{"variant_id": s["vid"], "quantity": "30"}]})
    assert r.status_code == 201, r.text
    lv.main_end, lv.transit = 130, [(dispatched, 1, s["vid"], D(40)), (as_utc(svc.utcnow()), 2, s["vid"], D(-30))]
    out, kinds = _state(client, s, rec)
    assert out is True and "stock_movements" in kinds  # receipt
    rec = _fresh(client, s)
    assert _state(client, s, rec) == (False, [])

    _act(client, s["m"], t["id"], "close-short", {"reason": "Lost in transit"})
    lv.transit = [*lv.transit, (as_utc(svc.utcnow()), 3, s["vid"], D(-10))]
    out, kinds = _state(client, s, rec)
    assert out is True and "stock_movements" in kinds  # close short writes off the 10 in transit


def test_cancelling_an_approved_transfer_makes_the_saved_plan_out_of_date(client, db, life):
    s = life
    lv = svc.load_history.__self__
    st = s["stores"]
    t = _to_main(client, s, 40)
    _act(client, s["m"], t["id"], "submit")
    _act(client, s["alpmgr"], t["id"], "approve")
    approved, _ = _approved_at(db, t["id"])
    lv.transfers = [{"tid": t["id"], "frm": st["ALP"].id, "to": st["MAIN"].id, "items": {s["vid"]: 40},
                     "approved": approved}]
    rec = _fresh(client, s)
    assert D(rec["recommended_qty"]) == 210 and _state(client, s, rec) == (False, [])  # 250 − 40 approved
    _act(client, s["m"], t["id"], "cancel", {"reason": "No longer needed"})
    lv.transfers[0]["cancelled"] = as_utc(svc.utcnow())
    out, kinds = _state(client, s, rec)
    assert out is True and "transfers" in kinds
    assert D(_fresh(client, s)["recommended_qty"]) == 250


def _alpha_to_beta(client, db, s, qty, variant=None):
    st = s["stores"]
    bet_floor = db.scalar(select(StockLocation).where(StockLocation.code == "BET-STOCK")).id
    ha = h(s["admin"], st["ALP"].id)
    r = client.post(f"{API}/transfers", headers=ha, json={"from_location_id": s["alp_floor"],
                                                          "to_location_id": bet_floor,
                                                          "items": [{"variant_id": variant or s["vid"],
                                                                     "quantity": str(qty)}]})
    assert r.status_code == 201, r.text
    t = r.json()
    _act(client, ha, t["id"], "submit")
    _act(client, ha, t["id"], "approve")
    return t["id"]


def test_alpha_to_beta_transfer_makes_mains_plan_out_of_date_and_a_new_plan_offers_66(client, db, life):
    """MAIN's plan offers 166 from Alpha. Alpha then approves 100 to Beta (not dispatched): available 300 − 100 = 200,
    spare min(200, 200 − 134) = 66. The old plan is out of date; a new plan offers 66."""
    s = life
    lv = svc.load_history.__self__
    st = s["stores"]
    rec = _fresh(client, s)
    assert rec["data"]["transfers"]["options"][0]["transferable_qty"] == "166"
    tid = _alpha_to_beta(client, db, s, 100)
    approved, _ = _approved_at(db, tid)
    lv.transfers = [{"tid": tid, "frm": st["ALP"].id, "to": st["BET"].id, "items": {s["vid"]: 100},
                     "approved": approved}]
    out, kinds = _state(client, s, rec)
    assert out is True and kinds == ["other_store_transfers"]
    new = _fresh(client, s)
    assert new["data"]["transfers"]["options"][0]["transferable_qty"] == "66"
    assert D(new["recommended_qty"]) == 250  # MAIN's own figures are unchanged
    assert _state(client, s, new) == (False, [])


def test_an_irrelevant_transfer_between_other_stores_leaves_the_plan_current(client, db, life, retail):
    """Alpha approves a transfer to Beta of a variant that is not on MAIN's plan: recalculated, nothing changed."""
    s = life
    rec = _fresh(client, s)
    _alpha_to_beta(client, db, s, 5, variant=retail["variants"][1]["id"])
    kinds = [c["kind"] for c in svc.plan_changes(db, db.get(svc.ReplenishmentPlan, rec["plan_id"]))]
    assert kinds == ["other_store_transfers"]  # noticed …
    assert _state(client, s, rec) == (False, [])  # … but the plan is unchanged


def test_an_order_approved_at_another_store_makes_the_plan_out_of_date_when_it_changes_the_spare(client, db, life,
                                                                                               retail):
    """Alpha approves an order for 100 more: spare min(300, 300 + 100 − 134) = 266 (was 166)."""
    from tests.test_purchase_orders import _approved
    s = life
    lv = svc.load_history.__self__
    st = s["stores"]
    sup = retail["suppliers"][0]["id"]
    rec = _fresh(client, s)
    po = _approved(client, h(s["admin"], st["ALP"].id), sup, [(s["vid"], 100, 50)])
    approved = as_utc(db.get(svc.PurchaseOrder, po["id"]).approved_at)
    lv.alp_orders = [(po["id"], sup, s["vid"], 100, approved)]
    out, kinds = _state(client, s, rec)
    assert out is True and kinds == ["other_store_orders"]
    assert _fresh(client, s)["data"]["transfers"]["options"][0]["transferable_qty"] == "266"


def test_an_irrelevant_order_at_another_store_leaves_the_plan_current(client, db, life, retail):
    from tests.test_purchase_orders import _approved
    s = life
    rec = _fresh(client, s)
    _approved(client, h(s["admin"], s["stores"]["ALP"].id), retail["suppliers"][0]["id"],
              [(retail["variants"][1]["id"], 10, 50)])
    kinds = [c["kind"] for c in svc.plan_changes(db, db.get(svc.ReplenishmentPlan, rec["plan_id"]))]
    assert kinds == ["other_store_orders"]
    assert _state(client, s, rec) == (False, [])
