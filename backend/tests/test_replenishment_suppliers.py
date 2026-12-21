"""R2: supplier price comparison, lowest-price selection, MOQ, lead time and delivery feasibility (plan §4)."""

from datetime import date, timedelta
from decimal import Decimal

from app.schemas.replenishment import ReplenishmentConfig
from app.services.supplier_pricing import compare, round_up, supplier_prices
from tests.rp_builder import Builder, at, midnight

D = Decimal
CFG = ReplenishmentConfig()
T0 = date(2026, 3, 2)
T = midnight(T0)


def base() -> Builder:
    b = Builder().variant(1, product=10, cat=1).variant(2, product=10, cat=1)
    return b


def run(b, qty=100, required=None, cfg=CFG, historical=False, t=T):
    return compare(b.build(), 1, t, cfg, lambda lead: D(qty), required, historical)


def row(res, sid):
    return next(r for r in res["suppliers"] if r["supplier_id"] == sid)


def test_round_up_to_pack():
    assert (round_up(D(130), D(12)), round_up(D(132), D(12)), round_up(D("0.2"), D(1)), round_up(D(-5), D(6))) == (
        D(132), D(132), D(1), D(0))


def test_lowest_price_wins_and_both_sources_are_shown():
    """Alpha: list 50 and history 45 → list preferred (50). Beta: history only 48 → lowest price, but only a
    current quotation can be recommended, so Alpha (50) is recommended and Beta (48) is reference only."""
    b = base().supplier(1, "Alpha", lead=5).supplier(2, "Beta", lead=5)
    b.price(1, "50", T0 - timedelta(days=10), variant=1).purchase(1, 1, T0 - timedelta(days=20), "45")
    b.purchase(2, 1, T0 - timedelta(days=30), "48")
    res = run(b)
    a = row(res, 1)
    assert a["used"]["source"] == "price_list_variant" and a["used"]["unit_price"] == D(50)
    assert a["purchase_history"]["unit_price"] == D(45) and a["purchase_history"]["date"] == T0 - timedelta(days=20)
    beta = row(res, 2)
    assert beta["used"] == {"source": "purchase_history", "unit_price": D(48), "date": T0 - timedelta(days=30),
                            "age_days": 30, "min_order_qty": D(1), "pack_size": D(1)}
    assert res["lowest_price"] == res["lowest_feasible"] == 2
    assert res["recommended"] == res["lowest_current_quotation"] == res["lowest_feasible_quotation"] == 1
    assert res["recommendation_basis"] == "lowest current quotation (price list) that can meet the required date"
    assert res["arrives_late"] is False and res["no_supplier_reason"] is None
    assert res["price_confirmation_required"] is False


def test_variant_price_beats_product_price_for_the_same_supplier():
    b = base().supplier(1, "Alpha")
    b.price(1, "40", T0 - timedelta(days=10), product=10).price(1, "55", T0 - timedelta(days=10), variant=1)
    assert row(run(b), 1)["used"]["unit_price"] == D(55)
    # Product-level price applies to a variant with no variant price.
    res = compare(b.build(), 2, T, CFG, lambda lead: D(10), None)
    assert row(res, 1)["used"] == row(res, 1)["price_list"] and row(res, 1)["used"]["source"] == "price_list_product"


def test_purchase_history_age_limit():
    """180 days old: eligible; 181 days: excluded with the reason. `price_max_age_days` moves the limit."""
    b = base().supplier(1, "Alpha").supplier(2, "Beta")
    b.purchase(1, 1, T0 - timedelta(days=180), "40").purchase(2, 1, T0 - timedelta(days=181), "30")
    res = run(b)
    assert row(res, 1)["eligible"] and not row(res, 2)["eligible"]
    assert row(res, 2)["exclusion_reasons"] == [f"purchase history from {T0 - timedelta(days=181)} is 181 days old "
                                                "(max 180)"]
    # Historical prices are reference evidence only: lowest price, but no recommended supplier.
    assert (res["lowest_price"], res["recommended"], res["price_confirmation_required"]) == (1, None, True)
    res = run(b, cfg=CFG.model_copy(update={"price_max_age_days": 200}))
    assert row(res, 2)["eligible"] and (res["lowest_price"], res["recommended"]) == (2, None)


