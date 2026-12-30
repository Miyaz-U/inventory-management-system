"""Read-only business tools for the agents.

Each tool validates its arguments with Pydantic, bounds periods (≤ 365 days) and rows (≤ 50), and
reuses the same query services as the dashboard and reports. Tools receive a session whose flushes
are blocked (see `read_only_session`), so even a faulty tool cannot write business data.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import event, func, or_, select
from sqlalchemy.orm import Session

from app.core.money import ZERO, money
from app.models import Category, Product, ProductVariant, Sale, SaleItem, StockMovement
from app.services import queries
from app.services.queries import day_start_utc, today_local


class ReadOnlyViolation(RuntimeError):
    pass


def _block_writes(session, flush_context, instances):
    if session.info.get("read_only"):
        raise ReadOnlyViolation("AI tools have read-only access; writes are not allowed")


def _block_statements(state):
    """Only SELECT statements (and the ORM's own loads) may run: Core insert/update/delete and raw SQL are refused
    before they reach the database, so they cannot bypass the flush guard."""
    if state.session.info.get("read_only") and not state.is_select:
        raise ReadOnlyViolation("AI tools have read-only access; only SELECT statements are allowed")


def _block_commit(session):
    if session.info.get("read_only"):
        raise ReadOnlyViolation("AI tools have read-only access; a commit is not allowed")


def read_only_session(db: Session) -> Session:
    """Mark a session read-only: any flush, commit or non-SELECT statement raises. Caller must roll back / close it.
    (Statements on a raw connection taken from the session are not covered; AI code never does that.)"""
    db.info["read_only"] = True
    for name, fn in (("before_flush", _block_writes), ("do_orm_execute", _block_statements),
                     ("before_commit", _block_commit)):
        if not event.contains(db, name, fn):
            event.listen(db, name, fn)
    return db


def s(v) -> str:
    return f"{v:f}" if isinstance(v, Decimal) else str(v)


class Period(BaseModel):
    days: int = Field(30, ge=1, le=365)


class Limit(BaseModel):
    limit: int = Field(10, ge=1, le=50)


class PeriodLimit(Period, Limit):
    pass


class TopProductsArgs(PeriodLimit):
    by: Literal["quantity", "revenue"] = "quantity"


class NoArgs(BaseModel):
    pass


def _range(days: int):
    end = today_local()
    return end - timedelta(days=days - 1), end


# ---------------------------------------------------------------- store scope
# Every figure is the store the question was asked in (set by the /ai/ask endpoint from the active store); tools
# called outside an assistant run use the first store.


def store_id(db: Session) -> int:
    sid = db.info.get("ai_store_id")
    if sid is None:
        from app.services.stores import primary_store
        sid = primary_store(db).id
    return sid


# ---------------------------------------------------------------- inventory tools


def stock_summary(db: Session, _: NoArgs) -> dict:
    sid = store_id(db)
    q = queries.qty_expr(sid)
    units, variants = db.execute(
        select(func.coalesce(func.sum(q), 0), func.count(ProductVariant.id))
        .where(ProductVariant.is_active.is_(True))).one()
    out_of_stock = db.scalar(select(func.count()).select_from(ProductVariant).where(
        ProductVariant.is_active.is_(True), q <= 0))
    out = {"stock_value": s(queries.stock_value(db, sid)), "units": s(Decimal(units)), "active_variants": variants,
           "low_stock_variants": queries.low_stock_count(db, sid), "out_of_stock_variants": out_of_stock}
    if sid is not None:  # per store: units on hand above; transfers dispatched to it and not yet received here
        transit = db.scalar(select(func.coalesce(func.sum(queries.qty_expr(sid, in_transit=True)), 0))
                            .where(ProductVariant.is_active.is_(True)))
        out["in_transit_units"] = s(Decimal(transit or 0))
    return out


def _variant_row(v: ProductVariant, stock) -> dict:
    return {"sku": v.sku, "product": v.product.name, "size": v.size, "color": v.color,
            "stock": s(Decimal(stock).normalize()), "reorder_level": s(Decimal(v.reorder_level).normalize())}


def low_stock_items(db: Session, a: Limit) -> dict:
    sid = store_id(db)
    q = queries.qty_expr(sid)
    rows = db.execute(select(ProductVariant, q).join(Product).where(
        ProductVariant.is_active.is_(True), Product.is_active.is_(True),
        queries.low_stock_condition(sid))
        .order_by(q, Product.name).limit(a.limit)).all()
    # `_skus`: every variant below its reorder level (the configured threshold) — used to check what the
    # agents and the model claim is low stock; not shown in the assistant's data tables.
    all_low = db.scalars(select(ProductVariant.sku).join(Product).where(
        ProductVariant.is_active.is_(True), Product.is_active.is_(True),
        queries.low_stock_condition(sid))).all()
    return {"items": [_variant_row(v, st) for v, st in rows], "total_low": len(all_low), "_skus": list(all_low)}


def stock_by_category(db: Session, _: NoArgs) -> dict:
    q = queries.qty_expr(store_id(db))
    rows = db.execute(
        select(func.coalesce(Category.name, "Uncategorised"), func.sum(q), func.sum(q * ProductVariant.avg_cost))
        .select_from(ProductVariant).join(Product).outerjoin(Category, Category.id == Product.category_id)
        .where(ProductVariant.is_active.is_(True)).group_by(Category.name).order_by(Category.name)).all()
    return {"categories": [{"category": c, "units": s(Decimal(u or 0).normalize()), "value": s(money(v or 0))}
                           for c, u, v in rows]}


WILDCARDS = {"", "*", "%", "all", "any", "every", "everything"}


class VariantQuery(BaseModel):
    query: str | None = Field(None, max_length=60)
    limit: int = Field(50, ge=1, le=100)


def variant_stock(db: Session, a: VariantQuery) -> dict:
    """Active variants, filtered exactly like the Stock page (GET /inventory); a wildcard lists them all."""
    term = (a.query or "").strip().strip("*%").strip()
    term = "" if term.lower() in WILDCARDS else term
    cond = [ProductVariant.is_active.is_(True)]
    if term:
        like = f"%{term}%"
        cond.append(or_(ProductVariant.sku.ilike(like), ProductVariant.barcode == term, Product.name.ilike(like),
                        Product.style_code.ilike(like)))
    total = db.scalar(select(func.count()).select_from(ProductVariant).join(Product).where(*cond))
    rows = db.execute(select(ProductVariant, queries.qty_expr(store_id(db))).join(Product).where(*cond)
                      .order_by(Product.name, ProductVariant.id).limit(a.limit)).all()
    return {"query": term or "*", "total": total, "listed": len(rows), "truncated": total > len(rows),
            "variants": [_variant_row(v, st) for v, st in rows]}


def recent_movements(db: Session, a: Period) -> dict:
    since = day_start_utc(_range(a.days)[0])
    rows = db.execute(select(StockMovement.type, func.count(), func.sum(StockMovement.quantity))
                      .where(StockMovement.created_at >= since,
                             StockMovement.location_id.in_(queries.store_locations(store_id(db))))
                      .group_by(StockMovement.type)).all()
    return {"days": a.days, "by_type": {t: {"count": n, "quantity": s(Decimal(q).normalize())} for t, n, q in rows}}


def dead_stock(db: Session, a: PeriodLimit) -> dict:
    since = day_start_utc(_range(a.days)[0])
    sid = store_id(db)
    q = queries.qty_expr(sid)
    sold = select(SaleItem.variant_id).join(Sale).where(Sale.created_at >= since,
                                                        Sale.location_id.in_(queries.store_locations(sid)))
    cond = (ProductVariant.is_active.is_(True), q > 0, ProductVariant.id.not_in(sold))
    rows = db.execute(select(ProductVariant, q).join(Product).where(*cond)
                      .order_by((q * ProductVariant.avg_cost).desc()).limit(a.limit)).all()
    all_skus = db.scalars(select(ProductVariant.sku).where(*cond)).all()
    value = sum((Decimal(st) * Decimal(v.avg_cost) for v, st in rows), ZERO)
    return {"days": a.days, "items": [_variant_row(v, st) | {"value": s(money(Decimal(st) * Decimal(v.avg_cost)))}
                                      for v, st in rows], "listed_value": s(money(value)), "_skus": list(all_skus)}


# ---------------------------------------------------------------- sales tools


def sales_summary(db: Session, a: Period) -> dict:
    days = queries.daily_sales(db, *_range(a.days), store_id(db))
    net = sum((d["net_sales"] for d in days), ZERO)
    bills = sum(d["bills"] for d in days)
    half = len(days) // 2
    first, second = (sum((d["net_sales"] for d in part), ZERO) for part in (days[:half], days[half:]))
    return {"days": a.days, "net_sales": s(net), "gross_sales": s(sum((d["sales"] for d in days), ZERO)),
            "refunds": s(sum((d["refunds"] for d in days), ZERO)), "bills": bills,
            "items_sold": s(sum((d["items"] for d in days), ZERO).normalize()),
            "avg_bill_value": s(money(net / bills) if bills else ZERO),
            "first_half_net": s(first), "second_half_net": s(second)}


def top_products(db: Session, a: TopProductsArgs) -> dict:
    rows = queries.top_products(db, *_range(a.days), limit=a.limit, by=a.by, store_id=store_id(db))
    return {"days": a.days, "ranked_by": a.by,
            "revenue_basis": ("net revenue: value of the product's bill lines after discounts, "
                              "minus refunds processed in the period"),
            "products": [{"name": r["name"], "quantity": s(r["quantity"].normalize()),
                          "revenue": s(r["revenue"])} for r in rows]}


def _sold(db: Session, days: int, *cols):
    start, _ = _range(days)
    return db.execute(
        select(*cols, func.sum(SaleItem.quantity - SaleItem.returned_qty), func.sum(SaleItem.net_amount))
        .select_from(SaleItem).join(Sale).join(ProductVariant, ProductVariant.id == SaleItem.variant_id)
        .join(Product, Product.id == ProductVariant.product_id).outerjoin(Category, Category.id == Product.category_id)
        .where(Sale.created_at >= day_start_utc(start),
               Sale.location_id.in_(queries.store_locations(store_id(db)))).group_by(*cols)
        .order_by(func.sum(SaleItem.net_amount).desc())).all()


def sales_by_category(db: Session, a: Period) -> dict:
    return {"days": a.days, "categories": [
        {"category": c or "Uncategorised", "quantity": s(Decimal(q).normalize()), "revenue": s(money(r))}
        for c, q, r in _sold(db, a.days, Category.name)]}


def sales_by_size_color(db: Session, a: Period) -> dict:
    return {"days": a.days,
            "sizes": [{"size": k, "quantity": s(Decimal(q).normalize()), "revenue": s(money(r))}
                      for k, q, r in _sold(db, a.days, SaleItem.size)][:20],
            "colors": [{"color": k, "quantity": s(Decimal(q).normalize()), "revenue": s(money(r))}
                       for k, q, r in _sold(db, a.days, SaleItem.color)][:20]}


def payment_mix(db: Session, a: Period) -> dict:
    return {"days": a.days, "methods": [{"method": m["method"], "amount": s(m["amount"])}
                                        for m in queries.payment_mix(db, *_range(a.days), store_id(db))]}


def daily_trend(db: Session, a: Period) -> dict:
    days = queries.daily_sales(db, *_range(min(a.days, 60)), store_id(db))
    return {"days": [{"date": d["date"], "net_sales": s(d["net_sales"]), "bills": d["bills"]} for d in days]}


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    args: type[BaseModel]
    fn: Callable[[Session, BaseModel], dict]


def _t(fn, args, description):
    return Tool(fn.__name__, description, args, fn)


INVENTORY_TOOLS = {t.name: t for t in (
    _t(stock_summary, NoArgs, "Stock value at cost, units, active/low/out-of-stock variant counts"),
    _t(low_stock_items, Limit, "Variants below their reorder level (limit ≤ 50)"),
    _t(stock_by_category, NoArgs, "Units and stock value by category"),
    _t(variant_stock, VariantQuery, "Active variants with SKU, product, colour, size, stock and reorder level; "
       "query filters by product name, style code, SKU or barcode, and '*' or no query lists all"),
    _t(recent_movements, Period, "Stock movement counts and quantities by type over the last N days"),
    _t(dead_stock, PeriodLimit, "In-stock variants with no sales in the last N days, highest value first"),
)}

SALES_TOOLS = {t.name: t for t in (
    _t(sales_summary, Period, "Store-wide totals over the last N days (all products together, never one "
       "product): gross sales, refunds, net sales (gross minus refunds), bills, items sold, average bill"),
    _t(top_products, TopProductsArgs, "Products ranked by units sold (by='quantity') or by revenue "
       "(by='revenue') over the last N days, with each product's own quantity and revenue; the only source of "
       "product names and product-level sales figures"),
    _t(sales_by_category, Period, "Quantity and revenue by category over the last N days"),
    _t(sales_by_size_color, Period, "Quantity and revenue by size and by colour over the last N days"),
    _t(payment_mix, Period, "Cash/UPI/card collections net of refunds over the last N days"),
    _t(daily_trend, Period, "Net sales and bills per day over the last N days (max 60)"),
)}

def _replenishment_tools():
    from app.ai import replenishment_tools as R
    inv = {t.name: t for t in (
        _t(R.inventory_position, R.Pick, "Per variant: on hand, confirmed incoming (approved POs), stock position, "
           "projected stock-out date, excess/dead stock (from the replenishment calculation)"),)}
    sales = {t.name: t for t in (
        _t(R.demand_signals, R.Pick, "Per variant: units per day, 28/90-day rates, trend, falling demand, "
           "seasonality status, spike days, support level (from the replenishment calculation)"),)}
    rep = {t.name: t for t in (
        _t(R.replenishment_recommendations, R.PickPriority, "What to order, quantity, priority, order-by date, "
           "supplier, and the figures behind each quantity (optional SKU/product filter or priority)"),
        _t(R.supplier_options, R.Sku, "Supplier price comparison for one SKU (lowest price, lowest feasible, MOQ, "
           "lead time, price source and date)"),
        _t(R.transfer_evaluation, R.TransferCheck, "For one SKU at a receiving store (the selected store or "
           "another store's code): its shortage and which other stores can transfer stock (transferable and "
           "suggested quantity, quantity still to buy, assumed arrival). Recommendation only"),
        _t(R.festival_outlook, R.Horizon, "Festivals/events ahead with their demand factor and its source"),
        _t(R.latest_saved_plan, R.NoArgs, "The latest saved replenishment plan and its recommendation statuses"),
        _t(R.forecast_accuracy, R.NoArgs, "Point-in-time forecast accuracy (MAE, WAPE, bias vs naive baseline)"),
    )}
    return inv, sales, rep


INVENTORY_PLANNING_TOOLS, SALES_PLANNING_TOOLS, REPLENISHMENT_TOOLS = _replenishment_tools()


def agent_tools(agent: str) -> dict[str, Tool]:
    """Each agent's own tools (looked up at call time). Every tool is read-only."""
    return {"inventory": INVENTORY_TOOLS | INVENTORY_PLANNING_TOOLS, "sales": SALES_TOOLS | SALES_PLANNING_TOOLS,
            "replenishment": REPLENISHMENT_TOOLS}.get(agent, {})


AGENT_TOOLS = {a: agent_tools(a) for a in ("inventory", "sales", "replenishment")}  # snapshot for inspection


class ToolDenied(PermissionError):
    pass


def run_tool(db: Session, agent: str, name: str, args: dict) -> dict:
    """Execute a tool if (and only if) it belongs to the agent; arguments are validated."""
    tool = agent_tools(agent).get(name)
    if tool is None:
        raise ToolDenied(f"Tool '{name}' is not available to the {agent} agent")
    try:
        parsed = tool.args.model_validate(args or {})
    except ValidationError as e:
        raise ValueError(f"Invalid arguments for {name}: {e.errors()[0]['msg']}") from None
    return tool.fn(db, parsed)


def describe_tools(agent: str) -> str:
    return "\n".join(f"- {t.name}({', '.join(t.args.model_fields)}): {t.description}"
                     for t in agent_tools(agent).values())
