"""Stock transfers between stores, and immediate moves between locations of one store (multi-store Phase 2).

Inter-store lifecycle:
    draft -> submitted -> approved | rejected;  approved -> dispatched -> partially_received -> received;
    draft / submitted / approved -> cancelled;  dispatched / partially_received -> closed_short.

Who may act (administrators may always act; a manager only for a store they are assigned to):
    create, edit draft, submit, cancel  -> a manager of the source or the destination store
    approve, reject, dispatch           -> a manager of the source store (self-approval allowed, recorded)
    receive, close short                -> a manager of the destination store

Stock changes only at dispatch, receipt and close short, always through inventory.apply_movement in the caller's
transaction, so no balance can go negative and variant.stock_qty (the business total) never changes in transit:
    dispatch:    source location -q (transfer_out), destination store's In-transit location +q (transfer_in)
    receipt:     In-transit -q (transfer_out), destination location +q (transfer_in)
    close short: In-transit -remainder (transit_loss): the only step that lowers the business total.
Transfers never set a unit cost, so the weighted-average cost is unchanged. Every action is audited. Concurrent changes
are caught by the transfer's version column; a delivery reference can be used once per transfer.
"""

import hashlib
import json
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from app.core.errors import Conflict, DomainError, Forbidden, NotFound
from app.core.money import ZERO
from app.models import (
    ProductVariant,
    StockLocation,
    StockTransfer,
    StockTransferItem,
    StockTransferReceipt,
    User,
    utcnow,
)
from app.schemas.transfers import MoveIn, TransferIn, TransferReceiveIn
from app.services import audit, inventory, stores
from app.services.numbering import next_number
from app.services.queries import today_local

REF = "stock_transfer"
OPEN = ("draft", "submitted", "approved")
IN_TRANSIT = ("dispatched", "partially_received")


def _qty(d: Decimal) -> str:
    return format(Decimal(d).normalize(), "f")


# ---------- permissions ----------


def manages(db: Session, user: User, store_id: int) -> bool:
    return user.role == "admin" or (user.role == "manager" and stores.can_access(db, user, store_id))


def can_view(db: Session, user: User, t: StockTransfer) -> bool:
    return manages(db, user, t.from_location.store_id) or manages(db, user, t.to_location.store_id)


def actions(db: Session, user: User, t: StockTransfer) -> list[str]:
    """What this user may do with the transfer now (the frontend shows only these buttons)."""
    src, dst = manages(db, user, t.from_location.store_id), manages(db, user, t.to_location.store_id)
    out = []
    if t.status == "draft" and (src or dst):
        out += ["edit", "submit"]
    if t.status == "submitted" and src:
        out += ["approve", "reject"]
    if t.status == "approved" and src:
        out.append("dispatch")
    if t.status in OPEN and (src or dst):
        out.append("cancel")
    if t.status in IN_TRANSIT and dst:
        out += ["receive", "close_short"]
    return out


def _need(ok: bool, what: str) -> None:
    if not ok:
        raise Forbidden(f"Only administrators and managers of the {what} store can do this")


def _require(t: StockTransfer, *allowed: str) -> None:
    if t.status not in allowed:
        raise Conflict(f"Not allowed while the transfer is {t.status.replace('_', ' ')}", "invalid_status")


def _touch(t: StockTransfer, status: str | None = None) -> None:
    if status:
        t.status = status
    t.updated_at = utcnow()  # always changes the row, so the version check runs


# ---------- locations and items ----------


def _user_location(db: Session, location_id: int, role: str) -> StockLocation:
    """An active, ordinary location of an active store (any store: the other side may be one the user cannot use)."""
    loc = db.get(StockLocation, location_id)
    if loc is None:
        raise NotFound(f"The {role} location was not found")
    if loc.is_system:
        raise DomainError("The In-transit location cannot be chosen; it only changes through transfers",
                          "location_system")
    if not loc.is_active:
        raise DomainError(f"The {role} location {loc.code} is inactive", "location_inactive")
    if not loc.store.is_active:
        raise DomainError(f"Store {loc.store.code} is inactive", "store_inactive")
    return loc


def _locations(db: Session, user: User, body: TransferIn) -> tuple[StockLocation, StockLocation]:
    src = _user_location(db, body.from_location_id, "source")
    dst = _user_location(db, body.to_location_id, "destination")
    if src.store_id == dst.store_id:
        raise DomainError("Both locations are in the same store: move the stock instead (no approval needed)",
                          "same_store")
    _need(manages(db, user, src.store_id) or manages(db, user, dst.store_id), "source or destination")
    return src, dst


