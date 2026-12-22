"""R2: deterministic replenishment calculations — hand-calculated fixtures for every formula (plan §6–§7)."""

import importlib
import random
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.schemas.replenishment import ReplenishmentConfig
from app.services.replenishment import (
    _run_backtest,
    analyse_variant,
    backtest_origins,
    forecast_variant,
    jsonable,
    metrics,
    seasonal_index,
    window_rate,
)
from app.services.spike_detection import compute_all, q3
from tests.rp_builder import Builder, at, context, days, midnight

D = Decimal
CFG = ReplenishmentConfig()
T0 = date(2026, 3, 2)


def steady(rate=10, n=120, end_stock=100, d0=T0, vid=1, b=None, product=1, cat=1) -> Builder:
    """`rate` a day for n days before d0, stocked the day before, ending with `end_stock` on hand."""
    b = b or Builder()
    b.variant(vid, product=product, cat=cat)
    start = d0 - timedelta(days=n)
    b.stock(vid, start - timedelta(days=1), n * rate + end_stock, hour=6)
    b.daily(vid, start, n, rate)
    return b


def with_supplier(b: Builder, lead=5, pack="12", price="50", moq="1", vid=1):
    b.supplier(1, "Alpha", lead=lead).price(1, price, T0 - timedelta(days=30), variant=vid, pack=pack, moq=moq)
    return b


# ---------- days in stock (§6.1) ----------


def test_stock_weights():
    """Day 1: opened at 0, received → partial · day 2: in stock all day → 1 · day 3: sold out at noon → partial ·
    day 4: opened at 0, nothing received → 0 · day 5: restocked → partial · day 6 → 1. Before day 1: excluded."""
    b = Builder().variant(1)
    d1 = date(2026, 1, 10)
    b.stock(1, d1, 10)
    b.sell(1, d1 + timedelta(days=2), 10)
    b.stock(1, d1 + timedelta(days=4), 5, hour=9)
    hist = b.build()
    w = hist.stock_weights(midnight(d1 + timedelta(days=6)), D("0.5"))[1]
    assert [w[d] for d in days(d1, 6)] == [D("0.5"), D(1), D("0.5"), D(0), D("0.5"), D(1)]
    assert d1 - timedelta(days=1) not in w
    w = hist.stock_weights(midnight(d1 + timedelta(days=6)), D("0.25"))[1]  # partial_day_weight is configurable
    assert w[d1] == D("0.25")
    # Rebuilt only from movements before T: at noon on day 3 (before the sell-out) days 1–2 only.
    assert set(hist.stock_weights(at(d1 + timedelta(days=2), 11), D("0.5"))[1]) == set(days(d1, 2))


def test_sell_out_and_restock_same_day_is_partial():
    b = Builder().variant(1)
    d1 = date(2026, 1, 10)
    b.stock(1, d1 - timedelta(days=1), 5)
    b.sell(1, d1, 5, hour=11)
    b.stock(1, d1, 20, hour=15)
    assert b.build().stock_weights(midnight(d1 + timedelta(days=1)), D("0.5"))[1][d1] == D("0.5")


# ---------- returns on the processing date (§6.1) ----------


def test_returns_count_on_processing_day_and_never_rewrite_the_sale_day():
    b = Builder().variant(1)
    a = date(2026, 1, 5)
    b.stock(1, a - timedelta(days=1), 50)
    b.sell(1, a, 5)
    b.ret(1, a + timedelta(days=10), 2)
    hist = b.build()
    ctx = context(hist, midnight(a + timedelta(days=20)))
    assert ctx.gross[1][a] == 5 and ctx.returned[1][a + timedelta(days=10)] == 2 and a not in ctx.returned[1]
    s = ctx.series(("v", 1), [1], 1)
    assert s.units[a] == 5 and s.units[a + timedelta(days=10)] == -2  # a day can be negative
    # A forecast made before the return was processed does not see it.
    early = context(hist, midnight(a + timedelta(days=5)))
    assert 1 not in early.returned or not early.returned[1]


