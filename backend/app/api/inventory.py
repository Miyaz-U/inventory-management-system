from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import joinedload

from app.api.catalog import _variant_load, to_search_out
from app.api.pagination import PageParams, paginate
from app.core.deps import DB, ActiveStore, ManagerUser, StoreScope
from app.models import Product, ProductVariant, StockLocation, StockMovement, User
from app.schemas.catalog import MovementOut, StockAdjust, StockChange, StockOut, VariantSearchOut
from app.schemas.common import Page
from app.services import inventory, stores
from app.services.queries import low_stock_condition, qty_expr, store_locations

router = APIRouter(prefix="/inventory", tags=["inventory"])


def _variant(db, variant_id: int) -> ProductVariant:
    v = db.scalar(select(ProductVariant).options(*_variant_load).where(ProductVariant.id == variant_id))
    if v is None:
        raise HTTPException(404, "Variant not found")
    return v


def _location(db, store, user, location_id: int | None) -> StockLocation | None:
    if location_id is None:
        return None
    loc = db.get(StockLocation, location_id)
    if loc is None or loc.store_id != store.id:
        raise HTTPException(404, "Stock location not found in this store")
    return loc


def _at(db, v: ProductVariant, loc: StockLocation) -> VariantSearchOut:
    """After a manual change, stock_qty is the quantity at the location that changed (the store's only one
    when it has a single location), so other stores' stock is never reported here."""
    return to_search_out(_variant(db, v.id), inventory.location_qty(db, v, loc))


@router.get("", response_model=Page[VariantSearchOut])
def stock_list(user: ManagerUser, store: ActiveStore, db: DB, p: PageParams = Depends(),
               category_id: int | None = None, brand_id: int | None = None, low_only: bool = False,
               location_id: int | None = None):
    """Stock in the active store (stock_qty is the store's stock on hand), or at one of its locations with
    location_id. in_transit is what other stores have dispatched to this store and it has not yet received; it is
    not on hand and not counted for low stock. Low stock compares the store's stock on hand with the reorder level."""
    _location(db, store, user, location_id)
    q = qty_expr(store.id, location_id)
    stmt = (select(ProductVariant, q, qty_expr(store.id, in_transit=True)).join(Product).options(*_variant_load)
            .where(ProductVariant.is_active.is_(True)).order_by(Product.name, ProductVariant.id))
    if p.q:
        like = f"%{p.q}%"
        stmt = stmt.where(or_(ProductVariant.sku.ilike(like), ProductVariant.barcode == p.q,
                              Product.name.ilike(like), Product.style_code.ilike(like)))
    if category_id:
        stmt = stmt.where(Product.category_id == category_id)
    if brand_id:
        stmt = stmt.where(Product.brand_id == brand_id)
    if low_only:
        stmt = stmt.where(low_stock_condition(store.id))
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    rows = db.execute(stmt.offset((p.page - 1) * p.page_size).limit(p.page_size)).unique().all()
    items = []
    for v, qty, transit in rows:
        out = to_search_out(v, qty)
        out.in_transit = transit
        items.append(out)
    return {"items": items, "total": total, "page": p.page, "page_size": p.page_size}


@router.get("/low-stock", response_model=list[VariantSearchOut])
def low_stock(_: ManagerUser, scope: StoreScope, db: DB):
    """Variants whose stock in the active store (or every store combined, for administrators) is below the reorder
    level."""
    q = qty_expr(scope)
    stmt = (select(ProductVariant, q).join(Product).options(*_variant_load)
            .where(ProductVariant.is_active.is_(True), Product.is_active.is_(True),
                   low_stock_condition(scope))
            .order_by(q, Product.name).limit(500))
    return [to_search_out(v, qty) for v, qty in db.execute(stmt).unique()]


@router.get("/movements", response_model=Page[MovementOut])
def movements(user: ManagerUser, store: ActiveStore, db: DB, p: PageParams = Depends(),
              variant_id: int | None = None, type: str | None = None, location_id: int | None = None):
    """Movements at the active store's locations (or one of them); balance_after is that location's balance."""
    _location(db, store, user, location_id)
    stmt = (select(StockMovement)
            .options(joinedload(StockMovement.variant).joinedload(ProductVariant.product),
                     joinedload(StockMovement.location))
            .join(ProductVariant).join(Product)
            .where(StockMovement.location_id == location_id if location_id is not None
                   else StockMovement.location_id.in_(store_locations(store.id)))
            .order_by(StockMovement.id.desc()))
    if variant_id:
        stmt = stmt.where(StockMovement.variant_id == variant_id)
    if type:
        stmt = stmt.where(StockMovement.type == type)
    if p.q:
        like = f"%{p.q}%"
        stmt = stmt.where(or_(ProductVariant.sku.ilike(like), Product.name.ilike(like)))
    page = paginate(db, stmt, p)
    users = {u.id: u.full_name for u in db.scalars(select(User))}
    page["items"] = [MovementOut.model_validate({
        **{c: getattr(m, c) for c in ("id", "created_at", "variant_id", "type", "quantity", "balance_after",
                                     "unit_cost", "reason", "ref_type", "ref_id", "user_id", "location_id")},
        "location_code": m.location.code if m.location else None,
        "sku": m.variant.sku, "product_name": m.variant.product.name, "size": m.variant.size,
        "color": m.variant.color, "user_name": users.get(m.user_id)}) for m in page["items"]]
    return page


@router.post("/stock-in", response_model=VariantSearchOut)
def stock_in(body: StockChange, user: ManagerUser, store: ActiveStore, db: DB):
    v = _variant(db, body.variant_id)
    loc = stores.resolve_location(db, user, store, body.location_id, "manual")
    inventory.stock_in(db, v, body.quantity, user, body.unit_cost, body.reason, location=loc)
    db.commit()
    return _at(db, v, loc)


@router.post("/stock-out", response_model=VariantSearchOut)
def stock_out(body: StockOut, user: ManagerUser, store: ActiveStore, db: DB):
    v = _variant(db, body.variant_id)
    loc = stores.resolve_location(db, user, store, body.location_id, "manual")
    inventory.stock_out(db, v, body.quantity, user, body.reason, body.note, location=loc)
    db.commit()
    return _at(db, v, loc)


@router.post("/adjust", response_model=VariantSearchOut)
def adjust(body: StockAdjust, user: ManagerUser, store: ActiveStore, db: DB, response: Response):
    v = _variant(db, body.variant_id)
    loc = stores.resolve_location(db, user, store, body.location_id, "manual")
    if inventory.adjust_to(db, v, body.counted_qty, user, body.reason, location=loc) is None:
        response.headers["X-No-Change"] = "1"
    db.commit()
    return _at(db, v, loc)
