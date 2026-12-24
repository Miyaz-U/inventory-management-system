"""Deterministic replenishment calculations (approved plan §6–§7). Read-only except plan persistence.

Everything is computed for an instant T through the point-in-time layer, with the same code for live plans and
backtests. Notation (per variant, store-local days):

  adj_net(d)  = gross(d)·f(d) − returned(d)     f(d) = C/gross on a frozen "isolated spike" day of the category, else 1
                returns count on their processing day; a day can be negative
  window W    = days in [T−N, T−1] not in the calendar known at T (view B) and with an in-stock weight
  rate(W)     = Σ adj_net / Σ weight, divided by Ŝ_W = Σ weight·SI(month) / Σ weight   (seasonally adjusted)
  r           = recent_weight·rate(28) + (1 − recent_weight)·rate(90); each window needs ≥ min_history_days in stock
  t_raw       = rate(last 28) / rate(the 28 before)      t = clamp(t_raw, trend_min, trend_max)
  demand(d)   = r · t · SI(month d) · u(d)               u = largest applicable calendar change (not multiplied)
  today       = max(0, demand(today) − net units already sold today before T)
  window      = today … today + L + review − 1, extended to a festival's end when it starts within the look-ahead
                and its order-by date (start − prep − L) falls within the review period
  position    = on hand at T + confirmed incoming at T (ordered − received − written off; approved orders only)
                + in transit at T (dispatched to this store by another store, not yet received; arrival date unknown,
                so it is assumed available from today; it never counts as an in-stock day)
  safety      = safety_days · r · t · SI(current month)
  quantity    = max(0, Σ window demand + safety − position), rounded up to the pack size
"""

from __future__ import annotations

import hashlib
import json
import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from app.core.errors import Conflict, DomainError, NotFound
from app.models import (
    InventoryBalance,
    PurchaseOrder,
    ReplenishmentPlan,
    ReplenishmentRecommendation,
    StockLocation,
    StockMovement,
    StockTransfer,
    StockTransferItem,
    Store,
    Supplier,
    User,
    utcnow,
)
from app.schemas.replenishment import POIn, POItemIn, ReplenishmentConfig
from app.schemas.transfers import TransferIn, TransferItemIn
from app.services import audit, stores
from app.services import purchase_orders as po_svc
from app.services import transfers as transfer_svc
from app.services.planning_data import get_config
from app.services.point_in_time import Festival, History, load_history
from app.services.queries import day_start_utc, local_date
from app.services.spike_detection import SpikeRow, ensure_rows, read_rows
from app.services.supplier_pricing import compare, round_up

ZERO = Decimal(0)
ONE = Decimal(1)
Q3 = Decimal("0.001")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
RETRO_LABEL = "Retrospective – uses calendar information entered after the forecast date; not evidence of " \
              "live-forecast accuracy"
SIMULATED_LABEL = "simulated – not evidence of real-world accuracy"


def q(x: Decimal | None, places: Decimal = Q3) -> Decimal | None:
    return None if x is None else Decimal(x).quantize(places)


def _month_key(d: date) -> tuple[int, int]:
    return d.year, d.month


def _prev_month(y: int, m: int) -> tuple[int, int]:
    return (y - 1, 12) if m == 1 else (y, m - 1)


def _month_days(y: int, m: int) -> list[date]:
    first = date(y, m, 1)
    nxt = date(y + 1, 1, 1) if m == 12 else date(y, m + 1, 1)
    return [first + timedelta(days=i) for i in range((nxt - first).days)]


@dataclass
class Series:
    """Daily adjusted net units and in-stock weights of a group of variants before T (view-B calendar days excluded)."""
    units: dict[date, Decimal]
    weight: dict[date, Decimal]
    gross: dict[date, Decimal]

    def window(self, start: date, end: date) -> tuple[Decimal, Decimal, list[date]]:
        days = [d for d in self.weight if start <= d <= end]
        return sum((self.units.get(d, ZERO) for d in days), ZERO), sum((self.weight[d] for d in days), ZERO), days


@dataclass
class Context:
    """Everything known at T. `calendar_t` is the instant used for calendar view B (= T, except in the labelled
    retrospective report)."""
    hist: History
    cfg: ReplenishmentConfig
    t: datetime
    spikes: dict[int, dict[date, SpikeRow]]
    calendar_t: datetime | None = None
    d0: date = field(init=False)
    weights: dict = field(init=False)
    gross: dict = field(init=False)
    returned: dict = field(init=False)
    today_net: dict = field(init=False)
    on_hand: dict = field(init=False)
    incoming: dict = field(init=False)
    in_transit: dict = field(init=False)
    transfer_in: dict = field(init=False)  # approved inter-store transfers to this store, not yet dispatched
    reserved_out: dict = field(init=False)  # approved transfers from this store, not yet dispatched
    _cal: dict = field(default_factory=dict)
    _series: dict = field(default_factory=dict)
    _si: dict = field(default_factory=dict)

    def __post_init__(self):
        self.calendar_t = self.calendar_t or self.t
        self.d0 = local_date(self.t)
        self.weights = self.hist.stock_weights(self.t, Decimal(self.cfg.partial_day_weight))
        self.gross, self.returned, self.today_net = self.hist.daily_units(self.t, date.min)
        self.on_hand = self.hist.on_hand(self.t)
        self.incoming = self.hist.incoming(self.t)
        self.in_transit = self.hist.in_transit(self.t)
        self.transfer_in, self.reserved_out = self.hist.approved_transfers(self.t)

    # ---- calendar (view B) ----
    def calendar(self, cat: int) -> dict[date, list[Festival]]:
        if cat not in self._cal:
            self._cal[cat] = self.hist.calendar_days(cat, self.calendar_t)
        return self._cal[cat]

    def variants_of(self, *, product: int | None = None, category: int | None = None) -> list[int]:
        return [v.id for v in self.hist.variants.values()
                if (product is None or v.product_id == product) and (category is None or v.category_key == category)]

    def spike_factor(self, cat: int, d: date) -> Decimal:
        r = self.spikes.get(cat, {}).get(d)
        if r is not None and r.classification == "isolated_spike" and r.gross > 0:
            return r.adjusted / r.gross
        return ONE

    def series(self, key: tuple, vids: list[int], cat: int, raw: bool = False) -> Series:
        """Group series. raw=True keeps calendar days (used to measure a past festival occurrence)."""
        ck = (key, raw)
        if ck in self._series:
            return self._series[ck]
        cal = self.calendar(cat)
        units: dict[date, Decimal] = defaultdict(lambda: ZERO)
        weight: dict[date, Decimal] = {}
        gross: dict[date, Decimal] = defaultdict(lambda: ZERO)
        for v in vids:
            for d, w in self.weights.get(v, {}).items():
                if not raw and d in cal:
                    continue
                weight[d] = max(weight.get(d, ZERO), w)
                g = self.gross.get(v, {}).get(d, ZERO)
                f = ONE if raw else self.spike_factor(cat, d)
                units[d] += g * f - self.returned.get(v, {}).get(d, ZERO)
                gross[d] += g
        s = Series(dict(units), weight, dict(gross))
        self._series[ck] = s
        return s


# ---------- seasonal index (§6.3) ----------


