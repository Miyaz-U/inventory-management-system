"""Builds in-memory replenishment History objects with exact timestamps, so hand-calculated scenarios run through the
production calculation code (Context, forecast, spike detection) without database setup."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from app.schemas.replenishment import ReplenishmentConfig
from app.services.point_in_time import (
    Festival,
    History,
    OrderInfo,
    PriceVersion,
    SupplierInfo,
    TransferInfo,
    VariantInfo,
)
from app.services.queries import IST
from app.services.replenishment import Context
from app.services.spike_detection import compute_all

D = Decimal


def at(d: date, hour: int = 12, minute: int = 0) -> datetime:
    """A store-local time on day d, as UTC."""
    return datetime(d.year, d.month, d.day, hour, minute, tzinfo=IST).astimezone(UTC)


def midnight(d: date) -> datetime:
    return at(d, 0)


def days(start: date, n: int) -> list[date]:
    return [start + timedelta(days=i) for i in range(n)]


class Builder:
    def __init__(self, state: str = "KA", store_id: int = 1):
        self.store_id = store_id
        self.transfers: list[TransferInfo] = []
        self.variants: dict[int, VariantInfo] = {}
        self.sales, self.returns, self.movements = [], [], []
        self.festivals: list[Festival] = []
        self.prices: list[PriceVersion] = []
        self.purchases, self.orders = [], []
        self.suppliers: dict[int, SupplierInfo] = {}
        self.state = state
        self.demo_info = None
        self._mid = 0
        self._fid = 0
        self._pid = 0

    # ---- catalogue ----
    def variant(self, vid: int, product: int = 1, cat: int = 1, price: str = "100", active: bool = True):
        self.variants[vid] = VariantInfo(vid, product, cat, f"SKU-{vid}", f"Item {vid}", D(price), active)
        return self

    # ---- stock and sales ----
    def move(self, vid: int, ts: datetime, qty) -> None:
        self._mid += 1
        self.movements.append((ts, self._mid, vid, D(qty)))

    def stock(self, vid: int, d: date, qty, hour: int = 8):
        self.move(vid, at(d, hour), qty)
        return self

    def sell(self, vid: int, d: date, qty, hour: int = 12, minute: int = 0):
        if D(qty) == 0:
            return self
        ts = at(d, hour, minute)
        self.sales.append((ts, vid, D(qty)))
        self.move(vid, ts, -D(qty))
        return self

    def ret(self, vid: int, d: date, qty, hour: int = 15):
        ts = at(d, hour)
        self.returns.append((ts, vid, D(qty)))
        self.move(vid, ts, D(qty))
        return self

    def daily(self, vid: int, start: date, n: int, qty):
        """Sell `qty` (a number or a function of the day) every day for n days."""
        for d in days(start, n):
            self.sell(vid, d, qty(d) if callable(qty) else qty)
        return self

    # ---- calendar ----
    def festival(self, name: str, start: date, end: date, recorded: datetime, pct=None, cats=(), states=(),
                 superseded: datetime | None = None, active: bool = True, simulated: bool = False, prep: int = 0,
                 lineage: int | None = None) -> Festival:
        self._fid += 1
        f = Festival(self._fid, lineage or self._fid, name, "festival", start, end, tuple(states), tuple(cats),
                     None if pct is None else D(str(pct)), prep, active, simulated, recorded, superseded)
        self.festivals.append(f)
        return f

    # ---- suppliers ----
    def supplier(self, sid: int, name: str, lead: int | None = None, charge=None, active: bool = True):
        self.suppliers[sid] = SupplierInfo(sid, name, active, lead, None if charge is None else D(str(charge)))
        return self

    def price(self, sid: int, price, valid_from: date, variant: int | None = None, product: int | None = None,
              valid_until: date | None = None, moq="1", pack="1", recorded: datetime | None = None,
              superseded: datetime | None = None, active: bool = True):
        self._pid += 1
        self.prices.append(PriceVersion(self._pid, sid, product, variant, D(str(price)), D(moq), D(pack), valid_from,
                                        valid_until, active, recorded or at(valid_from, 0), superseded))
        return self

    def purchase(self, sid: int, vid: int, d: date, cost, created: datetime | None = None):
        self.purchases.append((created or at(d, 10), d, sid, vid, D(str(cost))))
        return self

    def order(self, oid: int, sid: int, items: dict[int, tuple], approved: datetime | None,
              expected: date | None = None, cancelled=None, closed=None, receipts=()):
        o = OrderInfo(oid, sid, approved, cancelled, closed, None, expected,
                      {v: (D(str(q)), D(str(s))) for v, (q, s) in items.items()})
        o.receipts = [(ts, rd, {v: D(str(q)) for v, q in lines.items()}) for ts, rd, lines in receipts]
        self.orders.append(o)
        return self

    def transfer(self, tid: int, frm: int, to: int, items: dict[int, object], approved: datetime | None,
                 dispatched: datetime | None = None, cancelled: datetime | None = None):
        """An inter-store transfer between store ids `frm` and `to` (this history's store is self.store_id)."""
        self.transfers.append(TransferInfo(tid, frm, to, approved, dispatched, cancelled,
                                           {v: D(str(q)) for v, q in items.items()}))
        return self

    def build(self) -> History:
        return History(dict(self.variants), sorted(self.sales), sorted(self.returns),
                       sorted(self.movements, key=lambda m: (m[0], m[1])), list(self.festivals), list(self.prices),
                       sorted(self.purchases), list(self.orders), dict(self.suppliers), self.state, self.demo_info,
                       self.store_id, [], list(self.transfers))


def context(hist: History, t: datetime, cfg: ReplenishmentConfig | None = None, calendar_t: datetime | None = None,
            spikes=None) -> Context:
    """Context with spike rows recomputed up to the day before T (identical to the frozen rows)."""
    cfg = cfg or ReplenishmentConfig()
    if spikes is None:
        from app.services.queries import local_date
        spikes = compute_all(hist, cfg, local_date(t) - timedelta(days=1))
    return Context(hist, cfg, t, spikes, calendar_t)
