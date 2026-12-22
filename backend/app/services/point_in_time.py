"""Point-in-time data layer for replenishment (approved plan §6.0): "what did the app know at instant T?".

History is loaded once as plain values. Every accessor takes T and only returns records whose availability timestamp is
before T:

    sale                     Sale.created_at
    return                   SalesReturn.created_at (processing time, never the original sale date)
    stock movement           StockMovement.created_at
    purchase (price history) Purchase.created_at
    order approval / cancel / close-short / receipt   their own timestamps
    supplier price, calendar version   recorded_at < T and (superseded_at IS NULL or superseded_at >= T)

The one documented exception: supplier lead time, order charge and active flag are current values (not versioned).
Live plans and backtests use the same accessors, so the same rule applies to both. Nothing here writes to the database.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session, aliased

from app.models import (
    FestivalEvent,
    Product,
    ProductVariant,
    Purchase,
    PurchaseItem,
    PurchaseOrder,
    PurchaseOrderItem,
    PurchaseOrderReceipt,
    ReturnItem,
    Sale,
    SaleItem,
    SalesReturn,
    StockLocation,
    StockMovement,
    StockTransfer,
    StockTransferItem,
    Store,
    StoreSettings,
    Supplier,
    SupplierPrice,
)
from app.services.queries import as_utc, day_start_utc, local_date
from app.services.stores import primary_store

D0 = Decimal("0")


def end_of_day(d: date) -> datetime:
    """The instant a store day ends (next local midnight, UTC)."""
    return day_start_utc(d + timedelta(days=1))


def known_at(recorded_at: datetime, superseded_at: datetime | None, t: datetime) -> bool:
    """Version visibility rule shared by prices and calendar entries."""
    return as_utc(recorded_at) < t and (superseded_at is None or as_utc(superseded_at) >= t)


@dataclass(frozen=True)
class VariantInfo:
    id: int
    product_id: int
    category_key: int  # category id, 0 = uncategorised
    sku: str
    label: str
    price: Decimal  # current selling price (for lost-sales estimates only)
    is_active: bool


@dataclass(frozen=True)
class Festival:
    id: int
    lineage_id: int
    name: str
    type: str
    start_date: date
    end_date: date
    states: tuple[str, ...]
    category_ids: tuple[int, ...]
    expected_change_pct: Decimal | None
    prep_days: int
    is_active: bool
    is_simulated: bool
    recorded_at: datetime
    superseded_at: datetime | None

    def applies(self, category_key: int, state: str) -> bool:
        return (self.is_active and (not self.category_ids or category_key in self.category_ids)
                and (not self.states or state in self.states))

    def days(self) -> list[date]:
        return [self.start_date + timedelta(days=i) for i in range((self.end_date - self.start_date).days + 1)]


@dataclass(frozen=True)
class PriceVersion:
    id: int
    supplier_id: int
    product_id: int | None
    variant_id: int | None
    unit_price: Decimal
    min_order_qty: Decimal
    pack_size: Decimal
    valid_from: date
    valid_until: date | None
    is_active: bool
    recorded_at: datetime
    superseded_at: datetime | None


@dataclass(frozen=True)
class SupplierInfo:  # current values only (documented exception)
    id: int
    name: str
    is_active: bool
    lead_time_days: int | None
    order_charge: Decimal | None


@dataclass
class OrderInfo:
    id: int
    supplier_id: int
    approved_at: datetime | None
    cancelled_at: datetime | None
    closed_at: datetime | None
    rejected_at: datetime | None
    expected_date: date | None
    items: dict[int, tuple[Decimal, Decimal]]  # variant -> (ordered, short_closed)
    receipts: list[tuple[datetime, date, dict[int, Decimal]]] = field(default_factory=list)


@dataclass
class TransferInfo:
    """An inter-store transfer touching this store. Lines are fixed once the transfer leaves draft."""
    id: int
    from_store: int
    to_store: int
    approved_at: datetime | None
    dispatched_at: datetime | None
    cancelled_at: datetime | None
    items: dict[int, Decimal]


@dataclass
class History:
    variants: dict[int, VariantInfo]
    sales: list[tuple[datetime, int, Decimal]]  # (ts, variant, qty), sorted
    returns: list[tuple[datetime, int, Decimal]]
    movements: list[tuple[datetime, int, int, Decimal]]  # (ts, id, variant, qty), sorted; the store's own locations
    festivals: list[Festival]
    prices: list[PriceVersion]
    purchases: list[tuple[datetime, date, int, int, Decimal]]  # (ts, purchase_date, supplier, variant, unit_cost)
    orders: list[OrderInfo]
    suppliers: dict[int, SupplierInfo]
    state_code: str
    demo_info: dict | None
    store_id: int = 0  # the store this history describes (stock, sales, returns and incoming orders are its own)
    # Movements at the store's In-transit location (stock dispatched to it and not yet received). Kept apart so that
    # transit stock is never "on hand" and never makes a day count as in stock; it is part of the stock position.
    transit_movements: list[tuple[datetime, int, int, Decimal]] = field(default_factory=list)
    # Inter-store transfers to or from this store (multi-store Phase 3: approved, not yet dispatched).
    transfers: list[TransferInfo] = field(default_factory=list)

    # ---------- derived, point-in-time ----------

    @property
    def data_is_simulated(self) -> bool:
        return bool(self.demo_info and self.demo_info.get("simulated"))

    def _first_real_sale(self) -> datetime | None:
        """Time of the first sale recorded after demo seeding (i.e. real business data), if any."""
        seeded = self.demo_info.get("seeded_at") if self.demo_info else None
        cached = self.__dict__.get("_first_real")
        if cached is None or cached[0] != seeded:
            cut = as_utc(datetime.fromisoformat(seeded)) if seeded else None
            first = next((ts for ts, _, _ in self.sales if ts >= cut), None) if cut else None
            self.__dict__["_first_real"] = cached = (seeded, first)
        return cached[1]

    def data_label(self, t: datetime) -> str:
        """What the data known at t is: "actual", "simulated" (demo only) or "mixed" (demo + real sales)."""
        if not self.data_is_simulated:
            return "actual"
        first_real = self._first_real_sale()
        return "mixed" if first_real is not None and first_real < t else "simulated"

    def festivals_known(self, t: datetime) -> list[Festival]:
        """Calendar versions known at t. Simulated (fictional demo) entries are included only while the data known
        at t is purely simulated; with actual or mixed data they are ignored entirely."""
        simulated_ok = self.data_label(t) == "simulated"
        return [f for f in self.festivals if known_at(f.recorded_at, f.superseded_at, t)
                and (not f.is_simulated or simulated_ok)]

    def calendar_days(self, category_key: int, t: datetime) -> dict[date, list[Festival]]:
        out: dict[date, list[Festival]] = defaultdict(list)
        for f in self.festivals_known(t):
            if f.applies(category_key, self.state_code):
                for d in f.days():
                    out[d].append(f)
        return out

    def prices_known(self, t: datetime) -> list[PriceVersion]:
        return [p for p in self.prices if known_at(p.recorded_at, p.superseded_at, t)]

    def on_hand(self, t: datetime) -> dict[int, Decimal]:
        out: dict[int, Decimal] = defaultdict(lambda: D0)
        for ts, _, v, q in self.movements:
            if ts >= t:
                break
            out[v] += q
        return out

    def in_transit(self, t: datetime) -> dict[int, Decimal]:
        """Stock transferred to this store from another and not yet received (or written off) at t."""
        out: dict[int, Decimal] = defaultdict(lambda: D0)
        for ts, _, v, q in self.transit_movements:
            if ts >= t:
                break
            out[v] += q
        return {v: q for v, q in out.items() if q != 0}

    def approved_transfers(self, t: datetime) -> tuple[dict[int, Decimal], dict[int, Decimal]]:
        """(inbound, outbound) quantities on transfers approved before t and not dispatched or cancelled before t.
        Inbound counts as incoming for this store; outbound is reserved (it is about to leave this store). Once
        dispatched, the stock is in transit (inbound) or already gone from the source (outbound)."""
        inbound: dict[int, Decimal] = defaultdict(lambda: D0)
        outbound: dict[int, Decimal] = defaultdict(lambda: D0)
        for x in self.transfers:
            if x.approved_at is None or x.approved_at >= t:
                continue
            if (x.dispatched_at and x.dispatched_at < t) or (x.cancelled_at and x.cancelled_at < t):
                continue
            side = inbound if x.to_store == self.store_id else outbound if x.from_store == self.store_id else None
            if side is not None:
                for v, q in x.items.items():
                    side[v] += q
        return dict(inbound), dict(outbound)

    def incoming(self, t: datetime) -> dict[int, list[tuple[date | None, Decimal, int]]]:
        """Confirmed incoming stock at t: ordered − received − written off, on orders approved before t that were not
        cancelled or closed short before t. Drafts, pending and rejected orders never count."""
        out: dict[int, list] = defaultdict(list)
        for o in self.orders:
            if o.approved_at is None or o.approved_at >= t:
                continue
            if o.cancelled_at and o.cancelled_at < t:
                continue
            closed = o.closed_at is not None and o.closed_at < t
            received: dict[int, Decimal] = defaultdict(lambda: D0)
            for ts, _, lines in o.receipts:
                if ts < t:
                    for v, q in lines.items():
                        received[v] += q
            for v, (ordered, short) in o.items.items():
                rem = ordered - received[v] - (short if closed else D0)
                if rem > 0:
                    out[v].append((o.expected_date, rem, o.id))
        return out

    def on_time_record(self, supplier_id: int, t: datetime) -> tuple[int, int]:
        """(completed orders, on time) for orders fully received by receipts before t."""
        n = on_time = 0
        for o in self.orders:
            if o.supplier_id != supplier_id or o.approved_at is None or o.approved_at >= t:
                continue
            rec = [r for r in o.receipts if r[0] < t]
            got: dict[int, Decimal] = defaultdict(lambda: D0)
            for _, _, lines in rec:
                for v, q in lines.items():
                    got[v] += q
            if rec and all(got[v] >= q for v, (q, _) in o.items.items()):
                n += 1
                if o.expected_date is None or max(r[1] for r in rec) <= o.expected_date:
                    on_time += 1
        return n, on_time

    def daily_units(self, t: datetime, start: date) -> tuple[dict, dict, dict]:
        """Per variant: gross[d], returned[d] for complete days in [start, day(t)), and today's net units before t."""
        d0 = local_date(t)
        gross: dict[int, dict[date, Decimal]] = defaultdict(lambda: defaultdict(lambda: D0))
        returned: dict[int, dict[date, Decimal]] = defaultdict(lambda: defaultdict(lambda: D0))
        today: dict[int, Decimal] = defaultdict(lambda: D0)
        for rows, target, sign in ((self.sales, gross, 1), (self.returns, returned, -1)):
            for ts, v, q in rows:
                if ts >= t:
                    break
                d = local_date(ts)
                if d == d0:
                    today[v] += sign * q
                elif d >= start:
                    target[v][d] += q
        return gross, returned, today

    def first_movement_day(self, t: datetime) -> dict[int, date]:
        out: dict[int, date] = {}
        for ts, _, v, _ in self.movements:
            if ts >= t:
                break
            out.setdefault(v, local_date(ts))
        return out

    def stock_weights(self, t: datetime, partial: Decimal) -> dict[int, dict[date, Decimal]]:
        """Approximate in-stock weight per variant and complete day before day(t), rebuilt only from movements before
        t (§6.1): 1 = opened above zero and never reached zero; 0 = opened at zero and nothing received; `partial` =
        reached zero during the day, or opened at zero and restocked. Days before a variant's first movement are
        absent (excluded)."""
        d0 = local_date(t)
        by_variant: dict[int, list[tuple[date, Decimal]]] = defaultdict(list)
        for ts, _, v, q in self.movements:
            if ts >= t:
                break
            by_variant[v].append((local_date(ts), q))
        out: dict[int, dict[date, Decimal]] = {}
        one = Decimal(1)
        for v, mv in by_variant.items():
            w: dict[date, Decimal] = {}
            bal = D0
            i, day = 0, mv[0][0]
            while day < d0:
                opening = bal
                reached_zero = received = False
                while i < len(mv) and mv[i][0] == day:
                    q = mv[i][1]
                    bal += q
                    received |= q > 0
                    reached_zero |= bal <= 0
                    i += 1
                if opening > 0 and not reached_zero:
                    w[day] = one
                elif opening <= 0 and not received:
                    w[day] = D0
                else:
                    w[day] = partial
                day += timedelta(days=1)
            out[v] = w
        return out