def test_inactive_supplier_expired_and_future_prices_excluded():
    b = base().supplier(1, "Alpha", active=False).supplier(2, "Beta").supplier(3, "Gamma")
    b.price(1, "10", T0 - timedelta(days=5), variant=1)
    b.price(2, "20", T0 - timedelta(days=50), variant=1, valid_until=T0 - timedelta(days=1))
    b.price(3, "25", T0 + timedelta(days=3), variant=1, recorded=at(T0 - timedelta(days=1)))  # known, not yet valid
    res = run(b)
    assert row(res, 1)["exclusion_reasons"] == ["supplier inactive"]
    assert row(res, 2)["exclusion_reasons"][0].startswith("variant price list expired")
    assert row(res, 3)["exclusion_reasons"][0].startswith("variant price list not yet valid")
    assert res["recommended"] is None and res["no_supplier_reason"].startswith("No supplier can be recommended: Alpha")
    assert compare(base().build(), 1, T, CFG, lambda lead: D(1), None)["no_supplier_reason"].endswith(
        "no price information for this item")


def test_price_versions_recorded_after_t_are_unknown():
    b = base().supplier(1, "Alpha")
    b.price(1, "50", T0 - timedelta(days=10), variant=1, recorded=at(T0, 9))  # entered later the same day
    assert run(b)["recommended"] is None
    assert run(b, t=at(T0, 10))["recommended"] == 1


def test_tie_breaks_in_order():
    """Equal prices: shorter lead time → better on-time rate (only with ≥ min_on_time_orders) → more recent price → name."""
    b = base().supplier(1, "Beta", lead=7).supplier(2, "Alpha", lead=5)
    for sid in (1, 2):
        b.price(sid, "50", T0 - timedelta(days=10), variant=1)
    res = run(b)
    assert res["recommended"] == 2 and res["tie_notes"]  # 1. lead time
    b = base().supplier(1, "Beta", lead=5).supplier(2, "Alpha", lead=5)
    for sid in (1, 2):
        b.price(sid, "50", T0 - timedelta(days=10), variant=1)
    assert run(b)["recommended"] == 2  # 4. name (no on-time evidence, same price date)
    # 2. on-time: Beta 3 of 3 on time vs Alpha 1 of 3 → Beta.
    for i in range(3):
        for sid, late in ((1, False), (2, i > 0)):
            exp = T0 - timedelta(days=40 + i)
            got = exp + timedelta(days=2 if late else 0)
            b.order(100 + 10 * sid + i, sid, {1: (5, 0)}, approved=at(exp - timedelta(days=10)), expected=exp,
                    receipts=[(at(got), got, {1: 5})])
    res = run(b)
    assert res["recommended"] == 1
    assert row(res, 1)["on_time"] == {"completed_orders": 3, "on_time": 3, "rate": D("1.000"), "used": True,
                                      "note": None}
    res = run(b, cfg=CFG.model_copy(update={"min_on_time_orders": 4}))  # insufficient evidence → name decides
    assert res["recommended"] == 2 and row(res, 2)["on_time"]["note"] == "insufficient evidence (n=3)"
    # 3. more recent price information.
    b = base().supplier(1, "Alpha", lead=5).supplier(2, "Beta", lead=5)
    b.price(1, "50", T0 - timedelta(days=30), variant=1).price(2, "50", T0 - timedelta(days=3), variant=1)
    assert run(b)["recommended"] == 2


def test_moq_shows_adjusted_quantity_and_extra_cost():
    """Need 30, MOQ 50, pack 12: order 36 → adjusted to 60 (MOQ rounded up to the pack): 24 extra × ₹40 = ₹960."""
    b = base().supplier(1, "Alpha").price(1, "40", T0 - timedelta(days=5), variant=1, moq="50", pack="12")
    r = row(run(b, qty=30), 1)
    # Quantity, goods and (when comparable) total are at the minimum; the pre-minimum quantity is kept alongside.
    assert r["eligible"] and (r["base_quantity"], r["quantity"], r["goods_cost"]) == (D(36), D(60), D("2400.00"))
    assert r["moq"] == {"min_order_qty": D(50), "adjusted_qty": D(60), "extra_units": D(24), "extra_cost": D("960.00"),
                        "decision": "needs manager decision", "adjusted_total_cost": None}  # order charge unknown
    assert row(run(b, qty=55), 1)["moq"] is None