def test_negative_window_rate_is_zero_with_note():
    b = Builder().variant(1)
    a = date(2026, 1, 5)
    b.stock(1, a - timedelta(days=1), 50)
    b.sell(1, a, 1)
    b.ret(1, a + timedelta(days=40), 3)
    ctx = context(b.build(), midnight(a + timedelta(days=50)))
    neutral = {k: D(1) for k in range(1, 13)}
    w = window_rate(ctx.series(("v", 1), [1], 1), a + timedelta(days=22), a + timedelta(days=49), neutral)
    assert w["units"] == -3 and w["rate"] == 0 and w["note"] == "returns exceeded sales"


# ---------- quantity, stock-out, order-by, priority (§6.6) ----------


def _quantity_ctx(lead=5, incoming=True, cfg=CFG, t=None, sold_today=0):
    b = with_supplier(steady(), lead=lead)
    if incoming:
        b.order(1, 1, {1: (30, 0)}, approved=at(T0 - timedelta(days=2)), expected=T0 + timedelta(days=3))
    if sold_today:
        b.sell(1, T0, sold_today, hour=11)
    return context(b.build(), t or midnight(T0), cfg)


def test_quantity_hand_calculation():
    """r = 10 (28- and 90-day rates 10, t = 1, SI 1), lead 5, review 14 → window 19 days = 190; safety 7×10 = 70;
    position = 100 on hand + 30 incoming = 130; need = 190 + 70 − 130 = 130 → rounded up to packs of 12 = 132.
    Stock-out: 100 −10/day, +30 on day 3 → below zero on day 13; order-by = day 13 − 5 = day 8 → medium."""
    r = analyse_variant(_quantity_ctx(), 1)
    f = r["figures"]
    assert (f["r"], f["t"], f["si_current_month"]) == (D(10), D(1), D(1))
    assert (f["window_days"], f["window_demand"], f["safety_stock"]) == (19, D(190), D(70))
    assert (f["on_hand"], f["incoming"], f["stock_position"]) == (D(100), D(30), D(130))
    assert (f["required_qty"], f["recommended_qty"]) == (D(130), D(132))
    assert r["stock_out"]["stock_out_date"] == T0 + timedelta(days=13)
    assert r["order_by"] == T0 + timedelta(days=8) and r["priority"] == "medium"
    assert r["lead_time_source"] == "supplier" and r["support"]["level"] == "strong"


@pytest.mark.parametrize("lead,priority,qty,lost", [(10, "high", "180", "0"), (14, "critical", "228", "1000")])
def test_priority_by_lead_time(lead, priority, qty, lost):
    """Lead 10: window 24 → 240 + 70 − 130 = 180; order-by day 3 → high. Lead 14: arrival day 14 is after the
    stock-out (day 13) → critical; lost sales = 1 day × 10 × ₹100; 280 + 70 − 130 = 220 → 228 (packs of 12)."""
    r = analyse_variant(_quantity_ctx(lead=lead), 1)
    assert (r["priority"], r["figures"]["recommended_qty"], r["lost_sales_value"]) == (priority, D(qty), D(lost))


def test_adding_approved_order_reduces_need_by_its_quantity():
    without, with_ = (analyse_variant(_quantity_ctx(incoming=x), 1)["figures"]["required_qty"] for x in (False, True))
    assert without - with_ == 30


def test_todays_partial_sales_not_double_counted():
    """At 15:00 after selling 3 today: on hand 97, today's remaining demand 10 − 3 = 7; the required quantity is the same
    as at midnight (the 3 units appear once, in stock, not again in demand)."""
    noon = analyse_variant(_quantity_ctx(t=at(T0, 15), sold_today=3), 1)["figures"]
    night = analyse_variant(_quantity_ctx(), 1)["figures"]
    assert (noon["on_hand"], noon["today_sold"], noon["today_demand_remaining"]) == (D(97), D(3), D(7))
    assert (night["today_sold"], night["today_demand_remaining"]) == (D(0), D(10))
    assert noon["required_qty"] == night["required_qty"] == D(130)
    late = analyse_variant(_quantity_ctx(t=at(T0, 20), sold_today=12), 1)["figures"]
    assert late["today_demand_remaining"] == 0  # never negative


