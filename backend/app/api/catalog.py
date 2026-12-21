import re
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.api.pagination import PageParams, paginate
from app.core.deps import DB, CurrentUser, ManagerUser, StoreScope
from app.models import Brand, Category, Product, ProductVariant
from app.schemas.catalog import (
    NamedIn,
    NamedOut,
    ProductCreate,
    ProductDetail,
    ProductListOut,
    ProductUpdate,
    VariantGenerate,
    VariantOut,
    VariantSearchOut,
    VariantUpdate,
)
from app.schemas.common import Page
from app.services import audit, catalog
from app.services.queries import store_quantities

router = APIRouter(tags=["catalog"])


def _named_routes(prefix: str, model, label: str):
    @router.get(f"/{prefix}", response_model=list[NamedOut], name=f"list_{prefix}")
    def list_items(_: CurrentUser, db: DB, active_only: bool = False):
        stmt = select(model).order_by(model.name)
        if active_only:
            stmt = stmt.where(model.is_active.is_(True))
        return db.scalars(stmt).all()

    def _unique(db: Session, name: str, current_id: int | None = None):
        clash = db.scalar(select(model).where(func.lower(model.name) == name.lower()))
        if clash and clash.id != current_id:
            raise HTTPException(409, f"{label} '{name}' already exists")

    @router.post(f"/{prefix}", response_model=NamedOut, status_code=201, name=f"create_{prefix}")
    def create(body: NamedIn, user: ManagerUser, db: DB):
        _unique(db, body.name)
        obj = model(**body.model_dump())
        db.add(obj)
        db.flush()
        audit.log(db, user.id, "create", label.lower(), obj.id, name=obj.name)
        db.commit()
        return obj

    @router.patch(f"/{prefix}/{{obj_id}}", response_model=NamedOut, name=f"update_{prefix}")
    def update(obj_id: int, body: NamedIn, user: ManagerUser, db: DB):
        obj = catalog.get_or_404(db, model, obj_id, label)
        _unique(db, body.name, obj.id)
        obj.name, obj.is_active = body.name, body.is_active
        audit.log(db, user.id, "update", label.lower(), obj.id, **body.model_dump())
        db.commit()
        return obj


_named_routes("brands", Brand, "Brand")
_named_routes("categories", Category, "Category")


def _load_product(db: Session, product_id: int) -> Product:
    p = db.scalar(select(Product).options(selectinload(Product.variants), joinedload(Product.brand),
                                          joinedload(Product.category)).where(Product.id == product_id))
    if p is None:
        raise HTTPException(404, "Product not found")
    return p


@router.get("/products", response_model=Page[ProductListOut])
def list_products(
    _: CurrentUser, scope: StoreScope, db: DB, p: PageParams = Depends(),
    brand_id: int | None = None, category_id: int | None = None, active: bool | None = None,
):
    stmt = select(Product).options(joinedload(Product.brand), joinedload(Product.category)).order_by(Product.name)
    if p.q:
        like = f"%{p.q}%"
        stmt = stmt.where(or_(Product.name.ilike(like), Product.style_code.ilike(like),
                              Product.variants.any(or_(ProductVariant.sku.ilike(like), ProductVariant.barcode == p.q))))
    if brand_id:
        stmt = stmt.where(Product.brand_id == brand_id)
    if category_id:
        stmt = stmt.where(Product.category_id == category_id)
    if active is not None:
        stmt = stmt.where(Product.is_active.is_(active))
    page = paginate(db, stmt, p)
    totals = catalog.product_stock_totals(db, [x.id for x in page["items"]], scope)
    page["items"] = [ProductListOut.model_validate(x).model_copy(
        update={"variant_count": totals.get(x.id, (0, 0))[0], "total_stock": totals.get(x.id, (0, 0))[1]})
        for x in page["items"]]
    return page


@router.post("/products", response_model=ProductDetail, status_code=201)
def create_product(body: ProductCreate, user: ManagerUser, db: DB):
    p = catalog.create_product(db, body, user)
    db.commit()
    return _load_product(db, p.id)


@router.get("/products/{product_id}", response_model=ProductDetail)
def get_product(product_id: int, _: CurrentUser, scope: StoreScope, db: DB):
    """Variant stock is the active store's (every store combined for administrators with ?all_stores=true)."""
    p = _load_product(db, product_id)
    if scope is None:
        return p
    q = store_quantities(db, [v.id for v in p.variants], scope)
    out = ProductDetail.model_validate(p)
    for v in out.variants:
        v.stock_qty = q.get(v.id, Decimal(0))
    return out


