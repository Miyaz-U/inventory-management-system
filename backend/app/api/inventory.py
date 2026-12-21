from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import or_, select
from sqlalchemy.orm import joinedload

from app.api.catalog import _variant_load, to_search_out
from app.api.pagination import PageParams, paginate
from app.core.deps import DB, ActiveStore, ManagerUser
from app.models import Product, ProductVariant, StockMovement, User
from app.schemas.catalog import MovementOut, StockAdjust, StockChange, StockOut, VariantSearchOut
from app.schemas.common import Page
from app.services import inventory, stores
from app.services.queries import low_stock_condition

router = APIRouter(prefix="/inventory", tags=["inventory"])


def _variant(db, variant_id: int) -> ProductVariant:
    v = db.scalar(select(ProductVariant).options(*_variant_load).where(ProductVariant.id == variant_id))
    if v is None:
        raise HTTPException(404, "Variant not found")
    return v


@router.get("", response_model=Page[VariantSearchOut])
def stock_list(_: ManagerUser, db: DB, p: PageParams = Depends(), category_id: int | None = None,
               brand_id: int | None = None, low_only: bool = False):
    stmt = (select(ProductVariant).join(Product).options(*_variant_load)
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
        stmt = stmt.where(low_stock_condition())
    page = paginate(db, stmt, p)
    page["items"] = [to_search_out(v) for v in page["items"]]
    return page


@router.get("/low-stock", response_model=list[VariantSearchOut])
def low_stock(_: ManagerUser, db: DB):
    stmt = (select(ProductVariant).join(Product).options(*_variant_load)
            .where(ProductVariant.is_active.is_(True), Product.is_active.is_(True),
                   low_stock_condition())
            .order_by(ProductVariant.stock_qty, Product.name).limit(500))
    return [to_search_out(v) for v in db.scalars(stmt).unique()]


@router.get("/movements", response_model=Page[MovementOut])
def movements(_: ManagerUser, db: DB, p: PageParams = Depends(), variant_id: int | None = None,
              type: str | None = None):
    stmt = (select(StockMovement)
            .options(joinedload(StockMovement.variant).joinedload(ProductVariant.product))
            .join(ProductVariant).join(Product)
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
    return to_search_out(_variant(db, v.id))


@router.post("/stock-out", response_model=VariantSearchOut)
def stock_out(body: StockOut, user: ManagerUser, store: ActiveStore, db: DB):
    v = _variant(db, body.variant_id)
    loc = stores.resolve_location(db, user, store, body.location_id, "manual")
    inventory.stock_out(db, v, body.quantity, user, body.reason, body.note, location=loc)
    db.commit()
    return to_search_out(_variant(db, v.id))


@router.post("/adjust", response_model=VariantSearchOut)
def adjust(body: StockAdjust, user: ManagerUser, store: ActiveStore, db: DB, response: Response):
    v = _variant(db, body.variant_id)
    loc = stores.resolve_location(db, user, store, body.location_id, "manual")
    if inventory.adjust_to(db, v, body.counted_qty, user, body.reason, location=loc) is None:
        response.headers["X-No-Change"] = "1"
    db.commit()
    return to_search_out(_variant(db, v.id))