@pytest.mark.parametrize("change,field,expected", [
    ({"review_days": 7}, "required_qty", D(60)),          # 12 days: 120 + 70 − 130
    ({"safety_days": 3}, "required_qty", D(90)),          # 190 + 30 − 130
    ({"lookahead_days": 12, "review_days": 7, "urgency_high_days": 7}, "stock_out_date", None),  # beyond horizon
])
def test_planning_settings_change_quantity(change, field, expected):
    r = analyse_variant(_quantity_ctx(cfg=CFG.model_copy(update=change)), 1)
    got = r["stock_out"]["stock_out_date"] if field == "stock_out_date" else r["figures"][field]
    assert got == expected


def test_urgency_high_days_setting():
    assert analyse_variant(_quantity_ctx(cfg=CFG.model_copy(update={"urgency_high_days": 8})), 1)["priority"] == "high"


def test_default_lead_time_used_and_labelled_when_supplier_has_none():
    b = steady()
    b.supplier(1, "Alpha").price(1, "50", T0 - timedelta(days=30), variant=1)
    for lead, window in ((14, 28), (5, 19)):
        cfg = CFG.model_copy(update={"default_lead_time_days": lead})
        r = analyse_variant(context(b.build(), midnight(T0), cfg), 1)
        assert (r["lead_time_days"], r["lead_time_source"], r["figures"]["window_days"]) == (lead, "default", window)
        assert r["suppliers"]["suppliers"][0]["lead_time_note"] == "assumed (configured default)"


# ---------- incoming stock: ordered − received − written off, approved only (§6.6) ----------


def test_incoming_stock_point_in_time():
    b = steady()
    t = midnight(T0)
    before, after = at(T0 - timedelta(days=5)), at(T0 + timedelta(days=1))
    rec_before = [(at(T0 - timedelta(days=3)), T0 - timedelta(days=3), {1: 4})]
    rec_after = [(after, T0 + timedelta(days=1), {1: 3})]
    b.order(1, 1, {1: (10, 0)}, approved=before, receipts=rec_before + rec_after)  # 10 − 4 (later receipt unseen) = 6
    b.order(2, 1, {1: (7, 0)}, approved=None)  # draft / pending / rejected: never incoming
    b.order(3, 1, {1: (8, 0)}, approved=after)  # approved after T
    b.order(4, 1, {1: (9, 0)}, approved=before, cancelled=at(T0 - timedelta(days=1)))  # cancelled before T
    b.order(5, 1, {1: (11, 0)}, approved=before, cancelled=after)  # cancelled after T: still incoming at T → 11
    b.order(6, 1, {1: (10, 6)}, approved=before, closed=at(T0 - timedelta(days=1)), receipts=rec_before)  # 10−4−6 = 0
    b.order(7, 1, {1: (10, 6)}, approved=before, closed=after, receipts=rec_before)  # closed after T → 6
    inc = b.build().incoming(t)[1]
    assert sorted((oid, q) for _, q, oid in inc) == [(1, D(6)), (5, D(11)), (7, D(6))]


# ---------- seasonal index (§6.3) ----------


