"""Read-only queries shared by dashboard, reports and AI tools."""

from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.money import ZERO, money
from app.models import Payment, Product, ProductVariant, ReturnItem, Sale, SaleItem, SalesReturn

IST = ZoneInfo("Asia/Kolkata")


def as_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt


def local_date(dt: datetime) -> date:
    return as_utc(dt).astimezone(IST).date()


def today_local() -> date:
    return datetime.now(IST).date()


def day_start_utc(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=IST).astimezone(UTC)


def stock_value(db: Session) -> Decimal:
    v = db.scalar(
        select(func.coalesce(func.sum(ProductVariant.stock_qty * ProductVariant.avg_cost), 0)).where(
            ProductVariant.is_active.is_(True)
        )
    )
    return money(v or 0)


def low_stock_condition():
    """Low stock is strictly below the reorder level; stock equal to the reorder level is not low."""
    return ProductVariant.stock_qty < ProductVariant.reorder_level


def low_stock_count(db: Session) -> int:
    return db.scalar(
        select(func.count()).select_from(ProductVariant).where(
            ProductVariant.is_active.is_(True), low_stock_condition()
        )
    ) or 0


def daily_sales(db: Session, start: date, end: date) -> list[dict]:
    """Per local day between start and end inclusive: bills, gross sales, refunds, net sales."""
    lo, hi = day_start_utc(start), day_start_utc(end + timedelta(days=1))
    days = {start + timedelta(days=i): {"bills": 0, "sales": ZERO, "refunds": ZERO, "items": ZERO}
            for i in range((end - start).days + 1)}
    for created, total, items in db.execute(
        select(Sale.created_at, Sale.total, func.coalesce(func.sum(SaleItem.quantity), 0))
        .join(SaleItem, SaleItem.sale_id == Sale.id)
        .where(Sale.created_at >= lo, Sale.created_at < hi)
        .group_by(Sale.id)
    ):
        d = days[local_date(created)]
        d["bills"] += 1
        d["sales"] += Decimal(total)
        d["items"] += Decimal(items)
    for created, refund in db.execute(
        select(SalesReturn.created_at, SalesReturn.refund_total).where(
            SalesReturn.created_at >= lo, SalesReturn.created_at < hi
        )
    ):
        days[local_date(created)]["refunds"] += Decimal(refund)
    return [
        {"date": d.isoformat(), "bills": v["bills"], "items": v["items"], "sales": money(v["sales"]),
         "refunds": money(v["refunds"]), "net_sales": money(v["sales"] - v["refunds"])}
        for d, v in sorted(days.items())
    ]


def top_products(db: Session, start: date, end: date, limit: int = 5, by: str = "quantity") -> list[dict]:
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
        .where(Sale.created_at >= lo, Sale.created_at < hi)
        .group_by(Product.id, Product.name)
    ).all()
    returned = {pid: (Decimal(q), Decimal(v)) for pid, q, v in db.execute(
        select(Product.id, func.sum(ReturnItem.quantity), func.sum(ReturnItem.refund_amount))
        .join(SalesReturn, SalesReturn.id == ReturnItem.return_id)
        .join(SaleItem, SaleItem.id == ReturnItem.sale_item_id)
        .join(ProductVariant, ProductVariant.id == SaleItem.variant_id)
        .join(Product, Product.id == ProductVariant.product_id)
        .where(SalesReturn.created_at >= lo, SalesReturn.created_at < hi)
        .group_by(Product.id)
    )}
    rows = []
    for pid, name, qty, value in sold:
        rq, rv = returned.get(pid, (ZERO, ZERO))
        rows.append({"product_id": pid, "name": name, "quantity": Decimal(qty) - rq,
                     "revenue": money(Decimal(value) - rv)})
    rows.sort(key=lambda r: ((-r["revenue"], -r["quantity"]) if by == "revenue" else (-r["quantity"],)) + (r["name"],))
    return rows[:limit]


def payment_mix(db: Session, start: date, end: date) -> list[dict]:
    lo, hi = day_start_utc(start), day_start_utc(end + timedelta(days=1))
    totals: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for method, direction, amount in db.execute(
        select(Payment.method, Payment.direction, func.sum(Payment.amount))
        .where(Payment.created_at >= lo, Payment.created_at < hi)
        .group_by(Payment.method, Payment.direction)
    ):
        totals[method] += Decimal(amount) if direction == "in" else -Decimal(amount)
    return [{"method": m, "amount": money(totals.get(m, ZERO))} for m in ("cash", "upi", "card")]


def dashboard(db: Session) -> dict:
    today = today_local()
    start = today - timedelta(days=29)
    trend = daily_sales(db, start, today)
    t = trend[-1]
    return {
        "today": {"sales": t["net_sales"], "bills": t["bills"], "items_sold": t["items"]},
        "stock_value": stock_value(db),
        "low_stock_count": low_stock_count(db),
        "active_products": db.scalar(select(func.count()).select_from(Product).where(Product.is_active.is_(True))) or 0,
        "last_30_days": {"net_sales": money(sum((d["net_sales"] for d in trend), ZERO)),
                         "bills": sum(d["bills"] for d in trend)},
        "sales_trend": [{"date": d["date"], "net_sales": d["net_sales"], "bills": d["bills"]} for d in trend],
        "top_products": top_products(db, start, today),
        "payment_mix": payment_mix(db, start, today),
    }
