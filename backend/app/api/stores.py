"""Stores and their stock locations (multi-store Phase 1), and per-location inventory balances.

Administrators create and edit stores. Administrators and the managers of a store manage its stock locations. Every
signed-in user can list the stores they may use. Stock is never moved here: a store or location holding stock cannot
be deactivated (stock transfers move it; see api/transfers.py). Each store's In-transit location is a system location:
it is listed, but cannot be edited.
"""

from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload

from app.api.pagination import PageParams
from app.core.deps import DB, ActiveStore, AdminUser, CurrentUser, ManagerUser
from app.core.errors import Conflict, DomainError, Forbidden, NotFound
from app.models import InventoryBalance, Product, ProductVariant, StockLocation, Store
from app.schemas.stores import (
    BalanceOut,
    ConsolidatedOut,
    LocationCreate,
    LocationOut,
    LocationUpdate,
    StoreCreate,
    StoreOut,
    StoreUpdate,
)
from app.services import audit, stores

router = APIRouter(tags=["stores"])


def _stock_at(db, *location_ids: int) -> Decimal:
    if not location_ids:
        return Decimal(0)
    return Decimal(db.scalar(select(func.coalesce(func.sum(InventoryBalance.quantity), 0))
                             .where(InventoryBalance.location_id.in_(location_ids))) or 0)


def _store(db, store_id: int, user) -> Store:
    store = db.get(Store, store_id)
    if store is None or not stores.can_access(db, user, store_id):
        raise NotFound("Store not found")
    return store


def _can_manage_locations(db, user, store: Store) -> None:
    if user.role == "admin" or (user.role == "manager" and stores.can_access(db, user, store.id)):
        return
    raise Forbidden("Only administrators and this store's managers can manage its stock locations")


# ---------------------------------------------------------------- stores


@router.get("/stores", response_model=list[StoreOut])
def list_stores(user: CurrentUser, db: DB):
    """The stores this user may use (administrators: all), each with its locations."""
    stores.ensure_default_store(db)
    ids = stores.store_ids_for(db, user)
    out = list(db.scalars(select(Store).options(joinedload(Store.locations)).where(Store.id.in_(ids))
                          .order_by(Store.id)).unique())
    db.commit()
    return out


@router.post("/stores", response_model=StoreOut, status_code=201)
def create_store(body: StoreCreate, admin: AdminUser, db: DB):
    """A new store with one stock location that is both its sales and its receiving location."""
    if db.scalar(select(Store.id).where(func.upper(Store.code) == body.code.upper())):
        raise Conflict("A store with this code already exists", "duplicate_code")
    data = body.model_dump(exclude={"location_name", "location_type"})
    store = Store(**data)
    db.add(store)
    db.flush()
    db.add(StockLocation(store_id=store.id, code=f"{store.code}-STOCK"[:20], name=body.location_name,
                         type=body.location_type, is_sales_location=True, is_receiving_location=True))
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise Conflict("A store with this code already exists", "duplicate_code") from None
    stores.ensure_transit_location(db, store)
    audit.log(db, admin.id, "create", "store", store.id, **body.model_dump(mode="json"))
    db.commit()
    db.refresh(store)
    return store


@router.patch("/stores/{store_id}", response_model=StoreOut)
def update_store(store_id: int, body: StoreUpdate, admin: AdminUser, db: DB):
    store = _store(db, store_id, admin)
    changes = body.model_dump(exclude_unset=True)
    if changes.get("is_active") is False and store.is_active:
        locs = [loc.id for loc in store.locations]
        if _stock_at(db, *locs) > 0:
            raise DomainError("This store still holds stock (or stock in transit to it); transfer it to another "
                              "store first", "store_has_stock")
        if db.scalar(select(func.count()).select_from(Store).where(Store.is_active.is_(True))) <= 1:
            raise DomainError("At least one store must stay active", "last_active_store")
    for k, v in changes.items():
        setattr(store, k, v)
    audit.log(db, admin.id, "update", "store", store.id, **body.model_dump(mode="json", exclude_unset=True))
    db.commit()
    db.refresh(store)
    return store


# ---------------------------------------------------------------- stock locations


@router.get("/stores/{store_id}/locations", response_model=list[LocationOut])
def list_locations(store_id: int, user: CurrentUser, db: DB):
    return _store(db, store_id, user).locations


def _assign_roles(db, loc: StockLocation, sales: bool | None, receiving: bool | None) -> None:
    """Make this the store's sales and/or receiving location, taking the role from the previous one. A role can only
    be moved, never removed, so every store keeps one sales and one receiving location."""
    if sales is False and loc.is_sales_location or receiving is False and loc.is_receiving_location:
        raise DomainError("Give the sales or receiving role to another location instead of removing it",
                          "location_role_required")
    for flag, wanted in (("is_sales_location", sales), ("is_receiving_location", receiving)):
        if wanted and not getattr(loc, flag):
            if not loc.is_active:
                raise DomainError("An inactive location cannot be the sales or receiving location",
                                  "location_inactive")
            db.execute(update(StockLocation).where(StockLocation.store_id == loc.store_id,
                                                   getattr(StockLocation, flag).is_(True)).values({flag: False}))
            db.flush()
            setattr(loc, flag, True)
    db.flush()


@router.post("/stores/{store_id}/locations", response_model=LocationOut, status_code=201)
def create_location(store_id: int, body: LocationCreate, user: ManagerUser, db: DB):
    store = _store(db, store_id, user)
    _can_manage_locations(db, user, store)
    if db.scalar(select(StockLocation.id).where(StockLocation.store_id == store.id,
                                                func.upper(StockLocation.code) == body.code.upper())):
        raise Conflict("This store already has a location with this code", "duplicate_code")
    loc = StockLocation(store_id=store.id, code=body.code, name=body.name, type=body.type)
    db.add(loc)
    db.flush()
    _assign_roles(db, loc, body.is_sales_location or None, body.is_receiving_location or None)
    audit.log(db, user.id, "create", "stock_location", loc.id, store=store.code, **body.model_dump(mode="json"))
    db.commit()
    db.refresh(loc)
    return loc


