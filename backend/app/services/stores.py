"""Stores, stock locations and who may use them.

Every stock change names a location (inventory.apply_movement). This module decides which one, never by guessing:
an explicit location must belong to the request's store and be active; otherwise the store's configured sales
location (POS) or receiving location (deliveries) is used; manual stock changes may omit the location only while the
store has exactly one active location. Each store's In-transit location (type "transit", a system location) is never
chosen here: only stock transfers (services/transfers.py) move stock in and out of it.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import DomainError
from app.models import StockLocation, Store, StoreSettings, User, UserStoreAccess

DEFAULT_STORE_CODE = "MAIN"
DEFAULT_LOCATION_CODE = "MAIN-STOCK"
TRANSIT_CODES = ("TRANSIT", "TRANSIT-SYS", "TRANSIT-SYS-2", "TRANSIT-SYS-3")


class StoreAccessDenied(DomainError):
    status_code = 403
    code = "store_forbidden"


class Inactive(DomainError):
    status_code = 409
    code = "inactive"


def ensure_default_store(db: Session) -> Store:
    """The first store and its stock location, created once (from StoreSettings when present). Idempotent: the
    migration does the same for existing databases; this covers clean databases and tests."""
    store = db.scalar(select(Store).order_by(Store.id).limit(1))
    if store is None:
        s = db.get(StoreSettings, 1)
        store = Store(code=DEFAULT_STORE_CODE, name=s.store_name if s else "My Fashion Store",
                      address=s.address if s else "", phone=s.phone if s else "", gstin=s.gstin if s else "",
                      upi_id=(s.upi_id or "") if s else "", state_code=(s.state_code or "") if s else "",
                      invoice_prefix=s.invoice_prefix if s else "INV")
        db.add(store)
        db.flush()
    if not db.scalar(select(StockLocation.id).where(StockLocation.store_id == store.id).limit(1)):
        db.add(StockLocation(store_id=store.id, code=DEFAULT_LOCATION_CODE, name="Main stock", type="retail_floor",
                             is_sales_location=True, is_receiving_location=True))
        db.flush()
    ensure_transit_location(db, store)
    return store


def ensure_transit_location(db: Session, store: Store) -> StockLocation:
    """The store's In-transit location, created once (the migration does the same for existing stores)."""
    loc = db.scalar(select(StockLocation).where(StockLocation.store_id == store.id, StockLocation.type == "transit"))
    if loc is None:
        taken = {c.upper() for c in db.scalars(select(StockLocation.code).where(StockLocation.store_id == store.id))}
        code = next(c for c in TRANSIT_CODES if c not in taken)
        loc = StockLocation(store_id=store.id, code=code, name="In transit", type="transit")
        db.add(loc)
        db.flush()
    return loc


def primary_store(db: Session) -> Store:
    return ensure_default_store(db)


def store_ids_for(db: Session, user: User) -> list[int]:
    """Stores the user may access: every store for administrators, the assigned ones for everyone else."""
    if user.role == "admin":
        return list(db.scalars(select(Store.id).order_by(Store.id)))
    return list(db.scalars(select(UserStoreAccess.store_id).where(UserStoreAccess.user_id == user.id)
                           .order_by(UserStoreAccess.store_id)))


def can_access(db: Session, user: User, store_id: int) -> bool:
    if user.role == "admin":
        return db.get(Store, store_id) is not None
    return db.get(UserStoreAccess, (user.id, store_id)) is not None


def resolve_store(db: Session, user: User, store_id: int | None) -> Store:
    """The store a request acts on. An explicit store must be accessible; without one, a user with exactly one active
    accessible store gets it."""
    if store_id is not None:
        store = db.get(Store, store_id)
        if store is None or not can_access(db, user, store_id):
            raise StoreAccessDenied("You do not have access to this store")
        return store
    ensure_default_store(db)
    ids = store_ids_for(db, user)
    stores = [s for s in (db.get(Store, i) for i in ids) if s.is_active]
    if len(stores) == 1:
        return stores[0]
    if not stores:
        raise StoreAccessDenied("You are not assigned to any active store")
    raise DomainError("Choose a store for this request", "store_required")


def check_location_access(db: Session, user: User, location: StockLocation) -> None:
    if not can_access(db, user, location.store_id):
        raise StoreAccessDenied("You do not have access to this stock location")


def _usable(location: StockLocation) -> StockLocation:
    if location.is_system:
        raise DomainError("The In-transit location only changes through stock transfers", "location_system")
    if not location.is_active:
        raise Inactive(f"Stock location {location.code} is inactive", "location_inactive")
    if not location.store.is_active:
        raise Inactive(f"Store {location.store.code} is inactive", "store_inactive")
    return location


def active_locations(db: Session, store: Store) -> list[StockLocation]:
    """The store's active locations that people use (the In-transit system location is left out)."""
    return list(db.scalars(select(StockLocation).where(StockLocation.store_id == store.id,
                                                       StockLocation.is_active.is_(True),
                                                       StockLocation.type != "transit").order_by(StockLocation.id)))


def resolve_location(db: Session, user: User, store: Store, location_id: int | None, purpose: str) -> StockLocation:
    """The location a stock change uses.

    purpose: "sale" (the store's sales location), "receive" (its receiving location) or "manual" (stock-in, stock-out,
    adjustments: only when the store has exactly one active location). An explicit location_id must belong to the
    store and be active."""
    if location_id is not None:
        loc = db.get(StockLocation, location_id)
        if loc is None or loc.store_id != store.id:
            raise DomainError("This stock location does not belong to the selected store", "location_store_mismatch")
        check_location_access(db, user, loc)
        return _usable(loc)
    check_store_usable(store)
    if purpose in ("sale", "receive"):
        flag = StockLocation.is_sales_location if purpose == "sale" else StockLocation.is_receiving_location
        loc = db.scalar(select(StockLocation).where(StockLocation.store_id == store.id, flag.is_(True)))
        if loc is None:
            what = "sales" if purpose == "sale" else "receiving"
            raise DomainError(f"Store {store.code} has no {what} location configured", f"no_{what}_location")
        return _usable(loc)
    locs = active_locations(db, store)
    if len(locs) == 1:
        return locs[0]
    raise DomainError("Choose the stock location for this change", "location_required")


def check_store_usable(store: Store) -> None:
    if not store.is_active:
        raise Inactive(f"Store {store.code} is inactive", "store_inactive")


def grant_access(db: Session, user: User, store: Store) -> None:
    """Give a user access to a store (idempotent). Administrators need no rows: they may use every store."""
    if user.role != "admin" and db.get(UserStoreAccess, (user.id, store.id)) is None:
        db.add(UserStoreAccess(user_id=user.id, store_id=store.id))
        db.flush()
