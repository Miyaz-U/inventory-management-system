from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import Conflict, DomainError, NotFound
from app.core.money import ZERO, money
from app.models import ProductVariant, Purchase, PurchaseItem, StockLocation, Supplier, User
from app.schemas.catalog import PurchaseIn, SupplierIn
from app.services import audit
from app.services.inventory import apply_movement
from app.services.numbering import next_number


def save_supplier(db: Session, body: SupplierIn, user: User, supplier: Supplier | None = None) -> Supplier:
    clash = db.scalar(select(Supplier).where(Supplier.name.ilike(body.name)))
    if clash and clash is not supplier:
        raise Conflict("A supplier with this name already exists")
    data = body.model_dump()
    if supplier is not None:
        # An update replaces the record, except the replenishment fields added in R1: clients that do not send
        # them (e.g. the existing supplier form) keep the stored values.
        for k in ("lead_time_days", "order_charge"):
            if k not in body.model_fields_set:
                del data[k]
    if supplier is None:
        supplier = Supplier(**data)
        db.add(supplier)
        db.flush()
        audit.log(db, user.id, "create", "supplier", supplier.id, name=supplier.name)
    else:
        for k, v in data.items():
            setattr(supplier, k, v)
        audit.log(db, user.id, "update", "supplier", supplier.id, **data)
    return supplier


def create_purchase(db: Session, body: PurchaseIn, user: User, location: StockLocation,
                    purchase_order_id: int | None = None) -> Purchase:
    """Record goods received and add stock at `location`. purchase_order_id is set only by purchase-order
    receiving."""
    supplier = db.get(Supplier, body.supplier_id)
    if supplier is None:
        raise NotFound("Supplier not found")
    if not supplier.is_active:
        raise DomainError("Supplier is inactive", "inactive_supplier")
    ids = [i.variant_id for i in body.items]
    if len(ids) != len(set(ids)):
        raise DomainError("Each variant may appear only once in a purchase", "duplicate_item")
    variants = {v.id: v for v in db.scalars(select(ProductVariant).where(ProductVariant.id.in_(ids)))}
    missing = set(ids) - variants.keys()
    if missing:
        raise NotFound(f"Variant(s) not found: {sorted(missing)}")

    p = Purchase(number=next_number(db, "PUR", body.purchase_date), supplier_id=supplier.id,
                 supplier_invoice_no=body.supplier_invoice_no, purchase_date=body.purchase_date,
                 notes=body.notes, total=ZERO, user_id=user.id, purchase_order_id=purchase_order_id,
                 location_id=location.id)
    db.add(p)
    db.flush()
    total = ZERO
    for item in body.items:
        v = variants[item.variant_id]
        line = money(item.quantity * item.unit_cost)
        p.items.append(PurchaseItem(variant_id=v.id, quantity=item.quantity, unit_cost=item.unit_cost, line_total=line))
        apply_movement(db, v, item.quantity, "purchase", user, unit_cost=item.unit_cost,
                       reason=f"Purchase {p.number}", ref_type="purchase", ref_id=p.id, location=location)
        total += line
    p.order_charge = money(body.order_charge)
    p.total = money(total + body.order_charge)  # the charge is not part of any item's unit cost
    audit.log(db, user.id, "create", "purchase", p.id, number=p.number, supplier=supplier.name, total=p.total,
              order_charge=p.order_charge, items=len(body.items), purchase_order_id=purchase_order_id,
              location=location.code)
    return p
