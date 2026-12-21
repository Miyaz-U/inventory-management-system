"""Stock transfers between stores and immediate moves inside one store (multi-store Phase 2).

Managers and administrators only. A transfer is visible to the managers of either store (administrators: all); what
each user may do next is returned in `actions` and enforced again by the service.
"""

from collections.abc import Callable
from decimal import Decimal

from fastapi import APIRouter, Depends, Response
from sqlalchemy import or_, select
from sqlalchemy.orm import aliased, joinedload, selectinload
from sqlalchemy.orm.exc import StaleDataError

from app.api.pagination import PageParams, paginate
from app.core.deps import DB, ActiveStore, ManagerUser
from app.core.errors import Conflict, NotFound
from app.models import ProductVariant, StockLocation, StockTransfer, StockTransferItem, StockTransferReceipt, Store
from app.schemas.common import Page
from app.schemas.transfers import (
    DirectoryStore,
    MoveIn,
    MoveOut,
    TransferDetail,
    TransferIn,
    TransferOut,
    TransferReason,
    TransferReasonRequired,
    TransferReceiveIn,
    TransferStatus,
)
from app.services import inventory, stores
from app.services import transfers as svc

router = APIRouter(tags=["stock transfers"])

_FIELDS = ("id", "number", "status", "from_location_id", "to_location_id", "notes", "created_by", "created_at",
           "submitted_at", "approved_at", "approved_by", "rejected_at", "cancelled_at", "dispatched_at",
           "dispatched_by", "closed_at", "closed_by", "status_reason", "version")


def _side(prefix: str, loc: StockLocation) -> dict:
    return {f"{prefix}_store_id": loc.store_id, f"{prefix}_store_code": loc.store.code,
            f"{prefix}_store_name": loc.store.name, f"{prefix}_location_code": loc.code,
            f"{prefix}_location_name": loc.name}


def _receipt(r: StockTransferReceipt, codes: dict[int, str]) -> dict:
    req = r.request or {}
    return {"id": r.id, "delivery_reference": r.delivery_reference, "received_date": r.received_date,
            "location_code": codes.get(req.get("location_id")), "user_id": r.user_id, "created_at": r.created_at,
            "lines": req.get("lines", [])}


def _out(db, user, store, t: StockTransfer, detail: bool = False):
    direction = ("outgoing" if t.from_location.store_id == store.id else
                 "incoming" if t.to_location.store_id == store.id else "other")
    data = ({f: getattr(t, f) for f in _FIELDS} | _side("from", t.from_location) | _side("to", t.to_location)
            | {"direction": direction, "item_count": len(t.items),
               "total_qty": sum((Decimal(i.quantity) for i in t.items), Decimal(0)),
               "in_transit_qty": sum((i.in_transit_qty for i in t.items), Decimal(0)),
               "actions": svc.actions(db, user, t)})
    if not detail:
        return TransferOut.model_validate(data)
    items = [{"id": i.id, "variant_id": i.variant_id, "sku": i.variant.sku, "product_name": i.variant.product.name,
              "size": i.variant.size, "color": i.variant.color, "unit": i.variant.product.unit, "quantity": i.quantity,
              "dispatched_qty": i.dispatched_qty, "received_qty": i.received_qty, "lost_qty": i.lost_qty,
              "in_transit_qty": i.in_transit_qty} for i in t.items]
    codes = dict(db.execute(select(StockLocation.id, StockLocation.code)
                            .where(StockLocation.store_id == t.to_location.store_id)).all())
    return TransferDetail.model_validate(data | {"items": items, "receipts": [_receipt(r, codes) for r in t.receipts]})


_LOAD = (joinedload(StockTransfer.from_location).joinedload(StockLocation.store),
         joinedload(StockTransfer.to_location).joinedload(StockLocation.store),
         joinedload(StockTransfer.transit_location),
         selectinload(StockTransfer.items).joinedload(StockTransferItem.variant).joinedload(ProductVariant.product),
         selectinload(StockTransfer.receipts))


def _load(db, transfer_id: int, user) -> StockTransfer:
    """A transfer of a store this user manages (either side); any other reads as not found."""
    t = db.scalar(select(StockTransfer).options(*_LOAD).where(StockTransfer.id == transfer_id))
    if t is None or not svc.can_view(db, user, t):
        raise NotFound("Stock transfer not found")
    return t


def _act(db, transfer_id: int, user, store, fn: Callable) -> TransferDetail:
    """Run one lifecycle step in its own transaction; a concurrent change of the same transfer is a 409."""
    try:
        fn(_load(db, transfer_id, user))
        db.commit()
    except StaleDataError:
        db.rollback()
        raise Conflict("The transfer changed in the meantime. Reload it and try again.", "stale") from None
    db.expire_all()
    return _out(db, user, store, _load(db, transfer_id, user), detail=True)


@router.get("/transfers", response_model=Page[TransferOut])
def list_transfers(user: ManagerUser, store: ActiveStore, db: DB, p: PageParams = Depends(),
                   direction: str | None = None, status: TransferStatus | None = None):
    """Transfers to or from the active store (direction: outgoing, incoming or both)."""
    src, dst = aliased(StockLocation), aliased(StockLocation)
    stmt = (select(StockTransfer).options(*_LOAD).join(src, StockTransfer.from_location_id == src.id)
            .join(dst, StockTransfer.to_location_id == dst.id).order_by(StockTransfer.id.desc()))
    if direction == "outgoing":
        stmt = stmt.where(src.store_id == store.id)
    elif direction == "incoming":
        stmt = stmt.where(dst.store_id == store.id)
    else:
        stmt = stmt.where(or_(src.store_id == store.id, dst.store_id == store.id))
    if status:
        stmt = stmt.where(StockTransfer.status == status)
    if p.q:
        stmt = stmt.where(StockTransfer.number.ilike(f"%{p.q}%"))
    page = paginate(db, stmt, p)
    page["items"] = [_out(db, user, store, t) for t in page["items"]]
    return page


