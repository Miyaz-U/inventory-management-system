"""Manager reports: daily sales, inventory valuation, low stock. `?format=csv` downloads a CSV."""

import csv
import io
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Query
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app.core.deps import DB, ManagerUser, StoreScope
from app.core.errors import DomainError
from app.core.money import ZERO, money, qty
from app.models import Product, ProductVariant
from app.services.queries import daily_sales, low_stock_condition, payment_mix, qty_expr, today_local, top_products

router = APIRouter(prefix="/reports", tags=["reports"])
Fmt = Literal["json", "csv"]


def _csv(name: str, rows: list[dict], columns: list[str]) -> Response:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=columns, extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow({k: (f"{v:f}" if isinstance(v, Decimal) else v) for k, v in r.items()})
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{name}.csv"'})


@router.get("/daily-sales")
def daily_sales_report(_: ManagerUser, scope: StoreScope, db: DB, start: date | None = None,
                       end: date | None = None, format: Fmt = Query("json")):
    end = end or today_local()
    start = start or end - timedelta(days=6)
    if start > end:
        raise DomainError("Start date must be on or before end date", "invalid_range")
    if (end - start).days > 366:
        raise DomainError("Date range cannot exceed one year", "invalid_range")
    days = daily_sales(db, start, end, scope)
    if format == "csv":
        return _csv(f"daily-sales-{start}-{end}", days, ["date", "bills", "items", "sales", "refunds", "net_sales"])
    totals = {k: sum((d[k] for d in days), ZERO) for k in ("items", "sales", "refunds", "net_sales")}
    return {
        "start": start.isoformat(), "end": end.isoformat(), "days": _str(days),
        "totals": _str({"bills": sum(d["bills"] for d in days), **totals}),
        "payment_mix": _str(payment_mix(db, start, end, scope)),
        "top_products": _str(top_products(db, start, end, limit=10, store_id=scope)),
    }


def _str(obj):
    """Serialise Decimals as strings, as everywhere else in the API."""
    if isinstance(obj, Decimal):
        return f"{obj:f}"
    if isinstance(obj, list):
        return [_str(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _str(v) for k, v in obj.items()}
    return obj


def _inventory_rows(db, low_only: bool, scope: int | None) -> list[dict]:
    """Stock of the store in scope (all stores when scope is None)."""
    stmt = (select(ProductVariant, qty_expr(scope)).join(Product)
            .options(joinedload(ProductVariant.product).joinedload(Product.brand),
                     joinedload(ProductVariant.product).joinedload(Product.category))
            .where(ProductVariant.is_active.is_(True), Product.is_active.is_(True))
            .order_by(Product.name, ProductVariant.sku))
    if low_only:
        stmt = stmt.where(low_stock_condition(scope))
    rows = []
    for v, store_qty in db.execute(stmt).unique():
        stock = qty(store_qty)
        rows.append({
            "sku": v.sku, "barcode": v.barcode, "product": v.product.name,
            "brand": v.product.brand.name if v.product.brand else "",
            "category": v.product.category.name if v.product.category else "",
            "size": v.size, "color": v.color, "stock_qty": stock, "reorder_level": qty(v.reorder_level),
            "shortfall": max(ZERO, qty(Decimal(v.reorder_level) - stock)),
            "avg_cost": money(v.avg_cost), "price": money(v.price),
            "stock_value": money(stock * Decimal(v.avg_cost)), "retail_value": money(stock * Decimal(v.price)),
        })
    return rows


INV_COLS = ["sku", "barcode", "product", "brand", "category", "size", "color", "stock_qty", "reorder_level",
            "avg_cost", "price", "stock_value", "retail_value"]


@router.get("/inventory")
def inventory_report(_: ManagerUser, scope: StoreScope, db: DB, format: Fmt = Query("json")):
    rows = _inventory_rows(db, low_only=False, scope=scope)
    if format == "csv":
        return _csv(f"inventory-{today_local()}", rows, INV_COLS)
    totals = {"variants": len(rows), "units": sum((r["stock_qty"] for r in rows), ZERO),
              "stock_value": sum((r["stock_value"] for r in rows), ZERO),
              "retail_value": sum((r["retail_value"] for r in rows), ZERO)}
    return {"rows": _str(rows), "totals": _str(totals)}


@router.get("/low-stock")
def low_stock_report(_: ManagerUser, scope: StoreScope, db: DB, format: Fmt = Query("json")):
    rows = _inventory_rows(db, low_only=True, scope=scope)
    if format == "csv":
        return _csv(f"low-stock-{today_local()}", rows,
                    ["sku", "barcode", "product", "brand", "size", "color", "stock_qty", "reorder_level", "shortfall"])
    return {"rows": _str(rows), "totals": {"variants": len(rows)}}