def _set_items(db: Session, t: StockTransfer, body: TransferIn) -> None:
    ids = [i.variant_id for i in body.items]
    if len(ids) != len(set(ids)):
        raise DomainError("Each variant may appear only once in a transfer", "duplicate_item")
    variants = {v.id: v for v in db.scalars(select(ProductVariant).where(ProductVariant.id.in_(ids)))}
    missing = sorted(set(ids) - set(variants))
    if missing:
        raise NotFound(f"Variant(s) not found: {missing}")
    for i in body.items:
        inventory.check_quantity(variants[i.variant_id], i.quantity)
    if t.items:
        t.items.clear()
        db.flush()  # delete old lines before re-adding the same variants (unique per transfer)
    for i in body.items:
        t.items.append(StockTransferItem(variant_id=i.variant_id, quantity=i.quantity))


def _lines(t: StockTransfer) -> list[dict]:
    return [{"variant_id": i.variant_id, "quantity": _qty(i.quantity)} for i in t.items]


# ---------- lifecycle ----------


def create(db: Session, body: TransferIn, user: User) -> StockTransfer:
    src, dst = _locations(db, user, body)
    transit = stores.ensure_transit_location(db, dst.store)
    t = StockTransfer(number=next_number(db, "TRF", today_local()), from_location_id=src.id, to_location_id=dst.id,
                      transit_location_id=transit.id, status="draft", notes=body.notes, created_by=user.id)
    db.add(t)
    _set_items(db, t, body)
    db.flush()
    audit.log(db, user.id, "create", REF, t.id, number=t.number, source=f"{src.store.code}/{src.code}",
              destination=f"{dst.store.code}/{dst.code}", lines=_lines(t))
    return t


def update_draft(db: Session, t: StockTransfer, body: TransferIn, user: User) -> StockTransfer:
    _require(t, "draft")
    _need("edit" in actions(db, user, t), "source or destination")
    src, dst = _locations(db, user, body)
    t.from_location_id, t.to_location_id = src.id, dst.id
    t.transit_location_id = stores.ensure_transit_location(db, dst.store).id
    t.notes = body.notes
    _set_items(db, t, body)
    _touch(t)
    db.flush()
    db.refresh(t)
    audit.log(db, user.id, "update", REF, t.id, number=t.number, source=f"{src.store.code}/{src.code}",
              destination=f"{dst.store.code}/{dst.code}", lines=_lines(t))
    return t


def submit(db: Session, t: StockTransfer, user: User) -> StockTransfer:
    _require(t, "draft")
    _need("submit" in actions(db, user, t), "source or destination")
    t.submitted_at, t.submitted_by = utcnow(), user.id
    _touch(t, "submitted")
    audit.log(db, user.id, "submit", REF, t.id, number=t.number)
    return t


def approve(db: Session, t: StockTransfer, user: User) -> StockTransfer:
    """Self-approval is allowed (as for purchase orders); creator and approver are both recorded."""
    _require(t, "submitted")
    _need(manages(db, user, t.from_location.store_id), "source")
    t.approved_at, t.approved_by = utcnow(), user.id
    _touch(t, "approved")
    audit.log(db, user.id, "approve", REF, t.id, number=t.number, created_by=t.created_by, approved_by=user.id,
              self_approved=t.created_by == user.id)
    return t


def reject(db: Session, t: StockTransfer, reason: str, user: User) -> StockTransfer:
    _require(t, "submitted")
    _need(manages(db, user, t.from_location.store_id), "source")
    t.rejected_at, t.rejected_by, t.status_reason = utcnow(), user.id, reason
    _touch(t, "rejected")
    audit.log(db, user.id, "reject", REF, t.id, number=t.number, reason=reason)
    return t


def cancel(db: Session, t: StockTransfer, reason: str, user: User) -> StockTransfer:
    """Before dispatch only: no stock has moved, so none moves now."""
    _require(t, *OPEN)
    _need("cancel" in actions(db, user, t), "source or destination")
    t.cancelled_at, t.cancelled_by, t.status_reason = utcnow(), user.id, reason
    _touch(t, "cancelled")
    audit.log(db, user.id, "cancel", REF, t.id, number=t.number, reason=reason)
    return t