@router.patch("/products/{product_id}", response_model=ProductDetail)
def update_product(product_id: int, body: ProductUpdate, user: ManagerUser, db: DB):
    catalog.update_product(db, _load_product(db, product_id), body, user)
    db.commit()
    return _load_product(db, product_id)


@router.post("/products/{product_id}/variants", response_model=list[VariantOut], status_code=201)
def generate_variants(product_id: int, body: VariantGenerate, user: ManagerUser, db: DB):
    created = catalog.generate_variants(db, _load_product(db, product_id), body, user)
    db.commit()
    for v in created:
        db.refresh(v)
    return created


@router.patch("/variants/{variant_id}", response_model=VariantOut)
def update_variant(variant_id: int, body: VariantUpdate, user: ManagerUser, db: DB):
    v = catalog.get_or_404(db, ProductVariant, variant_id, "Variant")
    catalog.update_variant(db, v, body, user)
    db.commit()
    db.refresh(v)
    return v


def to_search_out(v: ProductVariant, stock_qty=None) -> VariantSearchOut:
    """stock_qty: the quantity to show (a store's or a location's); default the total over all locations."""
    p = v.product
    base = VariantOut.model_validate(v).model_dump()
    if stock_qty is not None:
        base["stock_qty"] = stock_qty
    return VariantSearchOut(**base, product_name=p.name, style_code=p.style_code,
                            brand=p.brand.name if p.brand else None, category=p.category.name if p.category else None,
                            unit=p.unit, mrp=p.mrp, gst_rate=p.gst_rate)


_variant_load = (joinedload(ProductVariant.product).joinedload(Product.brand),
                 joinedload(ProductVariant.product).joinedload(Product.category))


def search_terms(q: str) -> list[str]:
    """Words of a search: "Cotton Kurti XL/Maroon" -> ["Cotton", "Kurti", "XL", "Maroon"]."""
    return [t for t in re.split(r"[\s/,·]+", q.strip()) if t] or [q.strip()]


def _term(t: str, attributes: set[str]):
    """One word matches the product name or style code (partly), and either the size or colour exactly when the
    word is a size or colour in use (so "L" does not match every SKU containing an L), or else the SKU (partly)."""
    like = f"%{t}%"
    if t.lower() in attributes:
        exact = or_(func.lower(ProductVariant.size) == t.lower(), func.lower(ProductVariant.color) == t.lower())
    else:
        exact = ProductVariant.sku.ilike(like)
    return or_(Product.name.ilike(like), Product.style_code.ilike(like), exact)


@router.get("/variants/search", response_model=list[VariantSearchOut])
def search_variants(_: CurrentUser, scope: StoreScope, db: DB, q: Annotated[str, Query(min_length=1, max_length=100)],
                    limit: Annotated[int, Query(ge=1, le=50)] = 20, include_inactive: bool = False):
    """stock_qty is the active store's stock."""
    terms = search_terms(q)
    attributes = {a.lower() for col in (ProductVariant.size, ProductVariant.color)
                  for a in db.scalars(select(col).distinct().where(func.lower(col).in_([t.lower() for t in terms])))}
    stmt = (select(ProductVariant).join(Product).options(*_variant_load)
            .where(or_(ProductVariant.barcode == q.strip(), and_(*(_term(t, attributes) for t in terms))))
            .order_by(Product.name, ProductVariant.id).limit(limit))
    if not include_inactive:
        stmt = stmt.where(ProductVariant.is_active.is_(True), Product.is_active.is_(True))
    rows = db.scalars(stmt).unique().all()
    qs = store_quantities(db, [v.id for v in rows], scope)
    return [to_search_out(v, qs.get(v.id, Decimal(0)) if scope is not None else None) for v in rows]


@router.get("/variants/barcode/{code}", response_model=VariantSearchOut)
def lookup_barcode(code: str, _: CurrentUser, scope: StoreScope, db: DB):
    v = db.scalar(select(ProductVariant).options(*_variant_load)
                  .where(or_(ProductVariant.barcode == code, ProductVariant.sku == code.upper())))
    if v is None:
        raise HTTPException(404, "No product with this barcode")
    return to_search_out(v, store_quantities(db, [v.id], scope).get(v.id, Decimal(0)) if scope is not None else None)
