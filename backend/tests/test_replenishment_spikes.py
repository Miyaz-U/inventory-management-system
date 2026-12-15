"""R2: frozen, forward-safe spike classification (plan §6.4, calendar view A) — hand-calculated examples."""

from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.schemas.replenishment import ReplenishmentConfig
from app.services.replenishment import _rate_for, seasonal_index
from app.services.spike_detection import cap_level, classify_days, compute_all, q3
from tests.rp_builder import Builder, at, context, days, midnight

D = Decimal
CFG = ReplenishmentConfig()
NO_CAL = lambda day, as_of: False  # noqa: E731


def classify(values: list, cfg=CFG, is_calendar=NO_CAL):
    start = date(2025, 1, 1)
    ds = days(start, len(values))
    return classify_days(ds, {d: D(str(v)) for d, v in zip(ds, values, strict=True)}, is_calendar, cfg), ds


# ---------- Example 1: sustained increase (plan §6.4 table) ----------

EX1 = [10] * 56 + [25, 40, 40, 40, 40]  # D0 = 25, D1..D4 = 40


def test_example1_table():
    rows, ds = classify(EX1)
    d0 = ds[56]
    expect = [  # (gross, C, exceeded, count, class, adjusted)
        (25, 30, False, 0, "normal", 25),
        (40, 30, True, 1, "isolated_spike", 30),
        (40, 30, True, 2, "isolated_spike", 30),
        (40, 30, True, 3, "confirmed_change", 40),
        (40, 30, True, 4, "confirmed_change", 40),
    ]
    for i, (g, c, ex, n, cls, adj) in enumerate(expect):
        r = rows[d0 + timedelta(days=i)]
        assert (r.gross, r.cap, r.exceeded, r.count, r.classification, r.adjusted) == (
            D(g), D(c), ex, n, cls, D(adj)), f"D{i}"
    # The first 28 days have fewer than 28 look-back days: detection skipped, adjusted = gross.
    assert rows[ds[0]].classification == "skipped" and rows[ds[27]].classification == "skipped"
    assert rows[ds[28]].classification == "normal"


@pytest.mark.parametrize("day,sigma", [(1, "0.336"), (2, "0.783"), (3, "1.231"), (4, "1.902")])
def test_example1_sigma_uses_mean_deviation_when_mad_is_zero(day, sigma):
    """MAD = 0 on D1–D4, so σ̂ = 1.2533 × mean |x − m| (15/56, 35/56, 55/56, 85/56)."""
    rows, ds = classify(EX1)
    d = ds[56 + day]
    look = [rows[d - timedelta(days=i)].adjusted for i in range(56, 0, -1)]
    c, m, mad, s = cap_level(look, CFG)
    assert (m, mad, q3(s), c) == (D(10), D(0), D(sigma), D(30))


def _steady_history(values: list, start: date):
    b = Builder().variant(1)
    b.stock(1, start, 100000, hour=6)
    for d, v in zip(days(start, len(values)), values, strict=True):
        b.sell(1, d, v)
    return b.build()


def test_example1_rates_at_d3_and_d5():
    """Start of D3: D1, D2 capped at 30 (unconfirmed): 25×10 + 25 + 30 + 30 = 335 / 28 = 11.964.
    Start of D5: D1, D2 still 30 (never rewritten), D3, D4 at 40: 23×10 + 25 + 60 + 80 = 395 / 28 = 14.107."""
    start = date(2025, 1, 1)
    hist = _steady_history(EX1, start)
    d0 = start + timedelta(days=56)
    neutral = {k: D(1) for k in range(1, 13)}
    for offset, units, rate in ((3, "335", "11.964"), (5, "395", "14.107")):
        ctx = context(hist, midnight(d0 + timedelta(days=offset)))
        res = _rate_for(ctx, ctx.series(("v", 1), [1], 1), neutral)
        assert res["recent"]["units"] == D(units) and res["recent"]["days_in_stock"] == 28
        assert q3(res["recent"]["rate"]) == D(rate)
        assert seasonal_index(ctx, 1)["applied"] is False  # neutral SI: rate_adjusted == rate
        assert q3(res["recent"]["rate_adjusted"]) == D(rate)


# ---------- zero MAD and minimum floors ----------


def test_all_zero_sales():
    rows, ds = classify([0] * 56 + [0, 5, 6])
    d = ds[56]
    assert (rows[d].cap, rows[d].classification) == (D(5), "normal")  # C = max(0, 0, 0 + 5)
    assert rows[d + timedelta(days=1)].classification == "normal"  # 5 is not > 5
    six = rows[d + timedelta(days=2)]
    assert (six.classification, six.adjusted) == ("isolated_spike", D(5))


def test_identical_daily_sales():
    rows, ds = classify([4] * 56 + [5, 12, 13])
    d = ds[56]
    assert (rows[d].cap, rows[d].classification) == (D(12), "normal")  # C = max(4, 12, 9); 5 not a spike
    assert rows[d + timedelta(days=1)].classification == "normal"  # 12 = C
    assert (rows[d + timedelta(days=2)].classification, rows[d + timedelta(days=2)].adjusted) == (
        "isolated_spike", D(12))