def seasonal_index(ctx: Context, cat: int) -> dict:
    if cat in ctx._si:
        return ctx._si[cat]
    cfg = ctx.cfg
    s = ctx.series(("cat", cat), ctx.variants_of(category=cat), cat)
    first_data = min(s.weight) if s.weight else None
    # Complete months before T, newest first.
    y, m = _prev_month(*_month_key(ctx.d0))
    months = []
    for _ in range(24):
        months.append((y, m))
        y, m = _prev_month(y, m)
    stats, missing = {}, []
    for (yy, mm) in months:
        days = _month_days(yy, mm)
        if first_data is None or days[0] < first_data:
            stats[(yy, mm)] = None
            missing.append(f"{MONTHS[mm - 1]} {yy}: no complete data")
            continue
        units = sum((s.units.get(d, ZERO) for d in days if d in s.weight), ZERO)
        in_stock = sum((s.weight[d] for d in days if d in s.weight), ZERO)
        if in_stock < cfg.seasonal_min_month_days:
            stats[(yy, mm)] = None
            missing.append(f"{MONTHS[mm - 1]} {yy}: {q(in_stock, Decimal('0.1'))} in-stock days "
                           f"(needs {cfg.seasonal_min_month_days})")
        else:
            stats[(yy, mm)] = units / in_stock
    complete = 0
    if first_data is not None:
        fy, fm = _month_key(first_data)
        if first_data.day != 1:
            fy, fm = (fy + 1, 1) if fm == 12 else (fy, fm + 1)
        ly, lm = months[0]
        complete = max(0, (ly * 12 + lm) - (fy * 12 + fm) + 1)
    w1, w2 = months[:12], months[12:24]
    in_w1 = {f"{MONTHS[mm - 1]} {yy}" for yy, mm in w1}
    missing = [x for x in missing if x.split(":")[0] in in_w1]
    valid1 = sum(1 for k in w1 if stats[k] is not None)
    valid2 = sum(1 for k in w2 if stats[k] is not None)
    evidence = {"valid_months": [f"{valid1} of 12 (window 1)"], "complete_months": complete,
                "years_of_history": f"{complete // 12} year(s) {complete % 12} month(s) ({complete} complete months)",
                "windows_used": 0, "limited": [], "missing_months": missing, "known_as_of": ctx.t.isoformat(),
                "data": ctx.hist.data_label(ctx.t)}
    neutral = {k: ONE for k in range(1, 13)}
    if valid1 < cfg.seasonal_min_valid_months:
        evidence["status"] = f"Neutral 1.0 – insufficient history ({valid1} of 12 valid months)"
        ctx._si[cat] = {"si": neutral, "raw": neutral, "evidence": evidence, "applied": False}
        return ctx._si[cat]
    windows = [w1]
    if valid2 >= cfg.seasonal_min_valid_months:
        windows.append(w2)
        evidence["valid_months"].append(f"{valid2} of 12 (window 2)")
        evidence["missing_months"] += [f"{MONTHS[mm - 1]} {yy}: excluded (window 2)" for yy, mm in w2
                                       if stats[(yy, mm)] is None]
    evidence["windows_used"] = len(windows)
    ratios: dict[int, list[Decimal]] = defaultdict(list)
    for w in windows:
        vals = [stats[k] for k in w if stats[k] is not None]
        avg = sum(vals, ZERO) / len(vals)
        if avg <= 0:
            evidence["status"] = "Neutral 1.0 – no positive sales in the seasonal window"
            ctx._si[cat] = {"si": neutral, "raw": neutral, "evidence": evidence, "applied": False}
            return ctx._si[cat]
        for k in w:
            if stats[k] is not None:
                ratios[k[1]].append(stats[k] / avg)
    si = {k: sum(v, ZERO) / len(v) for k, v in ratios.items()}
    mean = sum(si.values(), ZERO) / len(si)
    raw = {k: si.get(k, ONE) / mean if k in si else ONE for k in range(1, 13)}
    lo, hi = Decimal(cfg.seasonal_min), Decimal(cfg.seasonal_max)
    final = {}
    for k in range(1, 13):
        v = min(max(raw[k], lo), hi)
        if v != raw[k]:
            evidence["limited"].append(f"{MONTHS[k - 1]}: raw value {q(raw[k])}, limited to {q(v)}")
        final[k] = v
    never = [MONTHS[k - 1] for k in range(1, 13) if k not in si]
    if never:
        evidence["missing_months"].append("No valid data in any window (factor 1.0): " + ", ".join(never))
    evidence["status"] = "Applied"
    ctx._si[cat] = {"si": final, "raw": raw, "evidence": evidence, "applied": True}
    return ctx._si[cat]


def _s_hat(series: Series, days: list[date], si: dict[int, Decimal]) -> Decimal:
    tw = sum((series.weight[d] for d in days), ZERO)
    if tw == 0:
        return ONE
    return sum((series.weight[d] * si[d.month] for d in days), ZERO) / tw


def window_rate(series: Series, start: date, end: date, si: dict[int, Decimal]) -> dict:
    units, days, dlist = series.window(start, end)
    out = {"start": start, "end": end, "units": units, "days_in_stock": days, "rate": None, "s_hat": None,
           "rate_adjusted": None, "note": None}
    if days > 0:
        rate = units / days
        if rate < 0:
            rate, out["note"] = ZERO, "returns exceeded sales"
        out["s_hat"] = _s_hat(series, dlist, si)
        out["rate"] = rate
        out["rate_adjusted"] = rate / out["s_hat"]
    return out


# ---------- base rate, trend, calendar factor ----------


def _rate_for(ctx: Context, series: Series, si: dict[int, Decimal]) -> dict:
    cfg = ctx.cfg
    end = ctx.d0 - timedelta(days=1)
    r28 = window_rate(series, ctx.d0 - timedelta(days=cfg.recent_days), end, si)
    r90 = window_rate(series, ctx.d0 - timedelta(days=cfg.long_days), end, si)
    ok28 = r28["days_in_stock"] >= cfg.min_history_days
    ok90 = r90["days_in_stock"] >= cfg.min_history_days
    w = Decimal(cfg.recent_weight)
    res = {"recent": r28, "long": r90, "r": None, "note": None}
    if ok28 and ok90:
        res["r"] = w * r28["rate_adjusted"] + (ONE - w) * r90["rate_adjusted"]
    elif ok90:
        res["r"] = r90["rate_adjusted"]
        res["note"] = (f"recent window has fewer than {cfg.min_history_days} days in stock; "
                       "longer window used alone")
    return res


def trend(ctx: Context, series: Series, si: dict[int, Decimal]) -> dict:
    cfg = ctx.cfg
    n = cfg.recent_days
    a = window_rate(series, ctx.d0 - timedelta(days=n), ctx.d0 - timedelta(days=1), si)
    b = window_rate(series, ctx.d0 - timedelta(days=2 * n), ctx.d0 - timedelta(days=n + 1), si)
    ev = {"recent": a, "previous": b, "t_raw": None, "t": ONE, "limited": False, "note": None}
    enough = all(p["units"] >= cfg.evidence_units and p["days_in_stock"] >= cfg.min_history_days for p in (a, b))
    if not enough or not b["rate_adjusted"]:
        ev["note"] = "insufficient trend data"
        return ev
    t_raw = a["rate_adjusted"] / b["rate_adjusted"]
    t = min(max(t_raw, Decimal(cfg.trend_min)), Decimal(cfg.trend_max))
    ev.update(t_raw=t_raw, t=t, limited=t != t_raw)
    return ev


def festival_effect(ctx: Context, cat: int, f: Festival, si: dict[int, Decimal]) -> dict:
    """Historical evidence from the most recent earlier occurrence with the same name (known at T; never a simulated
    demo entry, whatever the data), else the configured %, else nothing. A simulated entry's own configured % is
    reported as a simulated assumption (it is only visible at all when the data is purely simulated)."""
    cfg = ctx.cfg
    past = [p for p in ctx.hist.festivals_known(ctx.calendar_t)
            if not p.is_simulated and p.name.lower() == f.name.lower() and p.end_date < ctx.d0
            and p.applies(cat, ctx.hist.state_code)]
    out = {"festival": f.name, "lineage_id": f.lineage_id, "recorded_at": f.recorded_at.isoformat(),
           "simulated": f.is_simulated, "u": None, "source": None, "evidence": None}
    if past:
        p = max(past, key=lambda x: x.start_date)
        raw = ctx.series(("cat", cat), ctx.variants_of(category=cat), cat, raw=True)
        occ_days = [d for d in p.days() if d in raw.weight]
        occ_units = sum((raw.units.get(d, ZERO) for d in occ_days), ZERO)
        occ_w = sum((raw.weight[d] for d in occ_days), ZERO)
        base = ctx.series(("cat", cat), ctx.variants_of(category=cat), cat)
        cal = ctx.calendar(cat)
        base_days = []
        d = p.start_date - timedelta(days=1)
        while len(base_days) < 28 and d >= (min(base.weight) if base.weight else d):
            if d in base.weight and d not in cal:
                base_days.append(d)
            d -= timedelta(days=1)
        base_units = sum((base.units.get(x, ZERO) for x in base_days), ZERO)
        base_w = sum((base.weight[x] for x in base_days), ZERO)
        if occ_units >= cfg.evidence_units and occ_w > 0 and base_w > 0 and base_units > 0:
            occ_rate = occ_units / occ_w / _s_hat(raw, occ_days, si)
            base_rate = base_units / base_w / _s_hat(base, base_days, si)
            out.update(u=occ_rate / base_rate, source="historical evidence",
                       evidence={"occurrence": f"{p.start_date}–{p.end_date}", "units": occ_units,
                                 "days_in_stock": occ_w, "baseline_units": base_units, "baseline_days": base_w})
            return out
        out["evidence"] = {"occurrence": f"{p.start_date}–{p.end_date}", "units": occ_units,
                           "note": f"previous occurrence below the evidence threshold ({cfg.evidence_units} units)"}
    if f.expected_change_pct is not None:
        out.update(u=ONE + f.expected_change_pct / 100,
                   source="configured assumption (simulated demo entry)" if f.is_simulated else "configured assumption")
    else:
        out["source"] = "no adjustment – no historical evidence and no configured change"
    return out