def test_order_charge_total_cost_only_when_comparable():
    b = base().supplier(1, "Alpha", charge="200").supplier(2, "Beta", charge="0")
    b.price(1, "10", T0 - timedelta(days=5), variant=1).price(2, "11", T0 - timedelta(days=5), variant=1)
    res = run(b, qty=100)
    assert (row(res, 1)["total_cost"], row(res, 2)["total_cost"]) == (D("1200.00"), D("1100.00"))
    # With every order charge recorded the lowest total cost wins (₹1,100 < ₹1,200) although Alpha's unit price is lower.
    assert res["recommended"] == 2 and res["lowest_price"] == 1
    assert res["ranking_basis"].startswith("total cost")
    b.supplier(2, "Beta")  # order charge unknown
    res = run(b, qty=100)
    assert row(res, 1)["total_cost"] is None and res["total_cost_note"].endswith("order charge missing for Beta")
    # Not comparable: ranking falls back to unit price and says so.
    assert res["recommended"] == 1 and res["ranking_basis"] == "unit price (total cost not comparable)"


def test_unknown_lead_time_uses_default_and_is_labelled():
    b = base().supplier(1, "Alpha").price(1, "10", T0 - timedelta(days=5), variant=1)
    r = row(run(b), 1)
    assert (r["lead_time_days"], r["lead_time_source"], r["lead_time_note"]) == (14, "default",
                                                                                 "assumed (configured default)")
    assert r["arrival_date"] == T0 + timedelta(days=14)


def test_cheapest_cannot_meet_date_so_feasible_one_is_recommended():
    """Alpha ₹40 arrives day 20; Beta ₹45 arrives day 6; required by day 10 → Beta, Alpha still shown."""
    b = base().supplier(1, "Alpha", lead=20).supplier(2, "Beta", lead=6)
    b.price(1, "40", T0 - timedelta(days=5), variant=1).price(2, "45", T0 - timedelta(days=5), variant=1)
    res = run(b, required=T0 + timedelta(days=10))
    assert (res["lowest_price"], res["lowest_feasible"], res["recommended"], res["arrives_late"]) == (1, 2, 2, False)
    assert row(res, 1)["feasibility"] == "can't meet date" and row(res, 2)["feasibility"] == "can meet date"
    res = run(b, required=T0 + timedelta(days=3))  # nobody can → cheapest, flagged late
    assert (res["recommended"], res["lowest_feasible"], res["arrives_late"]) == (1, None, True)


def test_quantity_is_common_across_suppliers_with_lead_time_needs_as_evidence():
    """Needs 30 (3-day lead) and 100 (10-day lead): every supplier is compared on the largest, 100."""
    b = base().supplier(1, "Alpha", lead=3).supplier(2, "Beta", lead=10)
    b.price(1, "40", T0 - timedelta(days=5), variant=1).price(2, "45", T0 - timedelta(days=5), variant=1)
    res = compare(b.build(), 1, T, CFG, lambda lead: D(10 * lead), None)
    assert (row(res, 1)["lead_time_need"], row(res, 2)["lead_time_need"]) == (D(30), D(100))
    assert (row(res, 1)["quantity"], row(res, 2)["quantity"]) == (D(100), D(100))
    assert (row(res, 1)["required_qty"], res["common_required_qty"], res["common_qty_lead_time_days"]) == \
        (D(100), D(100), 10)


def test_historical_label():
    b = base().supplier(1, "Alpha").price(1, "10", T0 - timedelta(days=5), variant=1)
    res = run(b, historical=True)
    label = f"Uses current supplier lead time and order charge – not as they were on {T0}"
    assert res["historical_label"] == label and row(res, 1)["supplier_settings_label"] == label
    assert run(b)["historical_label"] is None


def test_supplier_prices_lists_everyone_with_information():
    b = base().supplier(1, "Alpha").supplier(2, "Beta")
    b.price(1, "10", T0 - timedelta(days=5), variant=1, active=False).purchase(2, 2, T0 - timedelta(days=5), "9")
    rows = supplier_prices(b.build(), 1, T, CFG)
    assert [(r["supplier_id"], r["eligible"], r["exclusion_reasons"]) for r in rows] == [
        (1, False, ["no price for this item"])]  # inactive price row ignored; Beta's history is for another variant


# ---------- common quantity and total-cost selection (supplier comparison fix) ----------


