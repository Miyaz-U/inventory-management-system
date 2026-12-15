"""R2: festival calendar point-in-time rules (plan §5, views A and B) — Examples 2 and 3 and their regression tests."""

from datetime import date, timedelta
from decimal import Decimal

from app.schemas.replenishment import ReplenishmentConfig
from app.services.replenishment import (
    RETRO_LABEL,
    _rate_for,
    _run_backtest,
    analyse_variant,
    forecast_variant,
    jsonable,
    planning_window,
    seasonal_index,
)
from app.services.spike_detection import compute_all, q3
from tests.rp_builder import Builder, at, context, days, midnight

D = Decimal
CFG = ReplenishmentConfig()
NOV = lambda d: date(2025, 11, d)  # noqa: E731
OCT = lambda d: date(2025, 10, d)  # noqa: E731


def _kurtas(start: date, festival_qty: int, until: date) -> Builder:
    """10 a day from `start`, `festival_qty` a day on 20–24 Oct, 10 a day after, up to and including `until`."""
    b = Builder().variant(1)
    b.stock(1, start - timedelta(days=1), 100000, hour=6)  # stocked the day before, so day 1 is fully in stock
    for d in days(start, (until - start).days + 1):
        b.sell(1, d, festival_qty if OCT(20) <= d <= OCT(24) else 10)
    return b


def _diwali(b: Builder, recorded_day: date = NOV(15)):
    return b.festival("Diwali", OCT(20), OCT(24), recorded=at(recorded_day, 10))


def _samples(result):
    return [(s["forecast"], s["actual"]) for s in result["samples"]]


# ---------- Example 2: festival entered after the fact (history from 4 Oct, so only 28 days of data) ----------


def test_example2_point_in_time_vs_retrospective():
    b = _kurtas(OCT(4), 30, NOV(19))
    _diwali(b)
    hist = b.build()
    spikes = compute_all(hist, CFG, NOV(19))
    pit = _run_backtest(hist, CFG, spikes, [NOV(1)], None)
    retro = _run_backtest(hist, CFG, spikes, [NOV(1)], at(NOV(20), 9))
    # T = 1 Nov, nothing in the calendar known. 28-day rate = (23×10 + 5×30) / 28 = 13.571429 (× 14 = 190.0, the
    # plan's 28-day-only figure). The 90-day window also holds 3 Oct (stock arrived: partly in stock, weight 0.5,
    # 0 units): 380 / 28.5 = 13.333333. r = 0.6·13.571429 + 0.4·13.333333 = 13.476190; t = 1 (no earlier period);
    # forecast = 13.476190 × 14 = 188.666667; actual 140; error +48.667 (bias 48.667/140 = 0.348).
    ctx = context(hist, midnight(NOV(1)), spikes=spikes)
    rate = forecast_variant(ctx, 1).evidence["rate"]
    assert q3(rate["recent"]["rate"]) == D("13.571") and q3(rate["recent"]["rate"] * 14) == D("190.000")
    assert q3(rate["long"]["rate"]) == D("13.333")
    assert _samples(pit) == [("188.666667", "140")]
    assert pit["groups"]["all"]["model"]["mae"] == "48.667" and pit["groups"]["all"]["model"]["bias"] == "0.348"
    # Retrospective (today's calendar excludes 20–24 Oct): 28-day 230/23 = 10, 90-day 230/23.5 = 9.787234,
    # r = 9.914894 → 138.808511. Reported separately, never in the point-in-time figures.
    assert _samples(retro) == [("138.808511", "140")]


# ---------- Example 3: with 56+ days of history, so spike detection runs ----------


def _ex3(with_entry: bool, recorded_day: date = NOV(15)):
    b = _kurtas(date(2025, 7, 1), 40, NOV(30))
    if with_entry:
        _diwali(b, recorded_day)
    return b.build()