# ---------- per-variant forecast ----------


@dataclass
class Forecast:
    variant_id: int
    level: str  # variant | product | category | none
    r: Decimal | None
    t: Decimal
    si: dict[int, Decimal]
    u_by_day: dict[date, tuple[Decimal, list]]
    today_sold: Decimal
    evidence: dict

    def demand(self, d: date, d0: date) -> Decimal:
        if self.r is None:
            return ZERO
        u = self.u_by_day.get(d, (ONE, []))[0]
        x = self.r * self.t * self.si[d.month] * u
        if d == d0:
            x = max(ZERO, x - self.today_sold)
        return x

    def total(self, start: date, end: date, d0: date) -> Decimal:
        return sum((self.demand(start + timedelta(days=i), d0) for i in range((end - start).days + 1)), ZERO)


def forecast_variant(ctx: Context, vid: int, horizon_end: date | None = None) -> Forecast:
    cfg = ctx.cfg
    v = ctx.hist.variants[vid]
    cat = v.category_key
    si_res = seasonal_index(ctx, cat)
    si = si_res["si"]
    levels = [("variant", ("v", vid), [vid]), ("product", ("p", v.product_id), ctx.variants_of(product=v.product_id)),
              ("category", ("cat", cat), ctx.variants_of(category=cat))]
    level, rate, share, series = "none", None, ONE, None
    notes = []
    for name, key, vids in levels:
        s = ctx.series(key, vids, cat)
        res = _rate_for(ctx, s, si)
        if res["r"] is not None:
            level, rate, series = name, res, s
            if name != "variant":
                g_v = sum((ctx.gross.get(vid, {}).get(d, ZERO) for d in s.weight
                           if d >= ctx.d0 - timedelta(days=cfg.long_days)), ZERO)
                g_all = sum((g for d, g in s.gross.items() if d >= ctx.d0 - timedelta(days=cfg.long_days)), ZERO)
                share = g_v / g_all if g_all > 0 else ONE / len(vids)
                notes.append(f"weak support: {name}-level rate × this variant's share of {name} units ({q(share)})")
            break
    r = None if rate is None else rate["r"] * share
    tr = trend(ctx, series, si) if series is not None else {"t": ONE, "t_raw": None, "note": "no rate"}
    if rate and rate["note"]:
        notes.append(rate["note"])
    end = horizon_end or ctx.d0 + timedelta(days=cfg.lookahead_days + 400)
    cal = ctx.calendar(cat)
    u_by_day: dict[date, tuple[Decimal, list]] = {}
    effects: dict[int, dict] = {}
    for d, fests in cal.items():
        if ctx.d0 <= d <= end:
            vals = []
            for f in fests:
                if f.id not in effects:
                    effects[f.id] = festival_effect(ctx, cat, f, si)
                if effects[f.id]["u"] is not None:
                    vals.append(effects[f.id]["u"])
            if vals:
                u_by_day[d] = (max(vals), [effects[f.id] for f in fests])
    return Forecast(vid, level, r, tr["t"], si, u_by_day, max(ZERO, ctx.today_net.get(vid, ZERO)) if r else ZERO,
                    {"rate": rate, "share": share, "trend": tr, "seasonal": si_res, "notes": notes,
                     "festivals": list(effects.values())})


# ---------- quantities, stock-out, priority ----------


def upcoming_festivals(ctx: Context, cat: int) -> list[Festival]:
    horizon = ctx.d0 + timedelta(days=ctx.cfg.lookahead_days)
    seen = {}
    for fests in ctx.calendar(cat).values():
        for f in fests:
            if ctx.d0 <= f.start_date <= horizon:
                seen[f.id] = f
    return sorted(seen.values(), key=lambda f: f.start_date)


def planning_window(ctx: Context, cat: int, lead: int) -> tuple[date, list[str]]:
    end = ctx.d0 + timedelta(days=lead + ctx.cfg.review_days - 1)
    reasons = []
    for f in upcoming_festivals(ctx, cat):
        order_by = f.start_date - timedelta(days=f.prep_days + lead)
        if order_by <= ctx.d0 + timedelta(days=ctx.cfg.review_days) and f.end_date > end:
            end = f.end_date
            reasons.append(f"extended to the end of {f.name} ({f.end_date})")
    return end, reasons


def position(ctx: Context, vid: int) -> tuple[Decimal, Decimal, list]:
    """(available on hand, incoming, approved-order lines).
    available = on hand − stock reserved for approved transfers out of this store that have not been dispatched;
    incoming  = approved purchase orders + stock in transit to this store + approved transfers to this store that
                have not been dispatched. The parts alone are ctx.in_transit, ctx.transfer_in and ctx.reserved_out."""
    inc = ctx.incoming.get(vid, [])
    available = ctx.on_hand.get(vid, ZERO) - ctx.reserved_out.get(vid, ZERO)
    incoming = sum((x[1] for x in inc), ZERO) + ctx.in_transit.get(vid, ZERO) + ctx.transfer_in.get(vid, ZERO)
    return available, incoming, inc


def required_quantity(ctx: Context, fc: Forecast, vid: int, lead: int) -> tuple[Decimal, dict]:
    cat = ctx.hist.variants[vid].category_key
    end, reasons = planning_window(ctx, cat, lead)
    window_demand = fc.total(ctx.d0, end, ctx.d0)
    safety = ZERO if fc.r is None else Decimal(ctx.cfg.safety_days) * fc.r * fc.t * fc.si[ctx.d0.month]
    on_hand, incoming, _ = position(ctx, vid)
    need = max(ZERO, window_demand + safety - (on_hand + incoming))
    return need, {"window_start": ctx.d0, "window_end": end, "window_days": (end - ctx.d0).days + 1,
                  "window_reasons": reasons, "window_demand": window_demand, "safety_stock": safety}


def stock_out(ctx: Context, fc: Forecast, vid: int) -> dict:
    on_hand, _, inc = position(ctx, vid)
    bal = on_hand + ctx.in_transit.get(vid, ZERO)  # in transit: arrival date unknown, counted from today
    pending = sorted([((e or ctx.d0), qty) for e, qty, _ in inc]
                     # approved, not yet dispatched: arrives after the assumed transfer time
                     + ([(ctx.d0 + timedelta(days=ctx.cfg.transfer_days), ctx.transfer_in[vid])]
                        if ctx.transfer_in.get(vid) else []))
    out_day = None
    for i in range(ctx.cfg.lookahead_days):
        d = ctx.d0 + timedelta(days=i)
        while pending and pending[0][0] <= d:
            bal += pending.pop(0)[1]
        bal -= fc.demand(d, ctx.d0)
        if bal < 0:
            out_day = d
            break
    late = [str(e) for e, _, _ in inc if out_day and e and e > out_day]
    return {"stock_out_date": out_day, "late_deliveries": late}


