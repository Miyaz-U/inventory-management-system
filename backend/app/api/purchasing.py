from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import joinedload, selectinload

from app.api.pagination import PageParams, paginate
from app.core.deps import DB, ActiveStore, ManagerUser
from app.models import ProductVariant, Purchase, PurchaseItem, StockLocation, Supplier
from app.schemas.catalog import PurchaseDetail, PurchaseIn, PurchaseOut, SupplierIn, SupplierOut
from app.schemas.common import Page
from app.services import purchasing, stores

router = APIRouter(tags=["purchasing"])


@router.get("/suppliers", response_model=Page[SupplierOut])
def list_suppliers(_: ManagerUser, db: DB, p: PageParams = Depends(), active: bool | None = None):
    stmt = select(Supplier).order_by(Supplier.name)
    if p.q:
        like = f"%{p.q}%"
        stmt = stmt.where(or_(Supplier.name.ilike(like), Supplier.phone.ilike(like), Supplier.gstin.ilike(like)))
    if active is not None:
        stmt = stmt.where(Supplier.is_active.is_(active))
    return paginate(db, stmt, p)


@router.post("/suppliers", response_model=SupplierOut, status_code=201)
def create_supplier(body: SupplierIn, user: ManagerUser, db: DB):
    s = purchasing.save_supplier(db, body, user)
    db.commit()
    db.refresh(s)
    return s


@router.patch("/suppliers/{supplier_id}", response_model=SupplierOut)
def update_supplier(supplier_id: int, body: SupplierIn, user: ManagerUser, db: DB):
    s = db.get(Supplier, supplier_id)
    if s is None:
        raise HTTPException(404, "Supplier not found")
    purchasing.save_supplier(db, body, user, s)
    db.commit()
    db.refresh(s)
    return s


def _out(p: Purchase, detail: bool = False):
    data = {c: getattr(p, c) for c in ("id", "number", "supplier_id", "supplier_invoice_no", "purchase_date", "total",
                                       "order_charge", "notes", "created_at")}
    data |= {"supplier_name": p.supplier.name, "item_count": len(p.items), "location_id": p.location_id,
             "location_code": p.location.code}
    if not detail:
        return PurchaseOut.model_validate(data)
    items = [{"id": i.id, "variant_id": i.variant_id, "quantity": i.quantity, "unit_cost": i.unit_cost,
              "line_total": i.line_total, "sku": i.variant.sku, "product_name": i.variant.product.name,
              "size": i.variant.size, "color": i.variant.color} for i in p.items]
    return PurchaseDetail.model_validate(data | {"items": items})


@router.get("/purchases", response_model=Page[PurchaseOut])
def list_purchases(_: ManagerUser, store: ActiveStore, db: DB, p: PageParams = Depends(),
                   supplier_id: int | None = None):
    stmt = (select(Purchase).options(joinedload(Purchase.supplier), joinedload(Purchase.location),
                                     selectinload(Purchase.items))
            .join(StockLocation, Purchase.location_id == StockLocation.id).where(StockLocation.store_id == store.id)
            .order_by(Purchase.purchase_date.desc(), Purchase.id.desc()))
    if supplier_id:
        stmt = stmt.where(Purchase.supplier_id == supplier_id)
    if p.q:
        like = f"%{p.q}%"
        stmt = stmt.join(Supplier).where(or_(Purchase.number.ilike(like), Purchase.supplier_invoice_no.ilike(like),
                                             Supplier.name.ilike(like)))
    page = paginate(db, stmt, p)
    page["items"] = [_out(x) for x in page["items"]]
    return page


def _load(db, purchase_id: int, store=None) -> Purchase:
    p = db.scalar(select(Purchase).options(
        joinedload(Purchase.location),
        joinedload(Purchase.supplier),
        selectinload(Purchase.items).joinedload(PurchaseItem.variant).joinedload(ProductVariant.product))
        .where(Purchase.id == purchase_id))
    if p is None or (store is not None and p.location.store_id != store.id):
        raise HTTPException(404, "Purchase not found")
    return p


@router.get("/purchases/{purchase_id}", response_model=PurchaseDetail)
def get_purchase(purchase_id: int, _: ManagerUser, store: ActiveStore, db: DB):
    return _out(_load(db, purchase_id, store), detail=True)


@router.post("/purchases", response_model=PurchaseDetail, status_code=201)
def create_purchase(body: PurchaseIn, user: ManagerUser, store: ActiveStore, db: DB):
    loc = stores.resolve_location(db, user, store, body.location_id, "receive")
    p = purchasing.create_purchase(db, body, user, loc)
    db.commit()
    return _out(_load(db, p.id), detail=True)