def test_one_isolated_high_day():
    """Look-back alternates 2 and 6: m = 4, MAD = 2, σ̂ = 2.9652, C = max(4 + 3.5·2.9652, 12, 9) = 14.378."""
    rows, ds = classify([2, 6] * 28 + [30, 14])
    hi = rows[ds[56]]
    assert (hi.cap, hi.classification, hi.adjusted) == (D("14.378"), "isolated_spike", D("14.378"))
    assert rows[ds[57]].classification == "normal"


def test_genuine_high_period_confirmed_from_third_day():
    rows, ds = classify([10] * 56 + [40] * 7)
    classes = [rows[d].classification for d in ds[56:]]
    assert classes[:3] == ["isolated_spike", "isolated_spike", "confirmed_change"]
    assert all(c == "confirmed_change" for c in classes[3:])


@pytest.mark.parametrize("value,cls", [("30", "normal"), ("30.001", "isolated_spike")])
def test_minimum_multiple_boundary(value, cls):
    rows, ds = classify([10] * 56 + [value])
    assert rows[ds[56]].cap == D(30) and rows[ds[56]].classification == cls


@pytest.mark.parametrize("value,cls", [("7", "normal"), ("8", "isolated_spike")])
def test_minimum_units_boundary(value, cls):
    rows, ds = classify([2] * 56 + [value])  # C = max(2, 6, 7) = 7: the +5 floor dominates
    assert rows[ds[56]].cap == D(7) and rows[ds[56]].classification == cls


def test_spike_settings_change_the_result():
    """spike_min_multiple, spike_min_units, spike_mad_k, spike_persist_days/window and look-back lengths."""
    base = [10] * 56 + [25]
    assert classify(base, CFG.model_copy(update={"spike_min_multiple": D("2")}))[0][
        date(2025, 1, 1) + timedelta(days=56)].classification == "isolated_spike"  # C = max(10, 20, 15) = 20
    rows, ds = classify([2] * 56 + [8], CFG.model_copy(update={"spike_min_units": D("6")}))
    assert rows[ds[56]].classification == "normal"  # C = max(2, 6, 8) = 8
    rows, ds = classify([2, 6] * 28 + [12], CFG.model_copy(update={"spike_mad_k": D("1"), "spike_min_multiple": D("1.5")}))
    assert rows[ds[56]].cap == D("9.000")  # max(4 + 2.9652, 6, 9) = 9
    rows, ds = classify([10] * 56 + [40] * 3, CFG.model_copy(update={"spike_persist_days": 2}))
    assert [rows[d].classification for d in ds[56:]] == ["isolated_spike", "confirmed_change", "confirmed_change"]
    rows, ds = classify([10] * 56 + [40, 0, 0, 40, 40], CFG.model_copy(update={"spike_persist_window": 3}))
    assert rows[ds[60]].classification == "isolated_spike"  # only 2 exceedances in the last 3 days
    rows, ds = classify([10] * 30, CFG.model_copy(update={"spike_min_lookback_days": 29}))
    assert rows[ds[28]].classification == "skipped" and rows[ds[29]].classification == "normal"
    rows, ds = classify([0] * 20 + [10] * 40, CFG.model_copy(update={"spike_lookback_days": 30,
                                                                       "spike_min_lookback_days": 28}))
    assert rows[ds[59]].cap == D(30)  # only the last 30 days (all 10) are in the look-back


# ---------- forward safety and freezing ----------


def test_classification_never_reads_later_days():
    """Changing any later day never changes an earlier row; recomputing gives identical rows."""
    values = [10] * 56 + [25, 40, 40, 40, 40, 12, 9]
    rows, ds = classify(values)
    for cut in range(56, len(values)):
        changed = values[:cut] + [999] * (len(values) - cut)
        rows2, _ = classify(changed)
        for d in ds[:cut]:
            assert rows2[d].key() == rows[d].key()
    rows3, _ = classify(values)
    assert [rows3[d].key() for d in ds] == [rows[d].key() for d in ds]


def test_incremental_freezing_equals_full_rebuild():
    values = [10] * 60 + [40] * 5 + [10] * 10
    full, ds = classify(values)
    first, _ = classify(values[:62])
    prior = {d: first[d] for d in ds[:62]}
    cont = classify_days(ds[62:], {d: D(v) for d, v in zip(ds, values, strict=True)}, NO_CAL, CFG, prior)
    assert [cont[d].key() for d in ds] == [full[d].key() for d in ds]


def test_calendar_day_known_at_end_of_day_is_classified_calendar():
    """View A: a day covered by a calendar entry known by the end of that day is 'calendar', never tested, and excluded
    from later look-backs."""
    start = date(2025, 8, 1)
    vals = [10] * 80 + [40] * 5 + [10] * 10
    b = Builder().variant(1)
    b.stock(1, start, 100000, hour=6)
    for d, v in zip(days(start, len(vals)), vals, strict=True):
        b.sell(1, d, v)
    fest_start = start + timedelta(days=80)
    b.festival("Diwali", fest_start, fest_start + timedelta(days=4), recorded=at(date(2025, 10, 1), 9))
    rows = compute_all(b.build(), CFG, start + timedelta(days=len(vals) - 1))[1]
    for i in range(5):
        r = rows[fest_start + timedelta(days=i)]
        assert (r.classification, r.adjusted, r.exceeded) == ("calendar", D(40), False)
    after = rows[fest_start + timedelta(days=5)]
    assert after.classification == "normal" and after.cap == D(30)  # look-back excludes the 40s