def support_level(ctx: Context, fc: Forecast, vid: int) -> dict:
    cfg = ctx.cfg
    if fc.level != "variant":
        return {"level": "weak" if fc.level != "none" else "none",
                "reasons": [f"rate from {fc.level} level" if fc.level != "none" else "no rate"]}
    s = ctx.series(("v", vid), [vid], ctx.hist.variants[vid].category_key)
    units, days, _ = s.window(ctx.d0 - timedelta(days=cfg.long_days), ctx.d0 - timedelta(days=1))
    weeks = []
    for i in range(12):
        end = ctx.d0 - timedelta(days=1 + 7 * i)
        weeks.append(s.window(end - timedelta(days=6), end)[0])
    mean = sum(weeks, ZERO) / len(weeks)
    cv = (Decimal(statistics.pstdev(weeks)) / mean) if mean > 0 else None
    reasons = []
    if days < cfg.support_strong_days:
        reasons.append(f"{q(days, Decimal('0.1'))} days in stock (strong needs {cfg.support_strong_days})")
    if units < cfg.support_strong_units:
        reasons.append(f"{q(units)} units in {cfg.long_days} days (strong needs {cfg.support_strong_units})")
    if cv is None or cv >= Decimal(cfg.support_max_cv):
        reasons.append(f"weekly variation {q(cv) if cv is not None else 'n/a'} (strong needs < {cfg.support_max_cv})")
    return {"level": "strong" if not reasons else "moderate", "reasons": reasons, "weekly_cv": cv,
            "days_in_stock": days, "units": units}


def indicators(ctx: Context, fc: Forecast, vid: int) -> dict:
    """Independent indicators (§6.7): falling demand (demand only), excess stock (stock vs forecast), dead stock."""
    cfg = ctx.cfg
    out = {}
    t_raw = fc.evidence["trend"].get("t_raw")
    out["falling_demand"] = {
        "flag": t_raw is not None and t_raw < Decimal(cfg.falling_threshold), "t_raw": t_raw,
        "threshold": cfg.falling_threshold, "evidence": fc.evidence["trend"],
        "recommendation": "Reduce or skip the next order; review the range"}
    on_hand, incoming, _ = position(ctx, vid)
    pos = on_hand + incoming
    if fc.r is not None:
        look = fc.total(ctx.d0, ctx.d0 + timedelta(days=cfg.lookahead_days - 1), ctx.d0)
        safety = Decimal(cfg.safety_days) * fc.r * fc.t * fc.si[ctx.d0.month]
        avg = look / cfg.lookahead_days
        out["excess_stock"] = {
            "flag": pos > look + safety, "stock_position": pos, "lookahead_demand": look, "safety_stock": safety,
            "excess_units": max(ZERO, pos - look - safety), "days_of_cover": (pos / avg) if avg > 0 else None,
            "value": max(ZERO, pos - look - safety) * ctx.hist.variants[vid].price,
            "recommendation": "Hold purchases; consider a markdown or promotion"}
    else:
        out["excess_stock"] = {"flag": False, "note": "no forecast"}
    last_sale = max((d for d, g in ctx.gross.get(vid, {}).items() if g > 0), default=None)
    if ctx.today_net.get(vid, ZERO) > 0:
        last_sale = ctx.d0
    physical = ctx.on_hand.get(vid, ZERO)  # dead stock is about stock on the shelf, reserved or not
    dead = physical > 0 and (last_sale is None or (ctx.d0 - last_sale).days > cfg.dead_stock_days)
    out["dead_stock"] = {"flag": dead, "last_sale": last_sale, "stock": physical,
                         "value": physical * ctx.hist.variants[vid].price,
                         "recommendation": "Markdown / clearance review"}
    return out


def analyse_variant(ctx: Context, vid: int, historical: bool = False) -> dict:
    cfg = ctx.cfg
    v = ctx.hist.variants[vid]
    fc = forecast_variant(ctx, vid)
    on_hand, incoming, inc = position(ctx, vid)
    so = stock_out(ctx, fc, vid)
    fests = [f for f in upcoming_festivals(ctx, v.category_key)
             if fc.u_by_day.get(f.start_date, (ONE,))[0] > ONE]
    prep_dates = [f.start_date - timedelta(days=f.prep_days) for f in fests]
    required = min([d for d in [so["stock_out_date"], *prep_dates] if d is not None], default=None)
    windows: dict[int, dict] = {}

    def qty_for(lead: int) -> Decimal:
        need, info = required_quantity(ctx, fc, vid, lead)
        windows[lead] = info
        return need

    cmp = compare(ctx.hist, vid, ctx.t, cfg, qty_for, required, historical)
    rec = next((s for s in cmp["suppliers"] if s["supplier_id"] == cmp["recommended"]), None)
    lead = rec["lead_time_days"] if rec else cfg.default_lead_time_days
    # The required quantity is the comparison's common quantity (largest need over the eligible suppliers' lead
    # times); with no eligible supplier it is the need for the configured default lead time.
    basis = cmp["common_qty_lead_time_days"] if cmp["common_required_qty"] is not None else lead
    need = qty_for(basis)
    # The plan quantity is before any supplier minimum: going up to an MOQ is the manager's decision at approval.
    qty = rec["base_quantity"] if rec else round_up(need, ONE)
    order_by_dates = [d - timedelta(days=lead) for d in [so["stock_out_date"], *prep_dates] if d is not None]
    order_by = min(order_by_dates, default=None)
    arrival = ctx.d0 + timedelta(days=lead)
    unavoidable = so["stock_out_date"] is not None and arrival > so["stock_out_date"]
    if qty <= 0:
        priority = "none"
    elif (order_by is not None and order_by <= ctx.d0) or unavoidable:
        priority = "critical"
    elif order_by is not None and order_by <= ctx.d0 + timedelta(days=cfg.urgency_high_days):
        priority = "high"
    elif order_by is not None and order_by <= ctx.d0 + timedelta(days=cfg.review_days):
        priority = "medium"
    else:
        priority = "low"
    lost_units = ZERO
    if unavoidable:
        lost_units = fc.total(so["stock_out_date"], arrival - timedelta(days=1), ctx.d0)
    return {
        "variant_id": vid, "sku": v.sku, "label": v.label, "category_id": v.category_key,
        "forecast_level": fc.level, "has_forecast": fc.r is not None,
        "figures": {"on_hand": ctx.on_hand.get(vid, ZERO), "reserved_out": ctx.reserved_out.get(vid, ZERO),
                    "available": on_hand, "incoming": incoming, "in_transit": ctx.in_transit.get(vid, ZERO),
                    "transfer_in": ctx.transfer_in.get(vid, ZERO),
                    "incoming_orders": [
            {"order_id": oid, "expected_date": e, "quantity": qy} for e, qy, oid in inc],
            "stock_position": on_hand + incoming, "r": fc.r, "t": fc.t, "si_current_month": fc.si[ctx.d0.month],
            "today_sold": fc.today_sold, "today_demand_remaining": fc.demand(ctx.d0, ctx.d0),
            "required_qty": need, "recommended_qty": qty, "required_qty_lead_time_days": basis,
            **windows.get(basis, {})},
        "rate": fc.evidence["rate"], "trend": fc.evidence["trend"], "seasonal": fc.evidence["seasonal"]["evidence"],
        "seasonal_factors": fc.evidence["seasonal"]["si"], "festivals": fc.evidence["festivals"],
        "notes": fc.evidence["notes"], "stock_out": so, "required_arrival": required, "order_by": order_by,
        "priority": priority, "lost_sales_value": lost_units * v.price, "support": support_level(ctx, fc, vid),
        "suppliers": cmp, "lead_time_days": lead,
        "lead_time_source": rec["lead_time_source"] if rec else "default",
        "indicators": indicators(ctx, fc, vid), "spike_evidence": spike_evidence(ctx, v.category_key),
        "labels": {"figures": "calculated", "data": ctx.hist.data_label(ctx.t), "calendar": "configured",
                   "prices": "configured / actual purchase history"},
    }