def _seasonal_builder(invalid_months=((2024, 6), (2024, 7)), dec_rate=30):
    """Jan 2024 – Feb 2025, 10 a day (Dec 2024: 30 a day). Out of stock from 1 Jun (after the noon sale) to 25 Jul,
    so Jun has 0.5 and Jul 6.5 in-stock days (both invalid)."""
    b = Builder().variant(1)
    b.stock(1, date(2023, 12, 31), 100000, hour=6)
    out_from, back = date(2024, 6, 1), date(2024, 7, 25)
    for d in days(date(2024, 1, 1), (date(2025, 3, 1) - date(2024, 1, 1)).days):
        if out_from < d < back:
            continue
        if (d.year, d.month) in invalid_months and (d.year, d.month) not in ((2024, 6), (2024, 7)):
            continue  # extra invalid month: no stock that month (see below)
        b.sell(1, d, dec_rate if (d.year, d.month) == (2024, 12) else 10, hour=12)
    b.move(1, at(out_from, 13), -(100000 - 10 * 152))  # sold out on 1 Jun after the noon sale (152 days × 10)
    b.stock(1, back, 100000, hour=9)
    for ym in invalid_months:
        if ym not in ((2024, 6), (2024, 7)):  # empty the shelf for the whole month, refill after it
            first = date(*ym, 1)
            b.move(1, at(first - timedelta(days=1), 23), -50000)
            b.move(1, at(first - timedelta(days=1), 23, 30), -1)  # (keeps the balance positive: weight 1 the day before)
    return b


def test_seasonal_index_hand_calculation():
    """Window Mar 2024 – Feb 2025: 10 valid months (Jun, Jul invalid). Rates: nine months at 10, Dec at 30.
    A = 120/10 = 12 → ratios 0.833 and Dec 2.5; they already average 1.0; Dec limited to 2.0; Jun/Jul stay 1.0."""
    ctx = context(_seasonal_builder().build(), midnight(date(2025, 3, 1)), spikes={})
    res = seasonal_index(ctx, 1)
    si, ev = res["si"], res["evidence"]
    assert res["applied"] and ev["status"] == "Applied"
    assert q3(si[3]) == D("0.833") and si[12] == D("2.0") and si[6] == si[7] == 1
    assert q3(res["raw"][12]) == D("2.500")
    assert ev["valid_months"] == ["10 of 12 (window 1)"] and ev["windows_used"] == 1
    assert ev["years_of_history"] == "1 year(s) 2 month(s) (14 complete months)"
    assert ev["limited"] == ["Dec: raw value 2.500, limited to 2.000"]
    assert "Jun 2024: 0.5 in-stock days (needs 15)" in ev["missing_months"]
    assert "Jul 2024: 6.5 in-stock days (needs 15)" in ev["missing_months"]
    assert "No valid data in any window (factor 1.0): Jun, Jul" in ev["missing_months"]
    assert ev["known_as_of"] == midnight(date(2025, 3, 1)).isoformat() and ev["data"] == "actual"
    # The rate is seasonally adjusted: Feb 2025 sold 10 a day with SI(Feb) = 0.833 → adjusted 12.
    fc = forecast_variant(ctx, 1)
    assert q3(fc.evidence["rate"]["recent"]["rate_adjusted"]) == D("12.000")


def test_seasonal_settings():
    hist = _seasonal_builder().build()
    t = midnight(date(2025, 3, 1))
    res = seasonal_index(context(hist, t, CFG.model_copy(update={"seasonal_max": D(3)}), spikes={}), 1)
    assert q3(res["si"][12]) == D("2.500") and res["evidence"]["limited"] == []
    res = seasonal_index(context(hist, t, CFG.model_copy(update={"seasonal_min": D("0.9")}), spikes={}), 1)
    assert res["si"][3] == D("0.9")
    res = seasonal_index(context(hist, t, CFG.model_copy(update={"seasonal_min_month_days": 6}), spikes={}), 1)
    assert res["evidence"]["valid_months"] == ["11 of 12 (window 1)"]  # Jul (6.5 days) now valid
    res = seasonal_index(context(hist, t, CFG.model_copy(update={"seasonal_min_valid_months": 11}), spikes={}), 1)
    assert res["applied"] is False and res["evidence"]["status"].endswith("(10 of 12 valid months)")


def test_seasonal_index_insufficient_history_is_neutral():
    ctx = context(steady(n=200).build(), midnight(T0), spikes={})  # ~6 complete months
    res = seasonal_index(ctx, 1)
    assert res["applied"] is False and set(res["si"].values()) == {D(1)}
    assert res["evidence"]["status"].startswith("Neutral 1.0 – insufficient history")


