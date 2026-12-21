"""POS, sales, returns/exchanges and customers. Totals are always recomputed server-side."""

from datetime import date, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, Response
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError

from app.api.admin import get_store_settings
from app.api.pagination import PageParams, paginate
from app.core.deps import DB, ActiveStore, CurrentUser, ManagerUser
from app.core.errors import Conflict, NotFound
from app.core.money import ZERO, money
from app.models import Customer, Sale, StockLocation
from app.schemas.common import ORM, Page
from app.schemas.pos import (
    CheckoutIn,
    CustomerIn,
    CustomerListOut,
    CustomerOut,
    ExchangeIn,
    ExchangeOut,
    QuoteIn,
    QuoteOut,
    ReturnIn,
    ReturnOut,
    SaleDetail,
    SaleSummary,
)
from app.services import audit, pos, stores
from app.services.queries import day_start_utc

router = APIRouter(tags=["pos"])


class StoreInfo(ORM):
    store_id: int
    store_code: str
    store_name: str
    address: str
    phone: str
    gstin: str
    upi_id: str
    cashier_max_discount_pct: Decimal
    return_window_days: int
    sales_location_id: int | None = None
    sales_location_name: str | None = None


def sale_summary(s: Sale) -> dict:
    return {
        "id": s.id, "invoice_no": s.invoice_no, "created_at": s.created_at, "customer_id": s.customer_id,
        "customer_name": s.customer.name if s.customer else None,
        "customer_phone": s.customer.phone if s.customer else None,
        "cashier_name": s.cashier.full_name, "total": s.total, "status": s.status,
        "item_count": sum((Decimal(i.quantity) for i in s.items), ZERO),
        "payment_methods": sorted({p.method for p in s.payments}),
    }


def sale_detail(s: Sale, change: Decimal = ZERO) -> dict:
    return {**sale_summary(s), "subtotal": s.subtotal, "discount_total": s.discount_total,
            "taxable_total": s.taxable_total, "cgst": s.cgst, "sgst": s.sgst, "round_off": s.round_off,
            "items": s.items, "payments": s.payments, "returns": s.returns, "change_due": change}


@router.get("/pos/store", response_model=StoreInfo)
def store_info(user: CurrentUser, store: ActiveStore, db: DB):
    """The active store's bill header and the business-wide POS rules; the sales location stock is sold from."""
    s = get_store_settings(db)
    try:
        loc = stores.resolve_location(db, user, store, None, "sale")
    except Exception:  # shown as missing; checkout itself refuses with the reason
        loc = None
    return {"store_id": store.id, "store_code": store.code, "store_name": store.name, "address": store.address,
            "phone": store.phone, "gstin": store.gstin, "upi_id": store.upi_id,
            "cashier_max_discount_pct": s.cashier_max_discount_pct, "return_window_days": s.return_window_days,
            "sales_location_id": loc.id if loc else None, "sales_location_name": loc.name if loc else None}


@router.post("/pos/quote", response_model=QuoteOut)
def quote(body: QuoteIn, user: CurrentUser, store: ActiveStore, db: DB):
    loc = stores.resolve_location(db, user, store, None, "sale")
    return pos.quote(db, body.lines, body.bill_discount, get_store_settings(db), user, loc)


@router.post("/pos/checkout", response_model=SaleDetail, status_code=201)
def checkout(body: CheckoutIn, user: CurrentUser, store: ActiveStore, db: DB, response: Response):
    existing = pos.find_by_key(db, body.idempotency_key)
    loc = existing.location if existing else stores.resolve_location(db, user, store, None, "sale")
    sale, change = pos.checkout(db, body, user, get_store_settings(db), store, loc)
    if getattr(sale, "replayed", False):
        response.status_code = 200
        response.headers["X-Idempotent-Replay"] = "true"
    return sale_detail(pos.get_sale(db, sale.id), change)


@router.get("/sales", response_model=Page[SaleSummary])
def list_sales(_: CurrentUser, store: ActiveStore, db: DB, p: PageParams = Depends(), start: date | None = None,
               end: date | None = None, customer_id: int | None = None, status: str | None = None):
    stmt = (select(Sale).options(*pos.sale_load).outerjoin(Customer).join(StockLocation, Sale.location_id ==
            StockLocation.id).where(StockLocation.store_id == store.id).order_by(Sale.id.desc()))
    if p.q:
        like = f"%{p.q}%"
        stmt = stmt.where(or_(Sale.invoice_no.ilike(like), Customer.phone.ilike(like), Customer.name.ilike(like)))
    if start:
        stmt = stmt.where(Sale.created_at >= day_start_utc(start))
    if end:
        stmt = stmt.where(Sale.created_at < day_start_utc(end + timedelta(days=1)))
    if customer_id:
        stmt = stmt.where(Sale.customer_id == customer_id)
    if status:
        stmt = stmt.where(Sale.status == status)
    page = paginate(db, stmt, p)
    page["items"] = [sale_summary(s) for s in page["items"]]
    return page