def test_retrospective_festival_does_not_rewrite_frozen_spikes():
    before = compute_all(_ex3(False), CFG, NOV(14))[1]
    after = compute_all(_ex3(True), CFG, NOV(30))[1]
    assert [(after[d].classification, after[d].adjusted) for d in days(OCT(20), 5)] == [
        ("isolated_spike", D(30)), ("isolated_spike", D(30)), ("confirmed_change", D(40)),
        ("confirmed_change", D(40)), ("confirmed_change", D(40))]
    assert all(after[d].key() == r.key() for d, r in before.items())  # every row up to 14 Nov identical


def test_retrospective_festival_cannot_leak_into_earlier_forecast():
    """T = 1 Nov, run before and after the 15 Nov entry: identical, complete result."""
    results = []
    for with_entry in (False, True):
        ctx = context(_ex3(with_entry), midnight(NOV(1)))
        results.append(jsonable(analyse_variant(ctx, 1, historical=True)))
    assert results[0] == results[1]
    r = results[0]
    # rate(28) = (23×10 + 30+30+40+40+40) / 28 = 410/28; rate(90) = (85×10 + 180) / 90 = 1030/90;
    # r = 0.6·14.642857 + 0.4·11.444444 = 13.363492; t_raw = 14.642857/10 → limited to 1.3.
    assert q3(D(r["rate"]["recent"]["rate"])) == D("14.643") and q3(D(r["rate"]["long"]["rate"])) == D("11.444")
    assert q3(D(r["figures"]["r"])) == D("13.363")
    assert (q3(D(r["trend"]["t_raw"])), r["trend"]["t"], r["trend"]["limited"]) == (D("1.464"), "1.3", True)
    ctx = context(_ex3(True), midnight(NOV(1)))
    fc = forecast_variant(ctx, 1)
    assert q3(fc.total(NOV(1), NOV(14), NOV(1))) == D("243.216")  # 13.363492 × 1.3 × 14
    # The 28-day component alone gives the plan's 205.0 (= 410/28 × 14).
    assert q3(fc.evidence["rate"]["recent"]["rate"] * 14) == D("205.000")


def test_live_plan_after_recording_excludes_festival_days():
    ctx = context(_ex3(True), at(NOV(16), 9))
    r = analyse_variant(ctx, 1)
    assert r["rate"]["recent"]["units"] == D(230) and r["rate"]["recent"]["days_in_stock"] == 23
    assert r["figures"]["r"] == D(10) and r["trend"]["t"] == 1
    ev = {e["day"]: e for e in r["spike_evidence"]}
    assert ev[OCT(20)]["class"] == "isolated_spike" and ev[OCT(22)]["class"] == "confirmed_change"
    assert ev[OCT(20)]["excluded"] == ["Diwali, recorded 2025-11-15"] and ev[OCT(20)]["frozen"] is True
    assert q3(forecast_variant(ctx, 1).total(NOV(16), NOV(29), NOV(16))) == D("140.000")


def test_retrospective_report_is_separate_and_labelled():
    hist = _ex3(True)
    spikes = compute_all(hist, CFG, NOV(29))
    pit = _run_backtest(hist, CFG, spikes, [NOV(1)], None)
    retro = _run_backtest(hist, CFG, spikes, [NOV(1)], at(NOV(30), 9))
    assert _samples(retro) == [("140", "140")]
    assert _samples(pit)[0][0] == "243.215556"  # point-in-time figure is unaffected by the retrospective one
    assert "not evidence of live-forecast accuracy" in RETRO_LABEL