def test_seasonal_index_uses_two_windows_with_24_months():
    ctx = context(steady(n=800).build(), midnight(T0), spikes={})
    ev = seasonal_index(ctx, 1)["evidence"]
    assert ev["windows_used"] == 2 and ev["valid_months"] == ["12 of 12 (window 1)", "12 of 12 (window 2)"]


# ---------- trend (§6.5) and indicators (§6.7) ----------


def _trend_ctx(recent, previous, cfg=CFG, end_stock=100):
    b = Builder().variant(1)
    start = T0 - timedelta(days=120)
    b.stock(1, start - timedelta(days=1), 100000, hour=6)
    for d in days(start, 120):
        b.sell(1, d, recent if d >= T0 - timedelta(days=28) else previous)
    b.move(1, at(T0 - timedelta(days=1), 22), -(100000 - (28 * recent + 92 * previous)) + end_stock)
    return context(b.build(), midnight(T0), cfg)


@pytest.mark.parametrize("recent,previous,t_raw,t,limited", [
    (12, 10, "1.2", "1.2", False), (20, 10, "2", "1.3", True), (5, 10, "0.5", "0.7", True)])
def test_trend(recent, previous, t_raw, t, limited):
    tr = forecast_variant(_trend_ctx(recent, previous), 1).evidence["trend"]
    assert (tr["t_raw"], tr["t"], tr["limited"]) == (D(t_raw), D(t), limited)


def test_trend_needs_evidence_and_respects_limits_setting():
    tr = forecast_variant(_trend_ctx(D("0.3"), D("0.3")), 1).evidence["trend"]
    assert (tr["t"], tr["note"]) == (D(1), "insufficient trend data")  # 8.4 units < 10
    cfg = CFG.model_copy(update={"trend_max": D("1.5"), "trend_min": D("0.4")})
    assert forecast_variant(_trend_ctx(20, 10, cfg), 1).t == D("1.5")
    assert forecast_variant(_trend_ctx(5, 10, cfg), 1).t == D("0.5")


def test_falling_demand_without_excess_stock():
    r = analyse_variant(_trend_ctx(5, 10), 1)
    assert r["indicators"]["falling_demand"]["flag"] is True and r["indicators"]["excess_stock"]["flag"] is False
    cfg = CFG.model_copy(update={"falling_threshold": D("0.4")})
    assert analyse_variant(_trend_ctx(5, 10, cfg), 1)["indicators"]["falling_demand"]["flag"] is False


def test_excess_stock_without_falling_demand():
    """r = 10, on hand 2000: look-ahead demand 600 + safety 70 = 670 → excess 1330, cover 2000 / 10 = 200 days."""
    r = analyse_variant(context(steady(end_stock=2000).build(), midnight(T0)), 1)
    ex = r["indicators"]["excess_stock"]
    assert (ex["flag"], ex["excess_units"], ex["days_of_cover"]) == (True, D(1330), D(200))
    assert r["indicators"]["falling_demand"]["flag"] is False and r["figures"]["recommended_qty"] == 0


def test_dead_stock():
    b = Builder().variant(1)
    b.stock(1, T0 - timedelta(days=200), 60)
    b.sell(1, T0 - timedelta(days=100), 10)
    hist = b.build()
    dead = analyse_variant(context(hist, midnight(T0)), 1)["indicators"]["dead_stock"]
    assert (dead["flag"], dead["last_sale"], dead["stock"]) == (True, T0 - timedelta(days=100), D(50))
    cfg = CFG.model_copy(update={"dead_stock_days": 120})
    assert analyse_variant(context(hist, midnight(T0), cfg), 1)["indicators"]["dead_stock"]["flag"] is False


# ---------- base rate, fallbacks and support (§6.2, §6.6) ----------