@router.get("/sales/{sale_id}", response_model=SaleDetail)
def get_sale(sale_id: int, _: CurrentUser, store: ActiveStore, db: DB):
    return sale_detail(pos.get_sale(db, sale_id, store))


@router.post("/sales/{sale_id}/returns", response_model=ReturnOut, status_code=201)
def create_return(sale_id: int, body: ReturnIn, user: ManagerUser, store: ActiveStore, db: DB):
    return pos.create_return(db, sale_id, body, user, get_store_settings(db), store)


@router.post("/sales/{sale_id}/exchange", response_model=ExchangeOut, status_code=201)
def create_exchange(sale_id: int, body: ExchangeIn, user: ManagerUser, store: ActiveStore, db: DB):
    existing = pos.find_by_key(db, body.idempotency_key)
    loc = existing.location if existing else stores.resolve_location(db, user, store, None, "sale")
    out = pos.create_exchange(db, sale_id, body, user, get_store_settings(db), store, loc)
    out["sale"] = sale_detail(out["sale"])
    return out


# ---------------------------------------------------------------- customers


@router.get("/customers", response_model=Page[CustomerListOut])
def list_customers(_: CurrentUser, db: DB, p: PageParams = Depends()):
    stats = (select(Sale.customer_id, func.count(Sale.id).label("visits"),
                    func.coalesce(func.sum(Sale.total), 0).label("spent"), func.max(Sale.created_at).label("last"))
             .group_by(Sale.customer_id).subquery())
    stmt = (select(Customer, stats.c.visits, stats.c.spent, stats.c.last)
            .outerjoin(stats, stats.c.customer_id == Customer.id).order_by(Customer.name))
    if p.q:
        like = f"%{p.q}%"
        stmt = stmt.where(or_(Customer.name.ilike(like), Customer.phone.ilike(like), Customer.email.ilike(like)))
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    rows = db.execute(stmt.offset((p.page - 1) * p.page_size).limit(p.page_size)).all()
    items = [{**CustomerOut.model_validate(c).model_dump(), "visits": v or 0, "total_spent": money(s or 0),
              "last_visit": last} for c, v, s, last in rows]
    return {"items": items, "total": total, "page": p.page, "page_size": p.page_size}


@router.get("/customers/lookup", response_model=CustomerOut)
def lookup_customer(phone: str, _: CurrentUser, db: DB):
    c = db.scalar(select(Customer).where(Customer.phone == phone.strip()))
    if c is None:
        raise NotFound("No customer with this phone number")
    return c


def _save_customer(db, c: Customer, body: CustomerIn, user, action: str) -> Customer:
    c.phone, c.name, c.email = body.phone, body.name.strip(), body.email.strip().lower()
    try:
        db.flush()
        audit.log(db, user.id, action, "customer", c.id, phone=c.phone)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise Conflict("A customer with this phone number already exists", "duplicate_phone") from None
    db.refresh(c)
    return c


@router.post("/customers", response_model=CustomerOut, status_code=201)
def create_customer(body: CustomerIn, user: CurrentUser, db: DB):
    c = Customer()
    db.add(c)
    return _save_customer(db, c, body, user, "customer.create")


@router.get("/customers/{customer_id}", response_model=CustomerListOut)
def get_customer(customer_id: int, _: CurrentUser, db: DB):
    c = db.get(Customer, customer_id)
    if c is None:
        raise NotFound("Customer not found")
    visits, spent, last = db.execute(
        select(func.count(Sale.id), func.coalesce(func.sum(Sale.total), 0), func.max(Sale.created_at))
        .where(Sale.customer_id == c.id)).one()
    return {**CustomerOut.model_validate(c).model_dump(), "visits": visits, "total_spent": money(spent),
            "last_visit": last}


@router.put("/customers/{customer_id}", response_model=CustomerOut)
def update_customer(customer_id: int, body: CustomerIn, user: CurrentUser, db: DB):
    c = db.get(Customer, customer_id)
    if c is None:
        raise NotFound("Customer not found")
    return _save_customer(db, c, body, user, "customer.update")


@router.get("/customers/{customer_id}/sales", response_model=list[SaleSummary])
def customer_sales(customer_id: int, _: CurrentUser, db: DB):
    if db.get(Customer, customer_id) is None:
        raise NotFound("Customer not found")
    rows = db.scalars(select(Sale).options(*pos.sale_load).where(Sale.customer_id == customer_id)
                      .order_by(Sale.id.desc()).limit(100)).unique()
    return [sale_summary(s) for s in rows]