def dispatch(db: Session, t: StockTransfer, user: User) -> StockTransfer:
    """Send every requested quantity: from the source location into the destination store's In-transit location.
    All or nothing: if any line lacks stock at the source location, nothing moves (409 insufficient_stock)."""
    _require(t, "approved")
    _need(manages(db, user, t.from_location.store_id), "source")
    src, dst, transit = t.from_location, t.to_location, t.transit_location
    for loc, role in ((src, "source"), (dst, "destination")):
        if not loc.is_active or not loc.store.is_active:
            raise DomainError(f"The {role} location {loc.store.code}/{loc.code} or its store is inactive",
                              "location_inactive")
    _touch(t, "dispatched")
    db.flush()  # version check first: a concurrent dispatch fails here, before any stock moves
    for i in t.items:
        q = Decimal(i.quantity)
        inventory.apply_movement(db, i.variant, -q, "transfer_out", user, location=src, ref_type=REF, ref_id=t.id,
                                 reason=f"Transfer {t.number} to {dst.store.code}/{dst.code}")
        inventory.apply_movement(db, i.variant, q, "transfer_in", user, location=transit, ref_type=REF, ref_id=t.id,
                                 reason=f"Transfer {t.number} in transit from {src.store.code}/{src.code}")
        i.dispatched_qty = q
    t.dispatched_at, t.dispatched_by = utcnow(), user.id
    db.flush()
    audit.log(db, user.id, "dispatch", REF, t.id, number=t.number, source=f"{src.store.code}/{src.code}",
              destination=f"{dst.store.code}/{dst.code}", lines=_lines(t))
    return t


def close_short(db: Session, t: StockTransfer, reason: str, user: User) -> StockTransfer:
    """Write off what is still in transit (lost or damaged on the way). Received quantities and their movements stay;
    the remainder leaves the In-transit location as transit_loss. Final: nothing more can be received."""
    _require(t, *IN_TRANSIT)
    _need(manages(db, user, t.to_location.store_id), "destination")
    _touch(t, "closed_short")
    db.flush()
    lost = []
    for i in t.items:
        rem = i.in_transit_qty
        if rem > 0:
            inventory.apply_movement(db, i.variant, -rem, "transit_loss", user, location=t.transit_location,
                                     ref_type=REF, ref_id=t.id,
                                     reason=f"Transfer {t.number} closed short: {reason}")
            lost.append({"variant_id": i.variant_id, "dispatched": _qty(i.dispatched_qty),
                         "received": _qty(i.received_qty), "lost": _qty(rem)})
            i.lost_qty = rem
    t.closed_at, t.closed_by, t.status_reason = utcnow(), user.id, reason
    db.flush()
    audit.log(db, user.id, "close_short", REF, t.id, number=t.number, reason=reason, lines=lost)
    return t


# ---------- receiving ----------


def _receive_location(db: Session, t: StockTransfer, location_id: int | None) -> StockLocation:
    loc = t.to_location if location_id is None else db.get(StockLocation, location_id)
    if loc is None or loc.store_id != t.to_location.store_id:
        raise DomainError("The receiving location must belong to the destination store", "location_store_mismatch")
    if loc.is_system:
        raise DomainError("The In-transit location cannot be chosen; it only changes through transfers",
                          "location_system")
    if not loc.is_active or not loc.store.is_active:
        raise DomainError(f"The receiving location {loc.code} or its store is inactive", "location_inactive")
    return loc


