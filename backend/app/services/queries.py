"""Read-only queries shared by dashboard, reports and AI tools."""

from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.money import ZERO, money
from app.models import (
    InventoryBalance,
    Payment,
    Product,
    ProductVariant,
    ReturnItem,
    Sale,
    SaleItem,
    SalesReturn,
    StockLocation,
)

IST = ZoneInfo("Asia/Kolkata")


def as_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt


def local_date(dt: datetime) -> date:
    return as_utc(dt).astimezone(IST).date()


def today_local() -> date:
    return datetime.now(IST).date()


def day_start_utc(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=IST).astimezone(UTC)


# ---------- store scope ----------
# store_id=None means every store (the business-wide totals, used for administrators' combined view and for callers
# that predate stores); with a store_id only that store's stock locations and sales count.


def store_locations(store_id: int):
    """Every location of the store, its In-transit location included (movement history, sales)."""
    return select(StockLocation.id).where(StockLocation.store_id == store_id).scalar_subquery()


def on_hand_locations(store_id: int):
    """The store's locations whose stock is on hand: all but the In-transit location."""
    return select(StockLocation.id).where(StockLocation.store_id == store_id,
                                          StockLocation.type != "transit").scalar_subquery()


def transit_locations(store_id: int):
    return select(StockLocation.id).where(StockLocation.store_id == store_id,
                                          StockLocation.type == "transit").scalar_subquery()


def qty_expr(store_id: int | None = None, location_id: int | None = None, *, in_transit: bool = False):
    """A variant's quantity as a SQL expression: at one location, on hand in one store (its In-transit location
    left out), in transit to one store (in_transit=True), or the business total (stock_qty, in transit included)."""
    if store_id is None and location_id is None:
        return ProductVariant.stock_qty
    where = [InventoryBalance.variant_id == ProductVariant.id]
    where.append(InventoryBalance.location_id == location_id if location_id is not None
                 else InventoryBalance.location_id.in_(transit_locations(store_id) if in_transit
                                                       else on_hand_locations(store_id)))
    return (select(func.coalesce(func.sum(InventoryBalance.quantity), 0)).where(*where)
            .correlate(ProductVariant).scalar_subquery())


def store_quantities(db: Session, variant_ids: list[int], store_id: int) -> dict[int, Decimal]:
    """Each variant's stock on hand in one store (summed over its locations, In-transit left out)."""
    if not variant_ids:
        return {}
    return {v: Decimal(q) for v, q in db.execute(
        select(InventoryBalance.variant_id, func.sum(InventoryBalance.quantity))
        .where(InventoryBalance.variant_id.in_(variant_ids),
               InventoryBalance.location_id.in_(on_hand_locations(store_id)))
        .group_by(InventoryBalance.variant_id))}


def store_sales(store_id: int):
    return select(Sale.id).where(Sale.location_id.in_(store_locations(store_id))).scalar_subquery()


def stock_value(db: Session, store_id: int | None = None) -> Decimal:
    v = db.scalar(
        select(func.coalesce(func.sum(qty_expr(store_id) * ProductVariant.avg_cost), 0)).where(
            ProductVariant.is_active.is_(True)
        )
    )
    return money(v or 0)


def low_stock_condition(store_id: int | None = None):
    """Low stock is strictly below the reorder level; stock equal to the reorder level is not low. Per store, the
    variant's reorder level applies to that store's total over its locations."""
    return qty_expr(store_id) < ProductVariant.reorder_level


def low_stock_count(db: Session, store_id: int | None = None) -> int:
    return db.scalar(
        select(func.count()).select_from(ProductVariant).where(
            ProductVariant.is_active.is_(True), low_stock_condition(store_id)
        )
    ) or 0


def daily_sales(db: Session, start: date, end: date, store_id: int | None = None) -> list[dict]:
    """Per local day between start and end inclusive: bills, gross sales, refunds, net sales."""
    lo, hi = day_start_utc(start), day_start_utc(end + timedelta(days=1))
    days = {start + timedelta(days=i): {"bills": 0, "sales": ZERO, "refunds": ZERO, "items": ZERO}
            for i in range((end - start).days + 1)}
    for created, total, items in db.execute(
        select(Sale.created_at, Sale.total, func.coalesce(func.sum(SaleItem.quantity), 0))
        .join(SaleItem, SaleItem.sale_id == Sale.id)
        .where(Sale.created_at >= lo, Sale.created_at < hi,
               *([Sale.location_id.in_(store_locations(store_id))] if store_id is not None else []))
        .group_by(Sale.id)
    ):
        d = days[local_date(created)]
        d["bills"] += 1
        d["sales"] += Decimal(total)
        d["items"] += Decimal(items)
    for created, refund in db.execute(
        select(SalesReturn.created_at, SalesReturn.refund_total).where(
            SalesReturn.created_at >= lo, SalesReturn.created_at < hi,
            *([SalesReturn.sale_id.in_(store_sales(store_id))] if store_id is not None else [])
        )
    ):
        days[local_date(created)]["refunds"] += Decimal(refund)
    return [
        {"date": d.isoformat(), "bills": v["bills"], "items": v["items"], "sales": money(v["sales"]),
         "refunds": money(v["refunds"]), "net_sales": money(v["sales"] - v["refunds"])}
        for d, v in sorted(days.items())
    ]