def test_rate_blend_and_window_settings():
    """Recent 28 days at 20, the 62 before at 10: rate28 = 20, rate90 = (560 + 620)/90 = 13.111;
    r = 0.6·20 + 0.4·13.111 = 17.244; weight 0.5 → 16.556; long window 60 → (560 + 320)/60 = 14.667 → 17.867;
    recent window 14 → 20 (unchanged) with rate90 unchanged."""
    def r(**ch):
        return q3(forecast_variant(_trend_ctx(20, 10, CFG.model_copy(update=ch)), 1).r)
    assert r() == D("17.244")
    assert r(recent_weight=D("0.5")) == D("16.556")
    assert r(long_days=60) == D("17.867")
    assert r(recent_days=14) == D("17.244")


def test_fallback_to_product_rate_with_share_and_weak_support():
    """A new variant (5 days) uses its product's rate × its share of product units (2/day of 12/day)."""
    b = steady(rate=10, vid=1)
    b.variant(2, product=1, cat=1)
    b.stock(2, T0 - timedelta(days=6), 100, hour=6)
    b.daily(2, T0 - timedelta(days=5), 5, 2)
    ctx = context(b.build(), midnight(T0))
    fc = forecast_variant(ctx, 2)
    assert fc.level == "product" and fc.evidence["share"] == D(10) / D(910)  # 10 of 910 units in 90 days
    r = analyse_variant(ctx, 2)
    assert r["support"]["level"] == "weak" and "weak support" in r["notes"][0]
    cfg = CFG.model_copy(update={"min_history_days": 4})
    assert forecast_variant(context(b.build(), midnight(T0), cfg), 2).level == "variant"


def test_no_rate_means_no_forecast_not_zero():
    b = Builder().variant(1)
    b.stock(1, T0 - timedelta(days=3), 10)
    r = analyse_variant(context(b.build(), midnight(T0)), 1)
    assert r["has_forecast"] is False and r["figures"]["r"] is None and r["forecast_level"] == "none"