def _bomber(required=None):
    """JKT100-BLA-XL as reported: need 1 at the 7- and 10-day lead times but 0 at Royal's 3-day lead time; pack 1,
    MOQ 1, all three prices from valid price lists."""
    b = base().supplier(1, "Sunrise Garments Pvt Ltd", lead=7, charge="0") \
        .supplier(2, "Royal Textiles", lead=3, charge="100").supplier(3, "Fashion Wholesale Hub", lead=10, charge="150")
    for sid, price in ((1, "1420"), (2, "1450"), (3, "1480")):
        b.price(sid, price, T0 - timedelta(days=1), variant=1)
    return compare(b.build(), 1, T, CFG, lambda lead: D(1) if lead >= 7 else D(0), required)


def test_bomber_jacket_example_compares_every_supplier_on_the_same_quantity():
    res = _bomber()
    got = [(row(res, s)["quantity"], row(res, s)["order_charge"], row(res, s)["total_cost"]) for s in (1, 2, 3)]
    assert got == [(D(1), D(0), D("1420.00")), (D(1), D(100), D("1550.00")), (D(1), D(150), D("1630.00"))]
    assert row(res, 2)["lead_time_need"] == D(0)  # kept as evidence, no longer used as Royal's order quantity
    assert res["recommended"] == 1 and res["lowest_feasible_quotation"] == 1
    assert res["recommendation_basis"] == "lowest total-cost current quotation (price list) that can meet the required date"


def test_supplier_that_cannot_meet_the_date_loses_to_a_dearer_one_that_can():
    res = _bomber(required=T0 + timedelta(days=5))  # only Royal (3 days) arrives in time
    assert [row(res, s)["feasibility"] for s in (1, 2, 3)] == ["can't meet date", "can meet date", "can't meet date"]
    assert res["recommended"] == 2 and row(res, 2)["total_cost"] == D("1550.00")
    assert res["lowest_price"] == 1  # still reported: cheapest unit price, but too late


def test_pack_sizes_round_the_common_quantity_and_total_cost_decides():
    """Need 4. Alpha ₹10, pack 6 → 6 units = ₹60; Beta ₹12, pack 1 → 4 units = ₹48: Beta is cheaper overall."""
    b = base().supplier(1, "Alpha", charge="0").supplier(2, "Beta", charge="0")
    b.price(1, "10", T0 - timedelta(days=5), variant=1, pack="6").price(2, "12", T0 - timedelta(days=5), variant=1)
    res = run(b, qty=4)
    assert [(row(res, s)["quantity"], row(res, s)["total_cost"]) for s in (1, 2)] == [(D(6), D("60.00")), (D(4), D("48.00"))]
    assert res["recommended"] == 2 and res["lowest_price"] == 1


def test_moq_adjusted_quantity_is_costed_and_ranked_but_the_plan_quantity_is_unchanged():
    """Need 4. Alpha ₹10 with MOQ 10 → supplies 10 = ₹100 (4 needed + 6 extra); Beta ₹12 → 4 = ₹48: Beta wins."""
    b = base().supplier(1, "Alpha", charge="0").supplier(2, "Beta", charge="0")
    b.price(1, "10", T0 - timedelta(days=5), variant=1, moq="10").price(2, "12", T0 - timedelta(days=5), variant=1)
    res = run(b, qty=4)
    a = row(res, 1)
    assert (a["base_quantity"], a["quantity"], a["goods_cost"], a["total_cost"]) == (D(4), D(10), D("100.00"), D("100.00"))
    assert a["moq"] == {"min_order_qty": D(10), "adjusted_qty": D(10), "extra_units": D(6), "extra_cost": D("60.00"),
                        "decision": "needs manager decision", "adjusted_total_cost": D("100.00")}
    assert res["recommended"] == 2


def test_equal_moq_and_pack_give_identical_quantities_and_order_charges_add_to_the_total():
    b = base().supplier(1, "Alpha", lead=3, charge="25").supplier(2, "Beta", lead=12, charge="5")
    b.price(1, "20", T0 - timedelta(days=5), variant=1, moq="2", pack="2")
    b.price(2, "20", T0 - timedelta(days=5), variant=1, moq="2", pack="2")
    res = compare(b.build(), 1, T, CFG, lambda lead: D(lead) / 2, None)  # needs 1.5 and 6
    assert [(row(res, s)["quantity"], row(res, s)["goods_cost"], row(res, s)["total_cost"]) for s in (1, 2)] == \
        [(D(6), D("120.00"), D("145.00")), (D(6), D("120.00"), D("125.00"))]
    assert res["recommended"] == 2