def top_products(db: Session, start: date, end: date, limit: int = 5, by: str = "quantity",
                 store_id: int | None = None) -> list[dict]:
    """Products ranked by net units or, with by="revenue", by net revenue, on the same basis as net sales.

    Net units = units sold on bills in the window − units returned in the window; net revenue = value of those
    bill lines (after line and bill-discount shares, GST included) − line refunds processed in the window. A return
    counts on the date it was processed, as refunds do in daily_sales, so a sale and its full return in the window
    contribute nothing. Products with only returns in the window are not listed. Ties are broken by product name."""
    lo, hi = day_start_utc(start), day_start_utc(end + timedelta(days=1))
    sold = db.execute(
        select(Product.id, Product.name, func.sum(SaleItem.quantity), func.sum(SaleItem.net_amount))
        .join(ProductVariant, ProductVariant.id == SaleItem.variant_id)
        .join(Product, Product.id == ProductVariant.product_id)
        .join(Sale, Sale.id == SaleItem.sale_id)
        .where(Sale.created_at >= lo, Sale.created_at < hi,
               *([Sale.location_id.in_(store_locations(store_id))] if store_id is not None else []))
        .group_by(Product.id, Product.name)
    ).all()
    returned = {pid: (Decimal(q), Decimal(v)) for pid, q, v in db.execute(
        select(Product.id, func.sum(ReturnItem.quantity), func.sum(ReturnItem.refund_amount))
        .join(SalesReturn, SalesReturn.id == ReturnItem.return_id)
        .join(SaleItem, SaleItem.id == ReturnItem.sale_item_id)
        .join(ProductVariant, ProductVariant.id == SaleItem.variant_id)
        .join(Product, Product.id == ProductVariant.product_id)
        .where(SalesReturn.created_at >= lo, SalesReturn.created_at < hi,
               *([SalesReturn.sale_id.in_(store_sales(store_id))] if store_id is not None else []))
        .group_by(Product.id)
    )}
    rows = []
    for pid, name, qty, value in sold:
        rq, rv = returned.get(pid, (ZERO, ZERO))
        rows.append({"product_id": pid, "name": name, "quantity": Decimal(qty) - rq,
                     "revenue": money(Decimal(value) - rv)})
    rows.sort(key=lambda r: ((-r["revenue"], -r["quantity"]) if by == "revenue" else (-r["quantity"],)) + (r["name"],))
    return rows[:limit]


def payment_mix(db: Session, start: date, end: date, store_id: int | None = None) -> list[dict]:
    lo, hi = day_start_utc(start), day_start_utc(end + timedelta(days=1))
    scope = [] if store_id is None else [or_(
        Payment.sale_id.in_(store_sales(store_id)),
        Payment.return_id.in_(select(SalesReturn.id).where(SalesReturn.sale_id.in_(store_sales(store_id)))))]
    totals: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for method, direction, amount in db.execute(
        select(Payment.method, Payment.direction, func.sum(Payment.amount))
        .where(Payment.created_at >= lo, Payment.created_at < hi, *scope)
        .group_by(Payment.method, Payment.direction)
    ):
        totals[method] += Decimal(amount) if direction == "in" else -Decimal(amount)
    return [{"method": m, "amount": money(totals.get(m, ZERO))} for m in ("cash", "upi", "card")]


def dashboard(db: Session, store_id: int | None = None) -> dict:
    """Store figures for one store; store_id=None gives the business-wide totals over every store."""
    today = today_local()
    start = today - timedelta(days=29)
    trend = daily_sales(db, start, today, store_id)
    t = trend[-1]
    return {
        "today": {"sales": t["net_sales"], "bills": t["bills"], "items_sold": t["items"]},
        "stock_value": stock_value(db, store_id),
        "low_stock_count": low_stock_count(db, store_id),
        "active_products": db.scalar(select(func.count()).select_from(Product).where(Product.is_active.is_(True))) or 0,
        "last_30_days": {"net_sales": money(sum((d["net_sales"] for d in trend), ZERO)),
                         "bills": sum(d["bills"] for d in trend)},
        "sales_trend": [{"date": d["date"], "net_sales": d["net_sales"], "bills": d["bills"]} for d in trend],
        "top_products": top_products(db, start, today, store_id=store_id),
        "payment_mix": payment_mix(db, start, today, store_id),
    }