def test_calendar_versions_after_t_ignored():
    """% edited on 20 Nov and entry deactivated on 25 Nov: a 16 Nov plan keeps 40%; 21 Nov uses 60%; 26 Nov none."""
    b = _kurtas(date(2025, 7, 1), 10, NOV(30))
    v1 = b.festival("Wedding season", date(2025, 12, 1), date(2025, 12, 10), at(NOV(10), 9), pct=40,
                    superseded=at(NOV(20), 9))
    b.festival("Wedding season", date(2025, 12, 1), date(2025, 12, 10), at(NOV(20), 9), pct=60,
               superseded=at(NOV(25), 9), lineage=v1.lineage_id)
    b.festival("Wedding season", date(2025, 12, 1), date(2025, 12, 10), at(NOV(25), 9), pct=60, active=False,
               lineage=v1.lineage_id)
    hist = b.build()

    def u(day):
        return forecast_variant(context(hist, at(NOV(day), 12)), 1).u_by_day.get(date(2025, 12, 1), (D(1),))[0]

    assert (u(16), u(21), u(26)) == (D("1.4"), D("1.6"), D(1))


def test_calendar_changes_do_not_change_base_rate():
    """Changing a future entry's % changes u, never r (calendar effects enter only through u)."""
    b1 = _kurtas(date(2025, 7, 1), 10, NOV(30))
    b1.festival("Sale", date(2025, 12, 5), date(2025, 12, 6), at(NOV(1), 9), pct=20)
    b2 = _kurtas(date(2025, 7, 1), 10, NOV(30))
    b2.festival("Sale", date(2025, 12, 5), date(2025, 12, 6), at(NOV(1), 9), pct=80)
    f1, f2 = (forecast_variant(context(b.build(), at(NOV(20), 9)), 1) for b in (b1, b2))
    assert f1.r == f2.r == D(10) and f1.u_by_day[date(2025, 12, 5)][0] == D("1.2")
    assert f2.u_by_day[date(2025, 12, 5)][0] == D("1.8")


# ---------- calendar factor u ----------


def _steady(d0: date, n: int = 120, rate: int = 10, end_stock: int = 100, start: date | None = None) -> Builder:
    b = Builder().variant(1)
    start = start or d0 - timedelta(days=n)
    total = (d0 - start).days
    b.stock(1, start, total * rate + end_stock, hour=6)
    b.daily(1, start, total, rate)
    return b


T0 = date(2026, 3, 2)


def test_overlapping_entries_use_largest_change_not_product():
    b = _steady(T0)
    b.festival("A", T0 + timedelta(days=5), T0 + timedelta(days=6), at(T0 - timedelta(days=1)), pct=40)
    b.festival("B", T0 + timedelta(days=5), T0 + timedelta(days=5), at(T0 - timedelta(days=1)), pct=20)
    fc = forecast_variant(context(b.build(), at(T0, 9)), 1)
    assert fc.u_by_day[T0 + timedelta(days=5)][0] == D("1.4")
    assert fc.demand(T0 + timedelta(days=5), T0) == D("14.0")  # 10 × 1 × 1 × 1.4, not 10 × 1.68


def test_historical_evidence_beats_configured_assumption():
    """Previous 'Pongal' (3 days at 20 a day vs a 10-a-day baseline, all in stock): uplift = (60/3)/(280/28) = 2.0."""
    start = T0 - timedelta(days=400)
    b = Builder().variant(1)
    b.stock(1, start, 100000, hour=6)
    prev = T0 - timedelta(days=360)
    for d in days(start, 400):
        b.sell(1, d, 20 if prev <= d <= prev + timedelta(days=2) else 10)
    b.festival("Pongal", prev, prev + timedelta(days=2), at(prev - timedelta(days=30)), pct=10)
    b.festival("Pongal", T0 + timedelta(days=5), T0 + timedelta(days=7), at(T0 - timedelta(days=10)), pct=50)
    fc = forecast_variant(context(b.build(), at(T0, 9)), 1)
    eff = fc.u_by_day[T0 + timedelta(days=5)][1][0]
    assert eff["source"] == "historical evidence" and eff["u"] == D(2)