@router.patch("/locations/{location_id}", response_model=LocationOut)
def update_location(location_id: int, body: LocationUpdate, user: ManagerUser, db: DB):
    loc = db.get(StockLocation, location_id)
    if loc is None or not stores.can_access(db, user, loc.store_id):
        raise NotFound("Stock location not found")
    _can_manage_locations(db, user, loc.store)
    if loc.is_system:
        raise DomainError("The In-transit location is managed by the system and cannot be edited", "location_system")
    changes = body.model_dump(exclude_unset=True)
    if changes.get("is_active") is False and loc.is_active:
        if loc.is_sales_location or loc.is_receiving_location:
            raise DomainError("Give the sales and receiving roles to another location before deactivating this one",
                              "location_role_required")
        if _stock_at(db, loc.id) > 0:
            raise DomainError("This location still holds stock; it cannot be deactivated", "location_has_stock")
    for k in ("name", "type", "is_active"):
        if k in changes:
            setattr(loc, k, changes[k])
    _assign_roles(db, loc, changes.get("is_sales_location"), changes.get("is_receiving_location"))
    audit.log(db, user.id, "update", "stock_location", loc.id, **body.model_dump(mode="json", exclude_unset=True))
    db.commit()
    db.refresh(loc)
    return loc


# ---------------------------------------------------------------- balances


@router.get("/inventory/balances", response_model=dict)
def balances(user: ManagerUser, store: ActiveStore, db: DB, p: PageParams = Depends(),
             location_id: int | None = None, include_zero: bool = False):
    """Per-location balances in the active store (or one of its locations)."""
    if location_id is not None:
        loc = db.get(StockLocation, location_id)
        if loc is None or loc.store_id != store.id:
            raise HTTPException(404, "Stock location not found in this store")
    stmt = (select(InventoryBalance).join(StockLocation).join(ProductVariant).join(Product)
            .options(joinedload(InventoryBalance.variant).joinedload(ProductVariant.product),
                     joinedload(InventoryBalance.location))
            .where(StockLocation.store_id == store.id).order_by(Product.name, ProductVariant.sku, StockLocation.id))
    if location_id is not None:
        stmt = stmt.where(InventoryBalance.location_id == location_id)
    if not include_zero:
        stmt = stmt.where(InventoryBalance.quantity != 0)
    if p.q:
        like = f"%{p.q}%"
        stmt = stmt.where(or_(ProductVariant.sku.ilike(like), Product.name.ilike(like)))
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    rows = db.scalars(stmt.offset((p.page - 1) * p.page_size).limit(p.page_size)).unique().all()
    items = [BalanceOut(variant_id=b.variant_id, sku=b.variant.sku, product_name=b.variant.product.name,
                        size=b.variant.size, color=b.variant.color, location_id=b.location_id,
                        location_code=b.location.code, location_name=b.location.name, quantity=b.quantity)
             for b in rows]
    return {"items": items, "total": total, "page": p.page, "page_size": p.page_size}


@router.get("/inventory/balances/consolidated", response_model=dict)
def consolidated(user: ManagerUser, db: DB, p: PageParams = Depends()):
    """Each variant's stock on hand per store over the stores this user may use, what is in transit between them
    (dispatched, not yet received) and the total of both."""
    ids = stores.store_ids_for(db, user)
    store_rows = db.execute(select(Store.id, Store.code).where(Store.id.in_(ids)).order_by(Store.id)).all()
    stmt = (select(ProductVariant).join(Product).options(joinedload(ProductVariant.product))
            .where(ProductVariant.is_active.is_(True)).order_by(Product.name, ProductVariant.sku))
    if p.q:
        like = f"%{p.q}%"
        stmt = stmt.where(or_(ProductVariant.sku.ilike(like), Product.name.ilike(like)))
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    variants = db.scalars(stmt.offset((p.page - 1) * p.page_size).limit(p.page_size)).unique().all()
    per = {(v, s): Decimal(q) for v, s, q in db.execute(
        select(InventoryBalance.variant_id, StockLocation.store_id, func.sum(InventoryBalance.quantity))
        .join(StockLocation).where(InventoryBalance.variant_id.in_([v.id for v in variants]),
                                   StockLocation.store_id.in_(ids), StockLocation.type != "transit")
        .group_by(InventoryBalance.variant_id, StockLocation.store_id))}
    transit = {v: Decimal(q) for v, q in db.execute(
        select(InventoryBalance.variant_id, func.sum(InventoryBalance.quantity))
        .join(StockLocation).where(InventoryBalance.variant_id.in_([v.id for v in variants]),
                                   StockLocation.store_id.in_(ids), StockLocation.type == "transit")
        .group_by(InventoryBalance.variant_id))}
    items = []
    for v in variants:
        by_store = {code: per.get((v.id, sid), Decimal(0)) for sid, code in store_rows}
        moving = transit.get(v.id, Decimal(0))
        items.append(ConsolidatedOut(variant_id=v.id, sku=v.sku, product_name=v.product.name, size=v.size,
                                     color=v.color, by_store=by_store, in_transit=moving,
                                     total=sum(by_store.values(), Decimal(0)) + moving))
    return {"stores": [{"id": sid, "code": code} for sid, code in store_rows], "items": items, "total": total,
            "page": p.page, "page_size": p.page_size}