@router.get("/transfers/directory", response_model=list[DirectoryStore])
def directory(_: ManagerUser, db: DB):
    """Active stores and their active stock locations (names only, no stock), so a transfer can name the other side
    even when the user does not work in that store. The In-transit locations are left out."""
    stores.ensure_default_store(db)
    out = []
    for s in db.scalars(select(Store).options(joinedload(Store.locations)).where(Store.is_active.is_(True))
                        .order_by(Store.id)).unique():
        locs = [loc for loc in s.locations if loc.is_active and not loc.is_system]
        out.append({"id": s.id, "code": s.code, "name": s.name, "locations": locs})
    return out


@router.get("/transfers/{transfer_id}", response_model=TransferDetail)
def get_transfer(transfer_id: int, user: ManagerUser, store: ActiveStore, db: DB):
    return _out(db, user, store, _load(db, transfer_id, user), detail=True)


@router.post("/transfers", response_model=TransferDetail, status_code=201)
def create_transfer(body: TransferIn, user: ManagerUser, store: ActiveStore, db: DB):
    t = svc.create(db, body, user)
    db.commit()
    return _out(db, user, store, _load(db, t.id, user), detail=True)


@router.put("/transfers/{transfer_id}", response_model=TransferDetail)
def update_transfer(transfer_id: int, body: TransferIn, user: ManagerUser, store: ActiveStore, db: DB):
    return _act(db, transfer_id, user, store, lambda t: svc.update_draft(db, t, body, user))


@router.post("/transfers/{transfer_id}/submit", response_model=TransferDetail)
def submit_transfer(transfer_id: int, user: ManagerUser, store: ActiveStore, db: DB):
    return _act(db, transfer_id, user, store, lambda t: svc.submit(db, t, user))


@router.post("/transfers/{transfer_id}/approve", response_model=TransferDetail)
def approve_transfer(transfer_id: int, user: ManagerUser, store: ActiveStore, db: DB):
    return _act(db, transfer_id, user, store, lambda t: svc.approve(db, t, user))


@router.post("/transfers/{transfer_id}/reject", response_model=TransferDetail)
def reject_transfer(transfer_id: int, body: TransferReasonRequired, user: ManagerUser, store: ActiveStore, db: DB):
    return _act(db, transfer_id, user, store, lambda t: svc.reject(db, t, body.reason, user))


@router.post("/transfers/{transfer_id}/cancel", response_model=TransferDetail)
def cancel_transfer(transfer_id: int, user: ManagerUser, store: ActiveStore, db: DB,
                    body: TransferReason | None = None):
    return _act(db, transfer_id, user, store, lambda t: svc.cancel(db, t, (body or TransferReason()).reason, user))


@router.post("/transfers/{transfer_id}/dispatch", response_model=TransferDetail)
def dispatch_transfer(transfer_id: int, user: ManagerUser, store: ActiveStore, db: DB):
    """Send the stock: it leaves the source location and is held in the destination store's In-transit location."""
    return _act(db, transfer_id, user, store, lambda t: svc.dispatch(db, t, user))


@router.post("/transfers/{transfer_id}/close-short", response_model=TransferDetail)
def close_short_transfer(transfer_id: int, body: TransferReasonRequired, user: ManagerUser, store: ActiveStore,
                         db: DB):
    """Write off what is still in transit (reason required). Received stock is untouched."""
    return _act(db, transfer_id, user, store, lambda t: svc.close_short(db, t, body.reason, user))


@router.post("/transfers/{transfer_id}/receive", status_code=201)
def receive_transfer(transfer_id: int, body: TransferReceiveIn, user: ManagerUser, store: ActiveStore, db: DB,
                     response: Response):
    """Receive goods (fully or partly). Repeating an identical request returns the existing receipt (200, replayed)
    without moving stock; reusing the reference with different details is rejected (409)."""
    receipt_id, replayed = svc.receive_and_commit(db, _load(db, transfer_id, user), body, user)
    if replayed:
        response.status_code = 200
    db.expire_all()
    t = _load(db, transfer_id, user)
    detail = _out(db, user, store, t, detail=True)
    receipt = next(r for r in detail.receipts if r.id == receipt_id)
    return {"replayed": replayed, "receipt": receipt, "transfer": detail}


@router.post("/inventory/move", response_model=MoveOut)
def move_stock(body: MoveIn, user: ManagerUser, store: ActiveStore, db: DB):
    """Move stock between two locations of the active store, at once and without approval."""
    v, src, dst = svc.move(db, body, user, store)
    db.commit()
    return {"variant_id": v.id, "sku": v.sku, "quantity": body.quantity, "from_location_id": src.id,
            "from_location_code": src.code, "from_qty": inventory.location_qty(db, v, src), "to_location_id": dst.id,
            "to_location_code": dst.code, "to_qty": inventory.location_qty(db, v, dst),
            "store_total": sum((inventory.location_qty(db, v, loc) for loc in stores.active_locations(db, store)),
                               Decimal(0))}