def test_below_evidence_threshold_falls_back_to_configured():
    start = T0 - timedelta(days=400)
    b = Builder().variant(1)
    b.stock(1, start, 100000, hour=6)
    prev = T0 - timedelta(days=360)
    for d in days(start, 400):
        b.sell(1, d, 3 if prev <= d <= prev + timedelta(days=2) else 1)  # 9 units < 10
    b.festival("Pongal", prev, prev + timedelta(days=2), at(prev - timedelta(days=30)))
    b.festival("Pongal", T0 + timedelta(days=5), T0 + timedelta(days=7), at(T0 - timedelta(days=10)), pct=50)
    eff = forecast_variant(context(b.build(), at(T0, 9)), 1).u_by_day[T0 + timedelta(days=5)][1][0]
    assert eff["source"] == "configured assumption" and eff["u"] == D("1.5")
    # The evidence threshold is configurable: with 9 units allowed, history wins (9/3 ÷ 1 = 3.0).
    cfg = CFG.model_copy(update={"evidence_units": 9})
    eff = forecast_variant(context(b.build(), at(T0, 9), cfg), 1).u_by_day[T0 + timedelta(days=5)][1][0]
    assert eff["source"] == "historical evidence" and eff["u"] == D(3)


def test_entry_without_evidence_or_percentage_makes_no_adjustment():
    b = _steady(T0)
    b.festival("Local fair", T0 + timedelta(days=3), T0 + timedelta(days=3), at(T0 - timedelta(days=1)))
    fc = forecast_variant(context(b.build(), at(T0, 9)), 1)
    assert T0 + timedelta(days=3) not in fc.u_by_day
    assert fc.evidence["festivals"][0]["source"].startswith("no adjustment")


def test_regional_and_category_relevance_and_simulated_entries():
    b = _steady(T0)  # store state KA, category 1
    rec = at(T0 - timedelta(days=1))
    b.festival("Onam", T0 + timedelta(days=2), T0 + timedelta(days=2), rec, pct=50, states=("KL",))
    b.festival("Ugadi", T0 + timedelta(days=3), T0 + timedelta(days=3), rec, pct=30, states=("KA", "TS"))
    b.festival("Shoes week", T0 + timedelta(days=4), T0 + timedelta(days=4), rec, pct=30, cats=(2,))
    b.festival("Demo festival (simulated)", T0 + timedelta(days=5), T0 + timedelta(days=5), rec, pct=90,
               simulated=True)
    hist = b.build()
    u = forecast_variant(context(hist, at(T0, 9)), 1).u_by_day
    assert set(u) == {T0 + timedelta(days=3)}  # only Ugadi applies to a Karnataka store's category 1
    hist.demo_info = {"simulated": True}  # simulated entries apply only to simulated data
    u = forecast_variant(context(hist, at(T0, 9)), 1).u_by_day
    assert u[T0 + timedelta(days=5)][0] == D("1.9")


def test_festival_extends_planning_window_and_sets_order_by():
    """Festival starting in 20 days, prep 5, lead time 5: order-by = start − 10 = day 10 ≤ review (14) → the window
    (normally 5 + 14 = 19 days) extends to the festival's end. A festival 40 days out does not extend it."""
    b = _steady(T0)
    b.supplier(1, "Alpha", lead=5).price(1, "50", T0 - timedelta(days=30), variant=1)
    b.festival("Wedding", T0 + timedelta(days=20), T0 + timedelta(days=24), at(T0 - timedelta(days=1)), pct=50,
               prep=5)
    b.festival("Later", T0 + timedelta(days=40), T0 + timedelta(days=41), at(T0 - timedelta(days=1)), pct=50)
    ctx = context(b.build(), at(T0, 9))
    end, reasons = planning_window(ctx, 1, 5)
    assert end == T0 + timedelta(days=24) and reasons == [f"extended to the end of Wedding ({T0 + timedelta(days=24)})"]
    r = analyse_variant(ctx, 1)
    # 100 on hand at 10 a day: below zero on day 10 (100 − 110). Required arrival = min(stock-out, start − prep).
    assert r["stock_out"]["stock_out_date"] == T0 + timedelta(days=10)
    assert r["required_arrival"] == T0 + timedelta(days=10)  # stock-out (day 10) is earlier than start − prep (15)
    assert r["order_by"] == T0 + timedelta(days=5)  # min(stock-out − 5, start − prep − 5) = min(day 5, day 10)


