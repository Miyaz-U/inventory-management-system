"""Replenishment foundation data (R1): planning settings, festival calendar and supplier price lists.

All writes are audited. Calendar entries and supplier prices are versioned (services/versioning.py) and are
never deleted: deactivation is a new version with is_active = False.
"""

from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import Conflict, DomainError, NotFound
from app.models import Category, FestivalEvent, Product, ProductVariant, StoreSettings, Supplier, SupplierPrice, User
from app.schemas.replenishment import FestivalIn, ReplenishmentConfig, SupplierPriceIn
from app.services import audit
from app.services.versioning import add_first, add_next

# ---------- planning settings ----------


def _settings(db: Session) -> StoreSettings:
    s = db.get(StoreSettings, 1)
    if s is None:
        s = StoreSettings(id=1)
        db.add(s)
        db.flush()
    return s


def get_config(db: Session) -> ReplenishmentConfig:
    stored = _settings(db).replenishment_config or {}
    known = {k: v for k, v in stored.items() if k in ReplenishmentConfig.model_fields}
    return ReplenishmentConfig(**known)


def customised_fields(cfg: ReplenishmentConfig) -> list[str]:
    defaults = ReplenishmentConfig()
    return [k for k in ReplenishmentConfig.model_fields if getattr(cfg, k) != getattr(defaults, k)]


def update_config(db: Session, cfg: ReplenishmentConfig, user: User) -> ReplenishmentConfig:
    before = get_config(db)
    _settings(db).replenishment_config = cfg.model_dump(mode="json")
    changed = {k: {"from": str(getattr(before, k)), "to": str(getattr(cfg, k))}
               for k in ReplenishmentConfig.model_fields if getattr(before, k) != getattr(cfg, k)}
    audit.log(db, user.id, "update", "replenishment_settings", 1, changed=changed)
    return cfg


# ---------- festival calendar ----------


def current_festival(db: Session, version_id: int) -> FestivalEvent:
    f = db.get(FestivalEvent, version_id)
    if f is None:
        raise NotFound("Calendar entry not found")
    if f.superseded_at is not None:
        raise Conflict("This is an older version of the entry. Reload it and try again.", "stale_version")
    return f


def _check_festival(db: Session, body: FestivalIn, lineage_id: int | None) -> None:
    if body.category_ids:
        found = set(db.scalars(select(Category.id).where(Category.id.in_(body.category_ids))))
        missing = sorted(set(body.category_ids) - found)
        if missing:
            raise NotFound(f"Category id(s) not found: {missing}")
    clash = db.scalar(select(FestivalEvent).where(
        FestivalEvent.superseded_at.is_(None), func.lower(FestivalEvent.name) == body.name.lower(),
        FestivalEvent.start_date == body.start_date))
    if clash is not None and clash.lineage_id != lineage_id:
        raise Conflict("An entry with this name and start date already exists")


def create_festival(db: Session, body: FestivalIn, user: User) -> FestivalEvent:
    _check_festival(db, body, None)
    f = FestivalEvent(**body.model_dump(), is_simulated=False, recorded_by=user.id)
    add_first(db, f)
    audit.log(db, user.id, "create", "festival_event", f.id, lineage_id=f.lineage_id, **body.model_dump(mode="json"))
    return f


def update_festival(db: Session, version_id: int, body: FestivalIn, user: User) -> FestivalEvent:
    cur = current_festival(db, version_id)
    if cur.is_simulated:
        raise DomainError("Simulated demo entries cannot be edited", "simulated_entry")
    _check_festival(db, body, cur.lineage_id)
    new = FestivalEvent(**body.model_dump(), is_simulated=False, recorded_by=user.id)
    add_next(db, cur, new)
    action = "deactivate" if cur.is_active and not body.is_active else "update"
    audit.log(db, user.id, action, "festival_event", new.id, lineage_id=new.lineage_id, previous_version=cur.id,
              **body.model_dump(mode="json"))
    return new


# ---------- supplier price lists ----------


def current_price(db: Session, version_id: int) -> SupplierPrice:
    p = db.get(SupplierPrice, version_id)
    if p is None:
        raise NotFound("Supplier price not found")
    if p.superseded_at is not None:
        raise Conflict("This is an older version of the price. Reload it and try again.", "stale_version")
    return p


def _check_price(db: Session, supplier_id: int, body: SupplierPriceIn, lineage_id: int | None) -> None:
    if body.variant_id is not None and db.get(ProductVariant, body.variant_id) is None:
        raise NotFound("Variant not found")
    if body.product_id is not None and db.get(Product, body.product_id) is None:
        raise NotFound("Product not found")
    if not body.is_active:
        return
    # Two live, active prices for the same supplier and target must not overlap in time: selection (R2)
    # must never have to guess which one applies.
    rows = db.scalars(select(SupplierPrice).where(
        SupplierPrice.superseded_at.is_(None), SupplierPrice.is_active.is_(True),
        SupplierPrice.supplier_id == supplier_id,
        SupplierPrice.product_id.is_(None) if body.product_id is None else SupplierPrice.product_id == body.product_id,
        SupplierPrice.variant_id.is_(None) if body.variant_id is None else SupplierPrice.variant_id == body.variant_id))
    far = date.max
    for r in rows:
        if r.lineage_id == lineage_id:
            continue
        if body.valid_from <= (r.valid_until or far) and r.valid_from <= (body.valid_until or far):
            raise Conflict(f"Overlaps an existing price valid from {r.valid_from} "
                           f"to {r.valid_until or 'open-ended'} for the same supplier and item", "price_overlap")


def create_price(db: Session, supplier_id: int, body: SupplierPriceIn, user: User) -> SupplierPrice:
    if db.get(Supplier, supplier_id) is None:
        raise NotFound("Supplier not found")
    _check_price(db, supplier_id, body, None)
    p = SupplierPrice(supplier_id=supplier_id, **body.model_dump(), recorded_by=user.id)
    add_first(db, p)
    audit.log(db, user.id, "create", "supplier_price", p.id, lineage_id=p.lineage_id, supplier_id=supplier_id,
              **body.model_dump(mode="json"))
    return p


def update_price(db: Session, version_id: int, body: SupplierPriceIn, user: User) -> SupplierPrice:
    cur = current_price(db, version_id)
    if (body.product_id, body.variant_id) != (cur.product_id, cur.variant_id):
        raise DomainError("A price cannot move to another item. Add a new price instead.", "target_change")
    _check_price(db, cur.supplier_id, body, cur.lineage_id)
    new = SupplierPrice(supplier_id=cur.supplier_id, **body.model_dump(), recorded_by=user.id)
    add_next(db, cur, new)
    action = "deactivate" if cur.is_active and not body.is_active else "update"
    audit.log(db, user.id, action, "supplier_price", new.id, lineage_id=new.lineage_id, previous_version=cur.id,
              supplier_id=cur.supplier_id, **body.model_dump(mode="json"))
    return new