def canonical_request(t: StockTransfer, body: TransferReceiveIn, location_id: int) -> tuple[str, dict]:
    """Fingerprint of everything that defines a delivery (not the user, so a colleague's retry is the same request)."""
    canon = {
        "transfer_id": t.id,
        "delivery_reference": body.delivery_reference,
        "received_date": body.received_date.isoformat(),
        "location_id": location_id,
        "notes": body.notes.strip(),
        "lines": sorted(({"variant_id": ln.variant_id, "quantity": _qty(ln.quantity)} for ln in body.lines),
                        key=lambda x: x["variant_id"]),
    }
    raw = json.dumps(canon, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest(), canon


def find_receipt(db: Session, transfer_id: int, reference: str) -> StockTransferReceipt | None:
    return db.scalar(select(StockTransferReceipt).where(StockTransferReceipt.transfer_id == transfer_id,
                                                        StockTransferReceipt.delivery_reference == reference))


def replay_or_conflict(existing: StockTransferReceipt, fingerprint: str, canon: dict) -> StockTransferReceipt:
    if existing.request_fingerprint == fingerprint:
        return existing
    differs = sorted(k for k in canon if canon[k] != (existing.request or {}).get(k))
    raise Conflict(f"Delivery reference {existing.delivery_reference} was already used for this transfer with "
                   f"different details ({', '.join(differs) or 'request'}). Use a new reference for a new delivery.",
                   "delivery_reference_conflict")


def receive(db: Session, t: StockTransfer, body: TransferReceiveIn, user: User
            ) -> tuple[StockTransferReceipt, bool]:
    """Returns (receipt, replayed). A replay changes nothing; a conflicting reuse of the reference raises 409."""
    _need(manages(db, user, t.to_location.store_id), "destination")
    explicit = body.location_id
    loc_id = explicit if explicit is not None else t.to_location_id
    fingerprint, canon = canonical_request(t, body, loc_id)
    existing = find_receipt(db, t.id, body.delivery_reference)
    if existing is not None:
        return replay_or_conflict(existing, fingerprint, canon), True
    _require(t, *IN_TRANSIT)
    loc = _receive_location(db, t, explicit)
    if body.received_date > today_local():
        raise DomainError("Received date cannot be in the future", "future_date")
    ids = [ln.variant_id for ln in body.lines]
    if len(ids) != len(set(ids)):
        raise DomainError("Each variant may appear only once in a delivery", "duplicate_item")
    items = {i.variant_id: i for i in t.items}
    for ln in body.lines:
        item = items.get(ln.variant_id)
        if item is None:
            raise DomainError(f"Variant {ln.variant_id} is not on this transfer", "not_on_transfer")
        inventory.check_quantity(item.variant, ln.quantity)
        if ln.quantity > item.in_transit_qty:
            raise DomainError(f"Receiving {_qty(ln.quantity)} of {item.variant.sku} exceeds the "
                              f"{_qty(item.in_transit_qty)} still in transit", "over_receipt")

    # Claim the delivery reference first: the unique constraint stops a concurrent duplicate before any stock moves.
    receipt = StockTransferReceipt(transfer_id=t.id, delivery_reference=body.delivery_reference,
                                   request_fingerprint=fingerprint, request=canon, received_date=body.received_date,
                                   user_id=user.id)
    db.add(receipt)
    db.flush()
    src = t.from_location
    for ln in body.lines:
        item = items[ln.variant_id]
        inventory.apply_movement(db, item.variant, -ln.quantity, "transfer_out", user, location=t.transit_location,
                                 ref_type=REF, ref_id=t.id,
                                 reason=f"Transfer {t.number} delivery {body.delivery_reference} received")
        inventory.apply_movement(db, item.variant, ln.quantity, "transfer_in", user, location=loc, ref_type=REF,
                                 ref_id=t.id, reason=f"Transfer {t.number} from {src.store.code}/{src.code}")
        item.received_qty = Decimal(item.received_qty) + ln.quantity
    done = all(i.in_transit_qty == ZERO for i in t.items)
    _touch(t, "received" if done else "partially_received")
    if done:
        t.closed_at, t.closed_by = utcnow(), user.id
    db.flush()
    audit.log(db, user.id, "receive", REF, t.id, number=t.number, delivery_reference=body.delivery_reference,
              location=loc.code, status=t.status, lines=canon["lines"])
    return receipt, False


def receive_and_commit(db: Session, t: StockTransfer, body: TransferReceiveIn, user: User) -> tuple[int, bool]:
    """Receive in its own transaction and commit. Returns (receipt id, replayed). A simultaneous identical request
    fails on the delivery-reference constraint and is answered as a replay (409 if its details differ); a
    simultaneous different delivery fails the version check. At most one set of movements per reference."""
    tid = t.id
    try:
        receipt, replayed = receive(db, t, body, user)
        rid = receipt.id
        db.commit()
        return rid, replayed
    except IntegrityError:
        db.rollback()
        existing = find_receipt(db, tid, body.delivery_reference)
        if existing is None:
            raise Conflict("The transfer changed while receiving. Reload it and try again.") from None
        t = db.get(StockTransfer, tid)
        loc_id = body.location_id if body.location_id is not None else t.to_location_id
        return replay_or_conflict(existing, *canonical_request(t, body, loc_id)).id, True
    except StaleDataError:
        db.rollback()
        raise Conflict("The transfer changed while receiving. Reload it and try again.") from None


# ---------- moves inside one store ----------


def move(db: Session, body: MoveIn, user: User, store) -> tuple[ProductVariant, StockLocation, StockLocation]:
    """Move stock between two locations of the active store at once: transfer_out then transfer_in, one transaction.
    The store's total, average cost and every other location are unchanged."""
    if body.from_location_id == body.to_location_id:
        raise DomainError("Choose two different locations", "same_location")
    src = stores.resolve_location(db, user, store, body.from_location_id, "manual")
    dst = stores.resolve_location(db, user, store, body.to_location_id, "manual")
    v = db.get(ProductVariant, body.variant_id)
    if v is None:
        raise NotFound("Variant not found")
    note = f": {body.reason.strip()}" if body.reason.strip() else ""
    out = inventory.apply_movement(db, v, -body.quantity, "transfer_out", user, location=src,
                                   reason=f"Moved to {dst.code}{note}", ref_type="move")
    inn = inventory.apply_movement(db, v, body.quantity, "transfer_in", user, location=dst,
                                   reason=f"Moved from {src.code}{note}", ref_type="move", ref_id=out.id)
    out.ref_id = inn.id  # the two halves point at each other
    db.flush()
    audit.log(db, user.id, "move", "variant", v.id, quantity=body.quantity, source=src.code, destination=dst.code,
              store=store.code, reason=body.reason)
    return v, src, dst