def load_history(db: Session, store: Store | None = None) -> History:
    """Load everything once (read-only). Callers then ask point-in-time questions with an explicit T.

    Per store (default: the first store): its sales, returns, stock movements and purchase orders come from its own
    stock locations, and festivals apply by its state. Catalogue, suppliers, supplier prices and purchase-price
    history are business-wide (one buying function, one weighted-average cost per variant)."""
    store = store or primary_store(db)
    locs = select(StockLocation.id).where(StockLocation.store_id == store.id,
                                          StockLocation.type != "transit").scalar_subquery()
    transit = select(StockLocation.id).where(StockLocation.store_id == store.id,
                                             StockLocation.type == "transit").scalar_subquery()
    variants = {}
    for v, p in db.execute(select(ProductVariant, Product).join(Product, ProductVariant.product_id == Product.id)):
        variants[v.id] = VariantInfo(v.id, p.id, p.category_id or 0, v.sku, f"{p.name} {v.size}/{v.color}",
                                     Decimal(v.price_override if v.price_override is not None else p.selling_price),
                                     bool(v.is_active and p.is_active))
    sales = sorted((as_utc(ts), v, Decimal(q)) for ts, v, q in db.execute(
        select(Sale.created_at, SaleItem.variant_id, SaleItem.quantity).join(Sale, SaleItem.sale_id == Sale.id)
        .where(Sale.location_id.in_(locs))))
    returns = sorted((as_utc(ts), v, Decimal(q)) for ts, v, q in db.execute(
        select(SalesReturn.created_at, SaleItem.variant_id, ReturnItem.quantity)
        .join(SalesReturn, ReturnItem.return_id == SalesReturn.id)
        .join(SaleItem, ReturnItem.sale_item_id == SaleItem.id)
        .join(Sale, SaleItem.sale_id == Sale.id).where(Sale.location_id.in_(locs))))
    movements = sorted((as_utc(ts), i, v, Decimal(q)) for ts, i, v, q in db.execute(
        select(StockMovement.created_at, StockMovement.id, StockMovement.variant_id, StockMovement.quantity)
        .where(StockMovement.location_id.in_(locs))))
    transit_movements = sorted((as_utc(ts), i, v, Decimal(q)) for ts, i, v, q in db.execute(
        select(StockMovement.created_at, StockMovement.id, StockMovement.variant_id, StockMovement.quantity)
        .where(StockMovement.location_id.in_(transit))))
    festivals = [Festival(f.id, f.lineage_id or f.id, f.name, f.type, f.start_date, f.end_date,
                          tuple(f.states or ()), tuple(f.category_ids or ()),
                          None if f.expected_change_pct is None else Decimal(f.expected_change_pct), f.prep_days,
                          f.is_active, f.is_simulated, as_utc(f.recorded_at),
                          None if f.superseded_at is None else as_utc(f.superseded_at))
                 for f in db.scalars(select(FestivalEvent).order_by(FestivalEvent.id))]
    prices = [PriceVersion(p.id, p.supplier_id, p.product_id, p.variant_id, Decimal(p.unit_price),
                           Decimal(p.min_order_qty), Decimal(p.pack_size), p.valid_from, p.valid_until, p.is_active,
                           as_utc(p.recorded_at), None if p.superseded_at is None else as_utc(p.superseded_at))
              for p in db.scalars(select(SupplierPrice).order_by(SupplierPrice.id))]
    purchases = sorted((as_utc(ts), pd, s, v, Decimal(c)) for ts, pd, s, v, c in db.execute(
        select(Purchase.created_at, Purchase.purchase_date, Purchase.supplier_id, PurchaseItem.variant_id,
               PurchaseItem.unit_cost).join(Purchase, PurchaseItem.purchase_id == Purchase.id)))
    orders: dict[int, OrderInfo] = {}
    for o in db.scalars(select(PurchaseOrder).where(PurchaseOrder.location_id.in_(locs))):
        orders[o.id] = OrderInfo(o.id, o.supplier_id, o.approved_at and as_utc(o.approved_at),
                                 o.cancelled_at and as_utc(o.cancelled_at), o.closed_at and as_utc(o.closed_at),
                                 o.rejected_at and as_utc(o.rejected_at), o.expected_date, {})
    for i in db.scalars(select(PurchaseOrderItem).where(PurchaseOrderItem.purchase_order_id.in_(list(orders)))):
        orders[i.purchase_order_id].items[i.variant_id] = (Decimal(i.quantity), Decimal(i.short_closed_qty or 0))
    for r in db.scalars(select(PurchaseOrderReceipt).where(PurchaseOrderReceipt.purchase_order_id.in_(list(orders)))
                        .order_by(PurchaseOrderReceipt.id)):
        lines = {int(ln["variant_id"]): Decimal(ln["quantity"]) for ln in (r.request or {}).get("lines", [])}
        orders[r.purchase_order_id].receipts.append((as_utc(r.created_at), r.received_date, lines))
    suppliers = {s.id: SupplierInfo(s.id, s.name, s.is_active, s.lead_time_days,
                                    None if s.order_charge is None else Decimal(s.order_charge))
                 for s in db.scalars(select(Supplier))}
    src, dst = aliased(StockLocation), aliased(StockLocation)
    transfers: dict[int, TransferInfo] = {}
    for x, fs, ts in db.execute(
            select(StockTransfer, src.store_id, dst.store_id)
            .join(src, StockTransfer.from_location_id == src.id).join(dst, StockTransfer.to_location_id == dst.id)
            .where(StockTransfer.approved_at.is_not(None), (src.store_id == store.id) | (dst.store_id == store.id))):
        transfers[x.id] = TransferInfo(x.id, fs, ts, as_utc(x.approved_at), x.dispatched_at and as_utc(x.dispatched_at),
                                       x.cancelled_at and as_utc(x.cancelled_at), {})
    for i in db.scalars(select(StockTransferItem).where(StockTransferItem.transfer_id.in_(list(transfers)))):
        transfers[i.transfer_id].items[i.variant_id] = Decimal(i.quantity)
    st = db.get(StoreSettings, 1)
    return History(variants, sales, returns, movements, festivals, prices, purchases, list(orders.values()), suppliers,
                   store.state_code or "", st.demo_data_info if st else None, store.id, transit_movements,
                   list(transfers.values()))