def test_seasonal_index_ignores_calendar_days_known_at_t():
    """Calendar days are excluded from seasonal month rates using view B (calendar known at T)."""
    b = _steady(T0, n=500)
    hist = b.build()
    si = seasonal_index(context(hist, at(T0, 9)), 1)
    assert si["applied"] and all(v == 1 for v in si["si"].values())
    assert si["evidence"]["windows_used"] == 1 and _rate_for is not None


# ---------- simulated (fictional demo) festival entries: never evidence, never in actual or mixed data ----------

SIM_ONLY = {"simulated": True}  # demo data with no real sales recorded since seeding


def _mixed(real_from: date) -> dict:
    """Demo data seeded at midnight before `real_from`; every sale from then on is real business data."""
    return {"simulated": True, "seeded_at": midnight(real_from).isoformat()}


def _pongal_history(past_simulated: bool, future_simulated: bool = False) -> Builder:
    """Same sales as `test_historical_evidence_beats_configured_assumption` (a past occurrence that would give 2.0)."""
    start = T0 - timedelta(days=400)
    b = Builder().variant(1)
    b.stock(1, start, 100000, hour=6)
    prev = T0 - timedelta(days=360)
    for d in days(start, 400):
        b.sell(1, d, 20 if prev <= d <= prev + timedelta(days=2) else 10)
    b.festival("Pongal", prev, prev + timedelta(days=2), at(prev - timedelta(days=30)), pct=10,
               simulated=past_simulated)
    b.festival("Pongal", T0 + timedelta(days=5), T0 + timedelta(days=7), at(T0 - timedelta(days=10)), pct=50,
               simulated=future_simulated)
    return b


def _effect(hist, t=None):
    fc = forecast_variant(context(hist, t or at(T0, 9)), 1)
    hit = fc.u_by_day.get(T0 + timedelta(days=5))
    return (hit[0], hit[1][0]) if hit else (None, None)


def test_simulated_past_festival_is_never_historical_evidence():
    """The same sales give 2.0 from a real past entry; from a simulated past entry they never do, in simulated-only,
    mixed or actual data — the real future entry falls back to its configured +50 %."""
    real = _pongal_history(past_simulated=False).build()
    assert _effect(real)[1]["source"] == "historical evidence" and _effect(real)[0] == D(2)
    for demo in (None, SIM_ONLY, _mixed(T0 - timedelta(days=5))):
        hist = _pongal_history(past_simulated=True).build()
        hist.demo_info = demo
        u, eff = _effect(hist)
        assert (u, eff["source"], eff["evidence"]) == (D("1.5"), "configured assumption", None), demo


def test_simulated_future_festival_applies_only_to_purely_simulated_data():
    """A fictional +90 % demo entry: applied (and labelled simulated) only while the data is purely simulated."""
    def build(demo):
        b = _steady(T0)
        b.festival("Demo festival (simulated)", T0 + timedelta(days=5), T0 + timedelta(days=5),
                   at(T0 - timedelta(days=20)), pct=90, simulated=True)
        hist = b.build()
        hist.demo_info = demo
        return hist

    u, eff = _effect(build(SIM_ONLY))
    assert u == D("1.9") and eff["simulated"] is True
    assert eff["source"] == "configured assumption (simulated demo entry)"
    for demo in (None, _mixed(T0 - timedelta(days=5))):  # actual, mixed
        hist = build(demo)
        assert _effect(hist) == (None, None)
        assert forecast_variant(context(hist, at(T0, 9)), 1).evidence["festivals"] == []
    # A real entry is unaffected by the data label.
    for demo in (None, SIM_ONLY, _mixed(T0 - timedelta(days=5))):
        b = _steady(T0)
        b.festival("Holi", T0 + timedelta(days=5), T0 + timedelta(days=5), at(T0 - timedelta(days=20)), pct=40)
        hist = b.build()
        hist.demo_info = demo
        assert _effect(hist)[0] == D("1.4")