def test_support_levels():
    ctx = context(steady().build(), midnight(T0))
    assert analyse_variant(ctx, 1)["support"]["level"] == "strong"
    for change in ({"support_strong_days": 100}, {"support_strong_units": 1000}):
        r = analyse_variant(context(steady().build(), midnight(T0), CFG.model_copy(update=change)), 1)
        assert r["support"]["level"] == "moderate" and r["support"]["reasons"]
    # Weeks alternating 5 and 15 a day: weekly CV = 35/70 = 0.5 → not < 0.5 → moderate; with max 0.6 → strong.
    b = Builder().variant(1)
    start = T0 - timedelta(days=112)
    b.stock(1, start - timedelta(days=1), 100000, hour=6)
    for d in days(start, 112):
        b.sell(1, d, 15 if ((T0 - d).days - 1) // 7 % 2 == 0 else 5)
    hist = b.build()
    assert analyse_variant(context(hist, midnight(T0)), 1)["support"]["level"] == "moderate"
    cfg = CFG.model_copy(update={"support_max_cv": D("0.6")})
    assert analyse_variant(context(hist, midnight(T0), cfg), 1)["support"]["level"] == "strong"


# ---------- backtest (§7) ----------


def test_metrics_hand_calculation():
    """(12,10), (8,10), (10,0): MAE = 14/3 = 4.667; WAPE = 14/20 = 0.7; bias = (2 − 2 + 10)/20 = 0.5."""
    m = metrics([(D(12), D(10)), (D(8), D(10)), (D(10), D(0))])
    assert m == {"n": 3, "mae": D("4.667"), "wape": D("0.700"), "bias": D("0.500")}
    assert metrics([]) == {"n": 0, "mae": None, "wape": None, "bias": None}


def test_backtest_origins_and_horizon_setting():
    hist = steady(n=60).build()
    today = T0 + timedelta(days=20)  # data from T0−61 (stock) … sales to T0−1
    o = backtest_origins(hist, CFG, today)
    assert o[0] == today - timedelta(days=14) and all(x - timedelta(days=28) >= T0 - timedelta(days=61) for x in o)
    assert backtest_origins(steady(n=20).build(), CFG, T0) == []  # insufficient history
    short = CFG.model_copy(update={"backtest_horizon_days": 7})
    assert backtest_origins(hist, short, today)[0] == today - timedelta(days=7)
    hist = steady(n=120).build()  # every window fully in stock at the origin
    spikes = compute_all(hist, CFG, T0 + timedelta(days=19))
    res = _run_backtest(hist, short, spikes, [T0 - timedelta(days=10)], None)
    s = res["samples"][0]
    assert (s["forecast"], s["actual"], s["baseline"]) == ("70", "70", "70")  # 10 a day × 7, steady
    assert res["groups"]["sufficient"]["model"]["n"] == 1 and res["groups"]["insufficient"]["model"]["n"] == 0


# ---------- no future leakage (§6.0) ----------


def _rich(seed_extra=False):
    b = Builder()
    steady(b=b, vid=1, product=1, cat=1)
    steady(b=b, vid=2, product=2, cat=2, rate=4, end_stock=10)
    b.supplier(1, "Alpha", lead=6, charge="200").supplier(2, "Beta")
    b.price(1, "50", T0 - timedelta(days=60), variant=1, moq="40")
    b.price(2, "48", T0 - timedelta(days=60), product=2)
    b.purchase(2, 1, T0 - timedelta(days=30), "47")
    b.ret(1, T0 - timedelta(days=4), 2)
    b.festival("Holi", T0 + timedelta(days=9), T0 + timedelta(days=10), at(T0 - timedelta(days=20)), pct=35)
    b.festival("Past", T0 - timedelta(days=40), T0 - timedelta(days=38), at(T0 - timedelta(days=60)), pct=20)
    b.order(1, 1, {1: (25, 0), 2: (8, 0)}, approved=at(T0 - timedelta(days=3)), expected=T0 + timedelta(days=2))
    b.sell(1, T0, 3, hour=10)  # today, before T
    return b


def _snapshot(hist, t):
    ctx = context(hist, t)
    rows = {c: {d: r.key() for d, r in rs.items() if d < ctx.d0} for c, rs in ctx.spikes.items()}
    return jsonable({"v1": analyse_variant(ctx, 1, historical=True), "v2": analyse_variant(ctx, 2, historical=True),
                     "spikes": rows})


def test_random_future_changes_never_change_a_forecast_at_t():
    """50 seeded random changes after T (sales, returns, movements, receipts, approvals, prices and calendar versions,
    including retrospective festival dates and supersessions) leave every result at T identical."""
    t = at(T0, 11)
    b = _rich()
    base = _snapshot(b.build(), t)
    rng = random.Random(20261215)
    for _ in range(50):
        when = at(T0 + timedelta(days=rng.randint(0, 40)), rng.randint(11, 23) if True else 0, rng.randint(1, 59))
        if when <= t:
            when = t + timedelta(minutes=1)
        kind = rng.choice(["sale", "return", "move", "fest", "retro_fest", "supersede", "price", "order", "receipt",
                           "purchase"])
        d = when.date()
        if kind == "sale":
            ts = when
            b.sales.append((ts, rng.choice([1, 2]), D(rng.randint(1, 30))))
        elif kind == "return":
            b.returns.append((when, rng.choice([1, 2]), D(rng.randint(1, 3))))
        elif kind == "move":
            b.move(rng.choice([1, 2]), when, rng.randint(-20, 50))
        elif kind == "fest":
            s = T0 + timedelta(days=rng.randint(-60, 60))
            b.festival(f"F{rng.randint(1, 5)}", s, s + timedelta(days=2), when, pct=rng.randint(-50, 200))
        elif kind == "retro_fest":
            s = T0 - timedelta(days=rng.randint(1, 100))
            b.festival("Diwali", s, s + timedelta(days=3), when, pct=rng.randint(0, 100), cats=(1,))
        elif kind == "supersede":
            i = rng.randrange(len(b.festivals))
            f = b.festivals[i]
            if f.superseded_at is None:
                b.festivals[i] = replace(f, superseded_at=when)
                b.festival(f.name, f.start_date, f.end_date, when, pct=rng.randint(0, 90), lineage=f.lineage_id,
                           active=rng.random() > 0.5)
        elif kind == "price":
            b.price(rng.choice([1, 2]), rng.randint(10, 90), T0 - timedelta(days=rng.randint(0, 50)),
                    variant=rng.choice([1, 2]), recorded=when)
        elif kind == "order":
            b.order(100 + rng.randint(0, 10 ** 6), rng.choice([1, 2]), {rng.choice([1, 2]): (rng.randint(1, 40), 0)},
                    approved=when, expected=d)
        elif kind == "receipt":
            b.orders[0].receipts.append((when, d, {1: D(rng.randint(1, 5))}))
        else:
            b.purchase(rng.choice([1, 2]), rng.choice([1, 2]), d, rng.randint(5, 80), created=when)
        assert _snapshot(b.build(), t) == base, kind


# ---------- every configurable value has a test ----------

CONFIG_COVERAGE = {
    "recent_days": ["test_rate_blend_and_window_settings"],
    "long_days": ["test_rate_blend_and_window_settings"],
    "recent_weight": ["test_rate_blend_and_window_settings"],
    "min_history_days": ["test_fallback_to_product_rate_with_share_and_weak_support"],
    "trend_min": ["test_trend_needs_evidence_and_respects_limits_setting"],
    "trend_max": ["test_trend_needs_evidence_and_respects_limits_setting"],
    "seasonal_min": ["test_seasonal_settings"],
    "seasonal_max": ["test_seasonal_settings"],
    "seasonal_min_valid_months": ["test_seasonal_settings"],
    "seasonal_min_month_days": ["test_seasonal_settings"],
    "falling_threshold": ["test_falling_demand_without_excess_stock"],
    "dead_stock_days": ["test_dead_stock"],
    "evidence_units": ["test_replenishment_calendar.test_below_evidence_threshold_falls_back_to_configured"],
    "partial_day_weight": ["test_stock_weights"],
    "spike_mad_k": ["test_replenishment_spikes.test_spike_settings_change_the_result"],
    "spike_min_multiple": ["test_replenishment_spikes.test_spike_settings_change_the_result"],
    "spike_min_units": ["test_replenishment_spikes.test_spike_settings_change_the_result"],
    "spike_persist_days": ["test_replenishment_spikes.test_spike_settings_change_the_result"],
    "spike_persist_window": ["test_replenishment_spikes.test_spike_settings_change_the_result"],
    "spike_lookback_days": ["test_replenishment_spikes.test_spike_settings_change_the_result"],
    "spike_min_lookback_days": ["test_replenishment_spikes.test_spike_settings_change_the_result"],
    "review_days": ["test_planning_settings_change_quantity"],
    "safety_days": ["test_planning_settings_change_quantity"],
    "lookahead_days": ["test_planning_settings_change_quantity"],
    "urgency_high_days": ["test_urgency_high_days_setting"],
    "backtest_horizon_days": ["test_backtest_origins_and_horizon_setting"],
    "default_lead_time_days": ["test_default_lead_time_used_and_labelled_when_supplier_has_none"],
    "price_max_age_days": ["test_replenishment_suppliers.test_purchase_history_age_limit"],
    "min_on_time_orders": ["test_replenishment_suppliers.test_tie_breaks_in_order"],
    "support_strong_days": ["test_support_levels"],
    "support_strong_units": ["test_support_levels"],
    "support_max_cv": ["test_support_levels"],
    "transfer_days": ["test_replenishment_transfers.test_transfer_days_setting_changes_arrival_and_feasibility"],
}


def test_every_setting_has_an_effect_test():
    assert set(CONFIG_COVERAGE) == set(ReplenishmentConfig.model_fields)
    for tests in CONFIG_COVERAGE.values():
        for ref in tests:
            mod, _, name = ref.rpartition(".")
            module = importlib.import_module(f"tests.{mod}") if mod else importlib.import_module(__name__)
            assert callable(getattr(module, name, None)), ref
