from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import Conflict, DomainError, NotFound
from app.models import Brand, Category, Counter, Product, ProductVariant, StoreSettings, User
from app.schemas.catalog import ProductCreate, ProductUpdate, VariantGenerate, VariantUpdate
from app.services import audit
from app.services.codes import is_valid_ean13, make_ean13, make_sku


def get_or_404(db: Session, model, obj_id: int, label: str):
    obj = db.get(model, obj_id)
    if obj is None:
        raise NotFound(f"{label} not found")
    return obj


def _check_refs(db: Session, body: ProductCreate | ProductUpdate) -> None:
    for model, fid, label in ((Brand, body.brand_id, "Brand"), (Category, body.category_id, "Category")):
        if fid is not None:
            get_or_404(db, model, fid, label)


def create_product(db: Session, body: ProductCreate, user: User) -> Product:
    if db.scalar(select(Product).where(Product.style_code == body.style_code)):
        raise Conflict(f"Style code {body.style_code} already exists")
    _check_refs(db, body)
    p = Product(**body.model_dump())
    db.add(p)
    db.flush()
    audit.log(db, user.id, "create", "product", p.id, style_code=p.style_code, name=p.name)
    return p


def update_product(db: Session, p: Product, body: ProductUpdate, user: User) -> Product:
    _check_refs(db, body)
    changes = {k: v for k, v in body.model_dump().items() if getattr(p, k) != v}
    for v in p.variants:
        if v.price_override is not None and v.price_override > body.mrp:
            raise DomainError(f"Variant {v.sku} price {v.price_override} is above the new MRP", "price_above_mrp")
    for k, v in changes.items():
        setattr(p, k, v)
    audit.log(db, user.id, "update", "product", p.id, **{k: str(v) for k, v in changes.items()})
    return p


def next_barcode(db: Session) -> str:
    counter = db.get(Counter, "barcode", with_for_update=True)
    if counter is None:
        counter = Counter(name="barcode", value=0)
        db.add(counter)
    while True:
        counter.value += 1
        code = make_ean13(counter.value)
        if not db.scalar(select(ProductVariant.id).where(ProductVariant.barcode == code)):
            db.flush()
            return code


def _unique_sku(db: Session, base: str) -> str:
    sku, n = base, 1
    while db.scalar(select(ProductVariant.id).where(ProductVariant.sku == sku)):
        n += 1
        sku = f"{base}-{n}"
    return sku


def generate_variants(db: Session, p: Product, body: VariantGenerate, user: User) -> list[ProductVariant]:
    existing = {(v.size.lower(), v.color.lower()) for v in p.variants}
    reorder = body.reorder_level
    if reorder is None:
        s = db.get(StoreSettings, 1)
        reorder = Decimal(s.default_reorder_level if s else 5)
    created = []
    for color in body.colors:
        for size in body.sizes:
            if (size.lower(), color.lower()) in existing:
                continue
            sku = _unique_sku(db, make_sku(p.style_code, color, size))
            v = ProductVariant(product=p, size=size, color=color, sku=sku, barcode=next_barcode(db),
                               avg_cost=p.cost_price, reorder_level=reorder)
            db.add(v)
            db.flush()
            created.append(v)
    if created:
        audit.log(db, user.id, "generate_variants", "product", p.id, skus=[v.sku for v in created])
    return created


def update_variant(db: Session, v: ProductVariant, body: VariantUpdate, user: User) -> ProductVariant:
    changes = body.model_dump(exclude_unset=True)
    if "barcode" in changes:
        code = changes["barcode"]
        if code is None:
            raise DomainError("Barcode cannot be empty", "invalid_barcode")
        if len(code) == 13 and not is_valid_ean13(code):
            raise DomainError("Invalid EAN-13 check digit", "invalid_barcode")
        if db.scalar(select(ProductVariant.id).where(ProductVariant.barcode == code, ProductVariant.id != v.id)):
            raise Conflict("Barcode already used by another variant")
    if changes.get("price_override") is not None and changes["price_override"] > v.product.mrp:
        raise DomainError("Variant price cannot be more than MRP", "price_above_mrp")
    if "reorder_level" in changes and changes["reorder_level"] is None:
        changes.pop("reorder_level")
    for k, val in changes.items():
        setattr(v, k, val)
    audit.log(db, user.id, "update", "variant", v.id, **{k: str(val) for k, val in changes.items()})
    return v


def product_stock_totals(db: Session, product_ids: list[int], store_id: int | None = None
                         ) -> dict[int, tuple[int, Decimal]]:
    """(variant count, stock) per product; stock of one store, or of every store when store_id is None."""
    from app.services.queries import qty_expr
    rows = db.execute(
        select(ProductVariant.product_id, func.count(), func.coalesce(func.sum(qty_expr(store_id)), 0))
        .where(ProductVariant.product_id.in_(product_ids))
        .group_by(ProductVariant.product_id)
    )
    return {pid: (n, Decimal(total)) for pid, n, total in rows}