def test_history_only_price_is_reference_even_when_cheaper_in_total():
    b = base().supplier(1, "Alpha", charge="0").supplier(2, "Beta", charge="0").purchase(2, 1, T0 - timedelta(days=10), "5")
    b.price(1, "30", T0 - timedelta(days=5), variant=1)
    res = run(b, qty=2)
    assert row(res, 2)["used"]["source"] == "purchase_history" and row(res, 2)["total_cost"] == D("10.00")
    assert res["recommended"] == 1 and res["lowest_price"] == 2  # only a current quotation can be recommended


def test_missing_or_expired_quotation_is_explained_not_costed():
    b = base().supplier(1, "Alpha", charge="0")
    b.price(1, "30", T0 - timedelta(days=90), variant=1, valid_until=T0 - timedelta(days=30))
    res = run(b, qty=3)
    r = row(res, 1)
    assert not r["eligible"] and "quantity" not in r and "total_cost" not in r
    assert r["exclusion_reasons"][0].startswith("variant price list expired")
    assert res["recommended"] is None and res["no_supplier_reason"].startswith("No supplier can be recommended: Alpha")


def test_no_need_gives_zero_for_everyone_and_ranks_on_unit_price():
    b = base().supplier(1, "Alpha", charge="100").supplier(2, "Beta", charge="0")
    b.price(1, "10", T0 - timedelta(days=5), variant=1).price(2, "12", T0 - timedelta(days=5), variant=1)
    res = run(b, qty=0)
    assert {row(res, 1)["quantity"], row(res, 2)["quantity"]} == {D(0)}
    assert res["recommended"] == 1 and res["ranking_basis"] == "unit price"


# ---------- MOQ above, equal to and without a recorded minimum (MOQ display fix) ----------


def _fwh(moq):
    """JKT100-BLA-XL at Fashion Wholesale Hub: need 1, ₹1,480, order charge ₹150."""
    b = base().supplier(3, "Fashion Wholesale Hub", lead=10, charge="150")
    b.price(3, "1480", T0 - timedelta(days=1), variant=1, moq=moq)
    return row(run(b, qty=1), 3)


def test_moq_above_the_need_is_used_for_quantity_goods_and_total():
    r = _fwh("5")
    assert (r["base_quantity"], r["quantity"], r["goods_cost"], r["order_charge"], r["total_cost"]) == \
        (D(1), D(5), D("7400.00"), D(150), D("7550.00"))
    assert r["moq"] == {"min_order_qty": D(5), "adjusted_qty": D(5), "extra_units": D(4), "extra_cost": D("5920.00"),
                        "decision": "needs manager decision", "adjusted_total_cost": D("7550.00")}


def test_moq_equal_to_the_need_changes_nothing():
    r = _fwh("1")
    assert (r["base_quantity"], r["quantity"], r["goods_cost"], r["total_cost"], r["moq"]) == \
        (D(1), D(1), D("1480.00"), D("1630.00"), None)
    b = base().supplier(3, "FWH", charge="150").price(3, "1480", T0 - timedelta(days=1), variant=1, moq="5")
    r5 = row(run(b, qty=5), 3)
    assert (r5["quantity"], r5["goods_cost"], r5["total_cost"], r5["moq"]) == (D(5), D("7400.00"), D("7550.00"), None)


def test_no_recorded_minimum_uses_the_need():
    b = base().supplier(3, "FWH", charge="150").purchase(3, 1, T0 - timedelta(days=5), "1480")  # history: no MOQ
    r = row(run(b, qty=1), 3)
    assert (r["quantity"], r["goods_cost"], r["total_cost"], r["moq"]) == (D(1), D("1480.00"), D("1630.00"), None)


def test_bomber_jacket_with_the_moq_ranks_on_the_adjusted_total():
    b = base().supplier(1, "Sunrise Garments Pvt Ltd", lead=7, charge="0") \
        .supplier(2, "Royal Textiles", lead=3, charge="100").supplier(3, "Fashion Wholesale Hub", lead=10, charge="150")
    b.price(1, "1420", T0 - timedelta(days=1), variant=1).price(2, "1450", T0 - timedelta(days=1), variant=1)
    b.price(3, "1480", T0 - timedelta(days=1), variant=1, moq="5")
    res = compare(b.build(), 1, T, CFG, lambda lead: D(1) if lead >= 7 else D(0), None)
    assert [row(res, s)["total_cost"] for s in (1, 2, 3)] == [D("1420.00"), D("1550.00"), D("7550.00")]
    assert res["recommended"] == 1