def spike_evidence(ctx: Context, cat: int) -> list[dict]:
    """Non-normal frozen rows in the long window, with the view-B exclusion reason (both shown)."""
    cal = ctx.calendar(cat)
    start = ctx.d0 - timedelta(days=ctx.cfg.long_days)
    out = []
    for d, r in sorted(ctx.spikes.get(cat, {}).items()):
        if start <= d < ctx.d0 and (r.classification not in ("normal", "skipped") or d in cal):
            out.append({"day": d, "class": r.classification, "gross": r.gross, "cap_level": r.cap,
                        "adjusted": r.adjusted, "frozen": True,
                        "excluded": [f"{f.name}, recorded {local_date(f.recorded_at)}" for f in cal.get(d, [])]})
    return out


# ---------- JSON helpers ----------


def jsonable(x):
    if isinstance(x, Decimal):
        return format(x.quantize(Decimal("0.000001")).normalize(), "f")
    if isinstance(x, (date, datetime)):
        return x.isoformat()
    if isinstance(x, dict):
        return {str(k): jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [jsonable(v) for v in x]
    return x


# ---------- plans ----------


def build_context(db: Session, t: datetime, cfg: ReplenishmentConfig | None = None,
                  hist: History | None = None, persist: bool = True, store: Store | None = None) -> Context:
    """`persist=False` (AI agents): missing spike rows are computed in memory and nothing is saved.
    Calculations are per store (default: the first store)."""
    cfg = cfg or get_config(db)
    hist = hist or load_history(db, store)
    spikes = ensure_rows(db, hist, cfg) if persist else read_rows(db, hist, cfg)
    return Context(hist, cfg, t, spikes)


# ---------- transfer suggestions (multi-store Phase 3) ----------


def donor_contexts(db: Session, ctx: Context) -> list[tuple[Store, Context]]:
    """Read-only contexts at the same instant and settings for every other active store (nothing saved)."""
    others = db.scalars(select(Store).where(Store.is_active.is_(True), Store.id != ctx.hist.store_id)
                        .order_by(Store.name)).all()
    return [(st, build_context(db, ctx.t, cfg=ctx.cfg, store=st, persist=False)) for st in others]


def _spare(dctx: Context, vid: int) -> dict | None:
    """What another store could give without needing it itself, or None when it cannot be a source (no forecast).
    spare = min(available on hand, available + incoming − look-ahead demand − safety stock), in whole units;
    available already excludes stock reserved for approved transfers out of that store that are not dispatched."""
    fc = forecast_variant(dctx, vid)
    if fc.r is None:
        return None
    cfg = dctx.cfg
    available, incoming, _ = position(dctx, vid)
    look = fc.total(dctx.d0, dctx.d0 + timedelta(days=cfg.lookahead_days - 1), dctx.d0)
    safety = Decimal(cfg.safety_days) * fc.r * fc.t * fc.si[dctx.d0.month]
    spare = min(available, available + incoming - look - safety)
    return {"spare": max(ZERO, spare).to_integral_value(rounding="ROUND_FLOOR"),
            "details": {"on_hand": dctx.on_hand.get(vid, ZERO), "reserved_out": dctx.reserved_out.get(vid, ZERO),
                        "available": available, "incoming": incoming, "lookahead_demand": look,
                        "lookahead_days": cfg.lookahead_days, "safety_stock": safety,
                        "forecast_level": fc.level}}


def transfer_options(db: Session, ctx: Context, rec: dict, donors: list[tuple[Store, Context]]) -> dict:
    """Stores that could transfer stock for one purchase line. The purchase quantity is never changed: the manager
    decides whether to transfer and buy the rest. `details` per option are full figures of the other store; the API
    shows them to administrators only."""
    need = Decimal(rec["figures"]["recommended_qty"])
    vid = rec["variant_id"]
    arrival = ctx.d0 + timedelta(days=ctx.cfg.transfer_days)
    required = rec["required_arrival"]
    options = []
    for st, dctx in donors:
        sp = _spare(dctx, vid)
        if sp is None or sp["spare"] < 1:
            continue
        qty = min(need, sp["spare"])
        locs = db.execute(select(StockLocation.id, StockLocation.code, StockLocation.name,
                                 func.coalesce(InventoryBalance.quantity, 0))
                          .outerjoin(InventoryBalance, (InventoryBalance.location_id == StockLocation.id)
                                     & (InventoryBalance.variant_id == vid))
                          .where(StockLocation.store_id == st.id, StockLocation.is_active.is_(True),
                                 StockLocation.type != "transit").order_by(StockLocation.id)).all()
        default = max(locs, key=lambda x: (Decimal(x[3]), -x[0]))[0] if locs else None
        options.append({
            "store_id": st.id, "store_code": st.code, "store_name": st.name,
            "transferable_qty": sp["spare"], "suggested_qty": qty, "covers_need": qty >= need,
            "purchase_remaining_qty": need - qty, "arrival_date": arrival,
            "can_meet_date": required is None or arrival <= required,
            "source_locations": [{"id": i, "code": c, "name": n} for i, c, n, _ in locs],
            "default_location_id": default,
            "details": {**sp["details"], "location_balances": {c: Decimal(q) for _, c, _, q in locs}},
        })
    options.sort(key=lambda o: (not o["covers_need"], -o["transferable_qty"], o["store_name"]))
    return {"transfer_days": ctx.cfg.transfer_days, "arrival_date": arrival, "required_arrival": required,
            "arrival_basis": f"assumed transfer time of {ctx.cfg.transfer_days} day(s) (a configurable assumption)",
            "purchase_qty": need, "options": options}


def _plan_payload(ctx: Context, now: datetime, db: Session | None = None) -> tuple[list[dict], dict]:
    """The recommendations and the JSON payload a plan is saved from (and fingerprinted by). With db, each purchase
    line also gets its transfer options from the other active stores."""
    results = [analyse_variant(ctx, vid) for vid, v in sorted(ctx.hist.variants.items()) if v.is_active]
    recs = [r for r in results if r["figures"]["recommended_qty"] > 0]
    order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    recs.sort(key=lambda r: (order[r["priority"]], -r["lost_sales_value"], r["sku"]))
    donors = donor_contexts(db, ctx) if db is not None and recs else []
    for r in recs:
        r["transfers"] = transfer_options(db, ctx, r, donors) if donors else None
    summary = {
        "variants_analysed": len(results), "recommendations": len(recs),
        "by_priority": {p: sum(1 for r in recs if r["priority"] == p) for p in order},
        "no_forecast": [{"variant_id": r["variant_id"], "sku": r["sku"], "reason": "no rate could be calculated"}
                        for r in results if not r["has_forecast"]],
        "falling_demand": [_ind(r, "falling_demand") for r in results if r["indicators"]["falling_demand"]["flag"]],
        "excess_stock": [_ind(r, "excess_stock") for r in results if r["indicators"]["excess_stock"]["flag"]],
        "dead_stock": [_ind(r, "dead_stock") for r in results if r["indicators"]["dead_stock"]["flag"]],
        "data": ctx.hist.data_label(now), "store_state": ctx.hist.state_code or None,
    }
    payload = jsonable({"config": ctx.cfg.model_dump(mode="json"), "summary": summary, "recs": recs})
    return recs, payload


def generate_plan(db: Session, user: User, now: datetime | None = None,
                  store: Store | None = None) -> tuple[ReplenishmentPlan, bool]:
    """On demand only, for one store. Same store + same day + same inputs → the existing plan is returned
    (created=False)."""
    now = now or utcnow()
    ctx = build_context(db, now, store=store)
    sid = ctx.hist.store_id
    recs, payload = _plan_payload(ctx, now, db)
    fp = fingerprint(payload)
    existing = db.scalar(select(ReplenishmentPlan).where(ReplenishmentPlan.store_id == sid,
                                                         ReplenishmentPlan.as_of_date == ctx.d0,
                                                         ReplenishmentPlan.input_fingerprint == fp))
    if existing:
        return existing, False
    plan = ReplenishmentPlan(store_id=sid, as_of=now, as_of_date=ctx.d0, input_fingerprint=fp, config=payload["config"],
                             summary=payload["summary"], backtest={}, created_by=user.id)
    for r, rj in zip(recs, payload["recs"], strict=True):
        moq = next((s["moq"] for s in r["suppliers"]["suppliers"]
                    if s["supplier_id"] == r["suppliers"]["recommended"]), None)
        plan.recommendations.append(ReplenishmentRecommendation(
            variant_id=r["variant_id"], status="open", priority=r["priority"],
            recommended_qty=r["figures"]["recommended_qty"], supplier_id=r["suppliers"]["recommended"],
            lead_time_days=r["lead_time_days"], lead_time_source=r["lead_time_source"],
            order_charge=_charge(ctx, r["suppliers"]["recommended"]), moq_decision="pending" if moq else None,
            data=rj))
    db.add(plan)
    try:
        db.flush()
    except IntegrityError:  # a concurrent identical request won
        db.rollback()
        return db.scalar(select(ReplenishmentPlan).where(ReplenishmentPlan.store_id == sid,
                                                         ReplenishmentPlan.as_of_date == ctx.d0,
                                                         ReplenishmentPlan.input_fingerprint == fp)), False
    audit.log(db, user.id, "generate", "replenishment_plan", plan.id, as_of=now.isoformat(),
              recommendations=len(recs), fingerprint=fp, store_id=sid)
    return plan, True


def _strip_instants(x):
    if isinstance(x, dict):
        return {k: _strip_instants(v) for k, v in x.items() if k != "known_as_of"}
    if isinstance(x, list):
        return [_strip_instants(v) for v in x]
    return x


def fingerprint(payload: dict) -> str:
    """Hash of the plan inputs and results, ignoring the exact generation instant: the same day and the same data
    give the same fingerprint, so repeating the request returns the existing plan."""
    return hashlib.sha256(json.dumps(_strip_instants(payload), sort_keys=True).encode()).hexdigest()


def plan_changes(db: Session, plan: ReplenishmentPlan) -> list[dict]:
    """Stock, incoming-order and transfer changes recorded after the plan was calculated (and stock, transfer and
    incoming-order changes in other stores, which can change the transfer options). A saved plan is
    a snapshot: it is not recalculated when it is reopened, so these tell the manager to generate a new one.
    Purchase orders: approved, cancelled or closed short after the plan (these change confirmed incoming stock).
    Stock movements: sales, returns, receipts, adjustments and transfers (these change on hand and in transit).
    Transfers: approved, dispatched or cancelled (drafts, edits, submissions and rejections reserve nothing, so they
    are not changes). Each is only a reason to recalculate: `plan_status` marks the plan out of date only when the
    recalculated plan differs. Read-only."""
    locs = select(StockLocation.id).where(StockLocation.store_id == plan.store_id).scalar_subquery()
    t = plan.as_of
    orders = db.scalar(select(func.count()).select_from(PurchaseOrder).where(
        PurchaseOrder.location_id.in_(locs),
        or_(PurchaseOrder.approved_at > t, PurchaseOrder.cancelled_at > t, PurchaseOrder.closed_at > t)))
    moves = db.scalar(select(func.count()).select_from(StockMovement).where(
        StockMovement.location_id.in_(locs), StockMovement.created_at > t))
    src, dst = aliased(StockLocation), aliased(StockLocation)
    transfers = db.scalar(select(func.count()).select_from(StockTransfer)
                          .join(src, StockTransfer.from_location_id == src.id)
                          .join(dst, StockTransfer.to_location_id == dst.id)
                          .where((src.store_id == plan.store_id) | (dst.store_id == plan.store_id),
                                 or_(StockTransfer.approved_at > t, StockTransfer.dispatched_at > t,
                                     StockTransfer.cancelled_at > t)))
    other = db.scalar(select(func.count()).select_from(StockMovement)
                      .join(StockLocation, StockMovement.location_id == StockLocation.id)
                      .where(StockLocation.store_id != plan.store_id, StockMovement.created_at > t))
    # Other stores' approved-transfer and incoming-order changes alter what they can spare (the transfer options).
    other_transfers = db.scalar(select(func.count()).select_from(StockTransfer)
                                .join(src, StockTransfer.from_location_id == src.id)
                                .join(dst, StockTransfer.to_location_id == dst.id)
                                .where(src.store_id != plan.store_id, dst.store_id != plan.store_id,
                                       or_(StockTransfer.approved_at > t, StockTransfer.dispatched_at > t,
                                           StockTransfer.cancelled_at > t)))
    other_orders = db.scalar(select(func.count()).select_from(PurchaseOrder).where(
        PurchaseOrder.location_id.not_in(locs),
        or_(PurchaseOrder.approved_at > t, PurchaseOrder.cancelled_at > t, PurchaseOrder.closed_at > t)))
    out = []
    if orders:
        out.append({"kind": "purchase_orders", "count": orders,
                    "message": f"{orders} purchase order(s) approved, cancelled or closed short since this plan"})
    if moves:
        out.append({"kind": "stock_movements", "count": moves,
                    "message": f"{moves} stock movement(s) recorded since this plan"})
    if transfers:
        out.append({"kind": "transfers", "count": transfers,
                    "message": f"{transfers} transfer(s) to or from this store approved, dispatched or cancelled "
                               "since this plan"})
    if other:
        out.append({"kind": "other_stores", "count": other,
                    "message": f"{other} stock movement(s) in other stores since this plan (transfer options)"})
    if other_transfers:
        out.append({"kind": "other_store_transfers", "count": other_transfers,
                    "message": f"{other_transfers} transfer(s) between other stores approved, dispatched or cancelled "
                               "since this plan (transfer options)"})
    if other_orders:
        out.append({"kind": "other_store_orders", "count": other_orders,
                    "message": f"{other_orders} purchase order(s) at other stores approved, cancelled or closed short "
                               "since this plan (transfer options)"})
    return out


def plan_status(db: Session, plan: ReplenishmentPlan, now: datetime | None = None) -> dict:
    """Whether generating a plan now would give a different result. Cheap check first (stock movements and
    purchase-order changes since the plan); only when there are any is the plan recalculated in memory (read-only,
    nothing saved) and compared by fingerprint, so a change that does not alter the plan does not flag it."""
    now = now or utcnow()
    changes = plan_changes(db, plan)
    earlier_day = local_date(now) != plan.as_of_date
    if earlier_day:
        changes = [{"kind": "earlier_day", "count": 1, "message": "This plan was calculated on an earlier day"},
                   *changes]
        return {"out_of_date": True, "changes_since": changes}
    if not changes:
        return {"out_of_date": False, "changes_since": []}
    ctx = build_context(db, now, store=db.get(Store, plan.store_id), persist=False)
    _, payload = _plan_payload(ctx, now, db)
    stale = fingerprint(payload) != plan.input_fingerprint
    return {"out_of_date": stale, "changes_since": changes if stale else []}


def _charge(ctx: Context, sid: int | None) -> Decimal | None:
    return ctx.hist.suppliers[sid].order_charge if sid else None


def _ind(r: dict, name: str) -> dict:
    return {"variant_id": r["variant_id"], "sku": r["sku"], "label": r["label"], **r["indicators"][name]}


# ---------- recommendation actions ----------


def _latest_plan_id(db: Session, store_id: int) -> int | None:
    """Plans are per store: a plan is superseded only by a newer plan of the same store."""
    return db.scalar(select(ReplenishmentPlan.id).where(ReplenishmentPlan.store_id == store_id)
                     .order_by(ReplenishmentPlan.id.desc()).limit(1))


def _rec(db: Session, rec_id: int) -> ReplenishmentRecommendation:
    rec = db.get(ReplenishmentRecommendation, rec_id)
    if rec is None:
        raise NotFound("Recommendation not found")
    if rec.plan_id != _latest_plan_id(db, rec.plan.store_id):
        raise Conflict("This plan has been superseded by a newer plan. Use the latest plan.", "superseded_plan")
    return rec


def price_confirmed(rec: ReplenishmentRecommendation) -> bool:
    """Approved with a supplier and a unit price confirmed by a manager (plans approved before price confirmation
    existed are not: they must be confirmed again before a draft order is created)."""
    return bool((rec.data or {}).get("approved", {}).get("price_confirmed"))


def approve(db: Session, rec_id: int, user: User, supplier_id: int | None, accept_moq: bool | None,
            reason: str = "", unit_price: Decimal | None = None) -> ReplenishmentRecommendation:
    """A manager approves a line by choosing an eligible supplier and confirming the unit price. The supplier
    defaults to the plan's (a current quotation); with none assigned it must be chosen. The confirmed price is what
    a draft purchase order uses; the comparison price (quotation or historical purchase) is kept as reference."""
    rec = _rec(db, rec_id)
    reconfirm = rec.status == "approved" and not price_confirmed(rec)  # approved before confirmation existed
    if rec.status != "open" and not reconfirm:
        raise Conflict(f"Recommendation is {rec.status}", "invalid_status")
    sid = supplier_id or rec.supplier_id
    if sid is None:
        raise DomainError("No current quotation backs a supplier for this item: choose a supplier and confirm the "
                          "unit price", "supplier_required")
    row = next((s for s in rec.data["suppliers"]["suppliers"] if s["supplier_id"] == sid and s["eligible"]), None)
    if row is None:
        raise DomainError("Choose an eligible supplier from the comparison", "supplier_not_eligible")
    if unit_price is None:
        raise DomainError("Confirm the unit price before approving (the comparison price is reference only)",
                          "price_confirmation_required")
    # Before the supplier's minimum ("quantity" in plans saved before the MOQ display fix); the MOQ-adjusted quantity
    # is used only when the manager accepts it below.
    qty = Decimal(row["base_quantity"] if "base_quantity" in row else row["quantity"])
    if qty <= 0:
        raise DomainError("The calculated quantity for this supplier is zero: nothing to order", "zero_quantity")
    decision = None
    if row.get("moq"):
        if accept_moq is None:
            raise DomainError("This supplier's minimum order is above the recommended quantity: accept the adjusted "
                              "quantity or choose another supplier", "moq_decision_required")
        decision = "accepted" if accept_moq else "declined"
        rec.moq_decision, rec.decided_by, rec.decided_at = decision, user.id, utcnow()
        audit.log(db, user.id, "moq_decision", "replenishment_recommendation", rec.id, supplier_id=sid,
                  decision=decision, min_order_qty=row["moq"]["min_order_qty"],
                  adjusted_qty=row["moq"]["adjusted_qty"], extra_cost=row["moq"]["extra_cost"])
        if not accept_moq:
            return rec  # stays open: the manager picks another supplier or dismisses
        qty = Decimal(row["moq"]["adjusted_qty"])
    planned = rec.supplier_id
    used = row["used"]
    rec.status, rec.supplier_id, rec.recommended_qty = "approved", sid, qty
    rec.lead_time_days, rec.lead_time_source = row["lead_time_days"], row["lead_time_source"]
    rec.order_charge = None if row["order_charge"] is None else Decimal(row["order_charge"])
    rec.decided_by, rec.decided_at, rec.reason = user.id, utcnow(), reason
    rec.data = {**rec.data, "approved": {
        "supplier_id": sid, "unit_price": str(unit_price), "price_confirmed": True,
        "reference_price": used["unit_price"], "reference_source": used["source"], "reference_date": used["date"],
        "quantity": str(qty), "moq_decision": decision}}
    audit.log(db, user.id, "approve", "replenishment_recommendation", rec.id, supplier_id=sid,
              planned_supplier_id=planned, quantity=qty, unit_price=unit_price, price_confirmed=True,
              reference_price=used["unit_price"], reference_source=used["source"], reconfirmed=reconfirm,
              moq_decision=decision, reason=reason)
    return rec


def dismiss(db: Session, rec_id: int, user: User, reason: str) -> ReplenishmentRecommendation:
    rec = _rec(db, rec_id)
    if rec.status not in ("open", "approved"):
        raise Conflict(f"Recommendation is {rec.status}", "invalid_status")
    rec.status, rec.decided_by, rec.decided_at, rec.reason = "dismissed", user.id, utcnow(), reason
    audit.log(db, user.id, "dismiss", "replenishment_recommendation", rec.id, reason=reason)
    return rec


def transfer_for(db: Session, rec_ids: list[int]) -> dict[int, StockTransfer]:
    """The transfer created from each recommendation, if any."""
    rows = db.execute(select(StockTransferItem.recommendation_id, StockTransfer)
                      .join(StockTransfer, StockTransferItem.transfer_id == StockTransfer.id)
                      .where(StockTransferItem.recommendation_id.in_(rec_ids))).all()
    return {rid: t for rid, t in rows}


def _units(q: Decimal) -> str:
    return format(Decimal(q).normalize(), "f")


def create_transfer(db: Session, rec_id: int, user: User, from_location_id: int, quantity: Decimal | None = None,
                    notes: str = "") -> StockTransfer:
    """A draft inter-store transfer for a purchase line, from a store offered in its transfer options, into this
    store's receiving location. The purchase quantity is unchanged (the manager decides what still to buy). At most
    one transfer per recommendation (unique index), so a repeated or concurrent request cannot duplicate it. The
    quantity is checked against the donor's spare stock recalculated now (not the plan's saved figure) and against the
    chosen location's physical stock. Drafts reserve nothing, so several drafts may compete for the same spare stock;
    the sending store decides at approval and dispatch never lets stock go negative. The transfer then follows its
    normal approval, dispatch and receipt."""
    rec = _rec(db, rec_id)
    if rec.status not in ("open", "approved"):
        raise Conflict(f"Recommendation is {rec.status}", "invalid_status")
    existing = transfer_for(db, [rec.id]).get(rec.id)
    if existing is not None:
        raise Conflict(f"Transfer {existing.number} was already created for this line", "transfer_exists")
    loc = db.get(StockLocation, from_location_id)
    if loc is None:
        raise NotFound("Source location not found")
    opt = next((o for o in ((rec.data or {}).get("transfers") or {}).get("options", [])
                if o["store_id"] == loc.store_id), None)
    if opt is None:
        raise DomainError("This store is not a transfer option for this line", "not_a_transfer_option")
    if loc.id not in {x["id"] for x in opt["source_locations"]}:
        raise DomainError("Choose one of the offered locations of that store", "location_not_offered")
    # Live checks: the saved option is what the plan showed, not what the store has now.
    if loc.is_system or loc.type == "transit":
        raise DomainError("Choose one of the offered locations of that store", "location_not_offered")
    if not loc.store.is_active:
        raise DomainError(f"Store {loc.store.code} is inactive", "store_inactive")
    if not loc.is_active:
        raise DomainError(f"Location {loc.code} of {loc.store.name} is no longer active", "location_inactive")
    live = _spare(build_context(db, utcnow(), store=loc.store, persist=False), rec.variant_id)
    spare_now = live["spare"] if live is not None else ZERO
    sku = (rec.data or {}).get("sku", "")
    if spare_now < 1:
        raise DomainError(f"{opt['store_name']} can no longer spare any units of {sku}. Generate a new plan to see "
                          "current options.", "no_longer_transferable")
    need = Decimal(rec.recommended_qty)
    qty = quantity if quantity is not None else min(need, spare_now)
    if qty > spare_now:
        raise DomainError(f"At most {_units(spare_now)} can be transferred from {opt['store_name']} now (its stock has "
                          "changed since this plan). Generate a new plan to see current options.", "above_transferable")
    at_location = db.scalar(select(InventoryBalance.quantity).where(
        InventoryBalance.location_id == loc.id, InventoryBalance.variant_id == rec.variant_id)) or ZERO
    if qty > at_location:
        raise DomainError(f"Location {loc.code} holds only {_units(at_location)} of {sku}; choose a smaller "
                          "quantity or another location of that store.", "location_insufficient")
    dest = stores.resolve_location(db, user, rec.plan.store, None, "receive")
    body = TransferIn(from_location_id=loc.id, to_location_id=dest.id,
                      notes=(notes or f"Replenishment plan #{rec.plan_id}: {sku}")[:300],
                      items=[TransferItemIn(variant_id=rec.variant_id, quantity=qty)])
    try:
        with db.begin_nested():
            t = transfer_svc.create(db, body, user)
            t.items[0].recommendation_id = rec.id
            db.flush()
    except IntegrityError as e:  # a concurrent request created it first
        raise Conflict("A transfer was already created for this line", "transfer_exists") from e
    audit.log(db, user.id, "create_transfer", "replenishment_recommendation", rec.id, transfer=t.number,
              transfer_id=t.id, from_store=opt["store_code"], from_location=loc.code, quantity=str(qty),
              suggested=str(opt["suggested_qty"]), transferable_saved=str(opt["transferable_qty"]),
              transferable_now=str(spare_now), location_on_hand=_units(at_location),
              purchase_qty_unchanged=str(rec.recommended_qty))
    return t


def create_draft_orders(db: Session, plan_id: int, user: User) -> list[int]:
    """Draft purchase orders, one per supplier, from approved recommendations of the latest plan. Each recommendation
    is claimed with a conditional update, so a repeated or concurrent call never orders it twice."""
    plan = db.get(ReplenishmentPlan, plan_id)
    if plan is None or plan_id != _latest_plan_id(db, plan.store_id):
        raise Conflict("This plan has been superseded by a newer plan. Use the latest plan.", "superseded_plan")
    recs = db.scalars(select(ReplenishmentRecommendation).where(
        ReplenishmentRecommendation.plan_id == plan_id, ReplenishmentRecommendation.status == "approved")).all()
    if unconfirmed := [r for r in recs if not price_confirmed(r)]:
        raise DomainError("Confirm the supplier and unit price for these approved lines before creating draft "
                          "orders: " + ", ".join((r.data or {}).get("sku", f"#{r.id}") for r in unconfirmed),
                          "price_confirmation_required")
    by_supplier: dict[int, list] = defaultdict(list)
    for r in recs:
        claimed = db.execute(update(ReplenishmentRecommendation).where(
            ReplenishmentRecommendation.id == r.id, ReplenishmentRecommendation.status == "approved")
            .values(status="ordered").execution_options(synchronize_session=False)).rowcount
        if claimed == 1:
            by_supplier[r.supplier_id].append(r)
    created = []
    receiving = stores.resolve_location(db, user, plan.store, None, "receive") if by_supplier else None
    for sid, rs in sorted(by_supplier.items()):
        charge = db.get(Supplier, sid).order_charge  # the supplier's recorded per-order charge (none → 0)
        body = POIn(supplier_id=sid, notes=f"From replenishment plan #{plan_id}", order_charge=charge or ZERO, items=[
            POItemIn(variant_id=r.variant_id, quantity=r.recommended_qty,
                     unit_cost=Decimal(r.data["approved"]["unit_price"])) for r in rs])
        po = po_svc.create(db, body, user, receiving)
        for item in po.items:
            item.recommendation_id = next(r.id for r in rs if r.variant_id == item.variant_id)
        created.append(po.id)
    db.flush()
    db.expire_all()
    return created


# ---------- backtesting (§7) ----------


def _net_by_day(hist: History) -> dict[int, dict[date, Decimal]]:
    """Actual net units per variant and day (used only to score forecasts, never as forecast input)."""
    out: dict[int, dict[date, Decimal]] = defaultdict(lambda: defaultdict(lambda: ZERO))
    for rows, sign in ((hist.sales, 1), (hist.returns, -1)):
        for ts, v, qty in rows:
            out[v][local_date(ts)] += sign * qty
    return out


def backtest(db: Session, cfg: ReplenishmentConfig | None = None, hist: History | None = None,
             now: datetime | None = None, max_origins: int = 8, step_days: int = 7, persist: bool = True,
             store: Store | None = None) -> dict:
    """Point-in-time backtest: for each origin T (store midnight) forecast T … T+h−1 with only data known before T,
    compare with actual net units. The retrospective variant (today's calendar) is reported separately and never mixed
    into the accuracy figures."""
    cfg = cfg or get_config(db)
    hist = hist or load_history(db, store)
    now = now or utcnow()
    spikes = ensure_rows(db, hist, cfg) if persist else read_rows(db, hist, cfg)
    h = cfg.backtest_horizon_days
    origins = backtest_origins(hist, cfg, local_date(now), max_origins, step_days)
    label = hist.data_label(now)
    result = {"horizon_days": h, "origins": [str(o) for o in sorted(origins)], "data": label,
              "data_note": SIMULATED_LABEL if label != "actual" else None,
              "supplier_settings_note": "Feasibility for past dates uses current supplier settings",
              "point_in_time": None, "retrospective": None}
    if not origins:
        result["status"] = (f"Insufficient history: no origin with {cfg.spike_min_lookback_days} days before and "
                            f"{h} days after")
        return result
    result["status"] = "ok"
    result["point_in_time"] = _run_backtest(hist, cfg, spikes, origins, None)
    result["retrospective"] = {"label": RETRO_LABEL, **_run_backtest(hist, cfg, spikes, origins, now)}
    return result


def backtest_origins(hist: History, cfg: ReplenishmentConfig, today: date, max_origins: int = 8,
                     step_days: int = 7) -> list[date]:
    """Origins (newest first) with at least 28 days of history before and a complete horizon after (ending before
    today), stepping back `step_days` at a time."""
    h = cfg.backtest_horizon_days
    first = min((local_date(ts) for ts, _, _, _ in hist.movements), default=None)
    origins = []
    if first is not None:
        o = today - timedelta(days=h)
        while o - timedelta(days=cfg.spike_min_lookback_days) >= first and len(origins) < max_origins:
            origins.append(o)
            o -= timedelta(days=step_days)
    return origins


def _run_backtest(hist, cfg, spikes, origins, calendar_t) -> dict:
    samples = []
    actual = _net_by_day(hist)
    for o in origins:
        t = day_start_utc(o)
        ctx = Context(hist, cfg, t, spikes, calendar_t)
        end = o + timedelta(days=cfg.backtest_horizon_days - 1)
        for vid in sorted(hist.variants):
            if vid not in ctx.weights:
                continue
            fc = forecast_variant(ctx, vid, end)
            if fc.r is None:
                samples.append({"origin": o, "variant_id": vid, "group": "no_forecast"})
                continue
            f = fc.total(o, end, o)
            a = sum((actual[vid].get(o + timedelta(days=i), ZERO) for i in range(cfg.backtest_horizon_days)), ZERO)
            base_units = sum((ctx.gross.get(vid, {}).get(o - timedelta(days=i), ZERO)
                              - ctx.returned.get(vid, {}).get(o - timedelta(days=i), ZERO)
                              for i in range(1, cfg.recent_days + 1)), ZERO)
            b = base_units / cfg.recent_days * cfg.backtest_horizon_days
            samples.append({"origin": o, "variant_id": vid, "forecast": f, "actual": a, "baseline": b,
                            "group": "sufficient" if fc.level == "variant" else "insufficient"})
    groups = {}
    for g in ("all", "sufficient", "insufficient"):
        rows = [s for s in samples if s["group"] != "no_forecast" and (g == "all" or s["group"] == g)]
        groups[g] = {"model": metrics([(s["forecast"], s["actual"]) for s in rows]),
                     "baseline_last_28_days": metrics([(s["baseline"], s["actual"]) for s in rows])}
    return {"groups": jsonable(groups), "no_forecast_samples": sum(1 for s in samples if s["group"] == "no_forecast"),
            "samples": jsonable([s for s in samples if s["group"] != "no_forecast"])}


def metrics(pairs: list[tuple[Decimal, Decimal]]) -> dict:
    """MAE = mean|f−a|; WAPE = Σ|f−a| / Σ|a|; bias = Σ(f−a) / Σ|a| (positive = over-forecast)."""
    n = len(pairs)
    if not n:
        return {"n": 0, "mae": None, "wape": None, "bias": None}
    abs_err = sum((abs(f - a) for f, a in pairs), ZERO)
    err = sum((f - a for f, a in pairs), ZERO)
    denom = sum((abs(a) for _, a in pairs), ZERO)
    return {"n": n, "mae": q(abs_err / n), "wape": q(abs_err / denom) if denom else None,
            "bias": q(err / denom) if denom else None}