def test_simulated_past_festival_days_excluded_only_from_simulated_rates():
    """View B: simulated festival days are removed from the base rate only when the data is purely simulated;
    in actual or mixed data they are ordinary days."""
    def rate(demo):
        b = _steady(T0, rate=10)
        for d in days(T0 - timedelta(days=10), 2):
            b.sell(1, d, 30)  # 2 extra-busy days (40 that day)
        b.festival("Demo fair (simulated)", T0 - timedelta(days=10), T0 - timedelta(days=9),
                   at(T0 - timedelta(days=60)), pct=100, simulated=True)
        hist = b.build()
        hist.demo_info = demo
        return forecast_variant(context(hist, at(T0, 9), spikes={}), 1).evidence["rate"]["recent"]

    sim = rate(SIM_ONLY)
    assert (sim["units"], sim["days_in_stock"]) == (D(260), D(26))  # festival days excluded → 10 a day
    for demo in (None, _mixed(T0 - timedelta(days=5))):
        r = rate(demo)
        assert (r["units"], r["days_in_stock"]) == (D(340), D(28)), demo  # 280 + 60 extra, all 28 days


def test_mixed_data_label_is_point_in_time():
    """Real sales start on T0−5. A forecast at T0−8 (data still purely simulated) uses the simulated entry; one at T0
    (mixed) does not. Adding real sales after T0−8 never changes the earlier forecast."""
    def build(extra_real_sale: bool):
        b = _steady(T0)
        b.festival("Demo festival (simulated)", T0 + timedelta(days=5), T0 + timedelta(days=5),
                   at(T0 - timedelta(days=20)), pct=90, simulated=True)
        if extra_real_sale:
            b.sell(1, T0 - timedelta(days=6), 1, hour=18)  # real (after seeding), still after the earlier T
        hist = b.build()
        hist.demo_info = _mixed(T0 - timedelta(days=5))
        return hist

    early = at(T0 - timedelta(days=8), 9)
    hist = build(False)
    assert hist.data_label(early) == "simulated" and hist.data_label(at(T0, 9)) == "mixed"
    assert _effect(hist, early)[0] == D("1.9")
    assert _effect(hist, at(T0, 9)) == (None, None)
    before = jsonable(analyse_variant(context(hist, early), 1, historical=True))
    hist2 = build(True)
    hist2.demo_info = {"simulated": True, "seeded_at": midnight(T0 - timedelta(days=7)).isoformat()}
    assert hist2.data_label(early) == "simulated"
    assert jsonable(analyse_variant(context(hist2, early), 1, historical=True)) == before


def test_spike_rows_treat_simulated_festival_as_calendar_only_while_data_is_simulated():
    """Frozen rows: a simulated festival day classified while the data was purely simulated is 'calendar' and stays
    so; once real sales exist, a later simulated festival day is classified like any other day."""
    b = _steady(T0, n=120)
    sim_day, real_day = T0 - timedelta(days=20), T0 - timedelta(days=3)
    for d in (sim_day, real_day):
        b.festival("Demo fair (simulated)", d, d, at(T0 - timedelta(days=60)), simulated=True)
    hist = b.build()
    hist.demo_info = _mixed(T0 - timedelta(days=5))
    rows = compute_all(hist, CFG, T0 - timedelta(days=1))[1]
    assert rows[sim_day].classification == "calendar"
    assert rows[real_day].classification == "normal"
    hist.demo_info = None  # actual data: never calendar
    rows = compute_all(hist, CFG, T0 - timedelta(days=1))[1]
    assert rows[sim_day].classification == rows[real_day].classification == "normal"
