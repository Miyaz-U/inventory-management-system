"""Frozen, forward-safe spike classification per category-day (approved plan §6.4, calendar view A).

Each day d is classified once, from that day's gross units, the frozen adjusted units of earlier days and the calendar
versions known at the end of d. The row is stored and never rewritten; later sales or later calendar edits cannot change
it. Recomputing from scratch gives identical rows (tested). Live plans and backtests read the same rows.

    look-back  = frozen adjusted units of the non-calendar days in d−56 … d−1 (calendar as known at end of d);
                 fewer than 28 such days → "skipped" (adjusted = gross)
    m          = median(look-back);  MAD = median |x − m|
    σ̂          = 1.4826·MAD; if MAD = 0: 1.2533·mean|x − m|; if that is 0 too: 0
    C(d)       = max(m + k·σ̂, m·spike_min_multiple, m + spike_min_units)     (rounded to 0.001)
    exceeded   = gross(d) > C(d)
    count      = exceeded days in d−6 … d (frozen flags of earlier days, including d itself)
    class      = normal (not exceeded, adjusted = gross) | isolated_spike (count < 3, adjusted = C)
                 | confirmed_change (count ≥ 3, adjusted = gross, applies from this day on)
    calendar day (known at end of d) → "calendar", adjusted = gross, never tested, excluded from later look-backs.
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import SpikeDayClassification
from app.schemas.replenishment import ReplenishmentConfig
from app.services.point_in_time import History, end_of_day
from app.services.queries import local_date, today_local

Q3 = Decimal("0.001")
MAD_SCALE = Decimal("1.4826")
MEAN_DEV_SCALE = Decimal("1.2533")


def q3(x: Decimal) -> Decimal:
    return Decimal(x).quantize(Q3, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class SpikeRow:
    day: date
    gross: Decimal
    cap: Decimal | None
    exceeded: bool
    count: int
    classification: str
    adjusted: Decimal

    def key(self) -> tuple:
        return (self.day, q3(self.gross), None if self.cap is None else q3(self.cap), self.exceeded, self.count,
                self.classification, q3(self.adjusted))


def cap_level(values: list[Decimal], cfg: ReplenishmentConfig) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    """(C, m, MAD, σ̂) for a look-back window, including the zero-MAD rule."""
    m = Decimal(statistics.median(values))
    dev = [abs(x - m) for x in values]
    mad = Decimal(statistics.median(dev))
    if mad > 0:
        sigma = MAD_SCALE * mad
    else:
        sigma = MEAN_DEV_SCALE * (sum(dev, Decimal(0)) / len(dev))
    c = max(m + Decimal(cfg.spike_mad_k) * sigma, m * Decimal(cfg.spike_min_multiple), m + cfg.spike_min_units)
    return q3(c), m, mad, sigma


def classify_days(days: list[date], gross: dict[date, Decimal], is_calendar, cfg: ReplenishmentConfig,
                  prior: dict[date, SpikeRow] | None = None) -> dict[date, SpikeRow]:
    """Classify `days` (ascending, consecutive) after the frozen `prior` rows.
    `is_calendar(day, as_of_day)` says whether `day` is a calendar day according to the calendar known
    at the end of `as_of_day`."""
    rows = dict(prior or {})
    zero = Decimal(0)
    for d in days:
        g = q3(gross.get(d, zero))
        if is_calendar(d, d):
            rows[d] = SpikeRow(d, g, None, False, 0, "calendar", g)
            continue
        look = []
        for i in range(cfg.spike_lookback_days, 0, -1):
            e = d - timedelta(days=i)
            r = rows.get(e)
            if r is not None and not is_calendar(e, d):
                look.append(r.adjusted)
        if len(look) < cfg.spike_min_lookback_days:
            rows[d] = SpikeRow(d, g, None, False, 0, "skipped", g)
            continue
        c = cap_level(look, cfg)[0]
        exceeded = g > c
        count = int(exceeded) + sum(
            1 for i in range(1, cfg.spike_persist_window)
            if (r := rows.get(d - timedelta(days=i))) is not None and r.exceeded)
        if not exceeded:
            rows[d] = SpikeRow(d, g, c, False, count, "normal", g)
        elif count >= cfg.spike_persist_days:
            rows[d] = SpikeRow(d, g, c, True, count, "confirmed_change", g)
        else:
            rows[d] = SpikeRow(d, g, c, True, count, "isolated_spike", c)
    return rows


def _calendar_checker(hist: History, category_key: int):
    cache: dict[date, set[date]] = {}

    def is_calendar(day: date, as_of_day: date) -> bool:
        if as_of_day not in cache:
            cache[as_of_day] = set(hist.calendar_days(category_key, end_of_day(as_of_day)))
        return day in cache[as_of_day]

    return is_calendar


def category_gross(hist: History, until: date) -> tuple[dict[int, dict[date, Decimal]], dict[int, date]]:
    """Gross units per category-day for days ≤ until, and each category's first day (first stock movement)."""
    gross: dict[int, dict[date, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    for ts, v, q in hist.sales:
        d = local_date(ts)
        if d > until:
            break
        gross[hist.variants[v].category_key][d] += q
    start: dict[int, date] = {}
    for ts, _, v, _ in hist.movements:
        c = hist.variants[v].category_key
        start.setdefault(c, local_date(ts))
    return gross, start


def compute_all(hist: History, cfg: ReplenishmentConfig, until: date) -> dict[int, dict[date, SpikeRow]]:
    """Recompute every row from scratch (used to verify the stored, frozen rows)."""
    gross, start = category_gross(hist, until)
    out = {}
    for c, s in start.items():
        days = [s + timedelta(days=i) for i in range((until - s).days + 1)]
        out[c] = classify_days(days, gross.get(c, {}), _calendar_checker(hist, c), cfg)
    return out


def load_rows(db: Session, store_id: int) -> dict[int, dict[date, SpikeRow]]:
    """Frozen rows of one store (spike classification is per store, from that store's own sales)."""
    out: dict[int, dict[date, SpikeRow]] = defaultdict(dict)
    for r in db.scalars(select(SpikeDayClassification).where(SpikeDayClassification.store_id == store_id)):
        out[r.category_key][r.day] = SpikeRow(r.day, Decimal(r.gross_units), None if r.cap_level is None else
                                               Decimal(r.cap_level), r.exceeded, r.exceed_count, r.classification,
                                               Decimal(r.adjusted_units))
    return out


def _missing_rows(stored: dict[int, dict[date, SpikeRow]], hist: History, cfg: ReplenishmentConfig,
                  until: date | None) -> list[tuple[int, SpikeRow]]:
    """Rows for every complete day up to `until` (default: yesterday) not yet stored, continuing from the stored
    rows (which are never recomputed)."""
    last_complete = today_local() - timedelta(days=1)
    until = min(until or last_complete, last_complete)
    gross, start = category_gross(hist, until)
    new = []
    for c, s in start.items():
        prior = stored.get(c, {})
        first = max(prior) + timedelta(days=1) if prior else s
        if first > until:
            continue
        days = [first + timedelta(days=i) for i in range((until - first).days + 1)]
        rows = classify_days(days, gross.get(c, {}), _calendar_checker(hist, c), cfg, prior)
        new += [(c, rows[d]) for d in days]
    return new


def ensure_rows(db: Session, hist: History, cfg: ReplenishmentConfig, until: date | None = None
                ) -> dict[int, dict[date, SpikeRow]]:
    """Freeze rows for every complete day up to `until` (default: yesterday) that has none yet,
    continuing from the stored rows. Existing rows are never recomputed. Commits only the new rows;
    a concurrent builder hitting the unique key is harmless (the rows are deterministic),
    so on conflict the stored rows are re-read."""
    new = [SpikeDayClassification(store_id=hist.store_id, category_key=c,
                                  day=r.day, gross_units=r.gross, cap_level=r.cap,
                                  exceeded=r.exceeded, exceed_count=r.count, classification=r.classification,
                                  adjusted_units=r.adjusted)
           for c, r in _missing_rows(load_rows(db, hist.store_id), hist, cfg, until)]
    if new:
        try:
            db.add_all(new)
            db.commit()
        except IntegrityError:
            db.rollback()
    return load_rows(db, hist.store_id)


def read_rows(db: Session, hist: History, cfg: ReplenishmentConfig, until: date | None = None
              ) -> dict[int, dict[date, SpikeRow]]:
    """Read-only equivalent of `ensure_rows` (used by the AI agents): stored rows plus the missing rows computed in
    memory with the same continuation rule, saving nothing. The result is identical to what `ensure_rows` would
    store, because the classification is deterministic and continues from the stored rows."""
    rows = load_rows(db, hist.store_id)
    for c, r in _missing_rows(rows, hist, cfg, until):
        rows[c][r.day] = r
    return rows
