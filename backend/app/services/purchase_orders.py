"""Purchase-order lifecycle (R1).

draft -> pending -> approved | rejected;  approved -> partially_received -> received;
draft / pending / approved-with-nothing-received -> cancelled.

Stock changes only when goods are received, through the existing create_purchase -> apply_movement path, in the
caller's transaction. Only the unreceived quantity of approved / partially received orders is confirmed incoming
stock (used from R2). Every action is audited. Concurrent changes are caught by the order's version column.
"""

import hashlib
import json
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from app.core.errors import Conflict, DomainError, NotFound
from app.core.money import ZERO, money
from app.models import (
    ProductVariant,
    PurchaseOrder,
    PurchaseOrderItem,
    PurchaseOrderReceipt,
    StockLocation,
    Supplier,
    User,
    utcnow,
)
from app.schemas.catalog import PurchaseIn, PurchaseItemIn
from app.schemas.replenishment import POApproveIn, POIn, ReceiveIn
from app.services import audit
from app.services.numbering import next_number
from app.services.planning_data import get_config
from app.services.purchasing import create_purchase
from app.services.queries import today_local

RECEIVABLE = ("approved", "partially_received")


def _supplier(db: Session, supplier_id: int, *, active: bool = True) -> Supplier:
    s = db.get(Supplier, supplier_id)
    if s is None:
        raise NotFound("Supplier not found")
    if active and not s.is_active:
        raise DomainError("Supplier is inactive", "inactive_supplier")
    return s


def _set_items(db: Session, po: PurchaseOrder, body: POIn) -> None:
    ids = [i.variant_id for i in body.items]
    if len(ids) != len(set(ids)):
        raise DomainError("Each variant may appear only once in a purchase order", "duplicate_item")
    found = set(db.scalars(select(ProductVariant.id).where(ProductVariant.id.in_(ids))))
    missing = sorted(set(ids) - found)
    if missing:
        raise NotFound(f"Variant(s) not found: {missing}")
    if po.items:
        po.items.clear()
        db.flush()  # delete old lines before re-adding the same variants (unique per order)
    total = ZERO
    for i in body.items:
        po.items.append(PurchaseOrderItem(variant_id=i.variant_id, quantity=i.quantity, unit_cost=i.unit_cost))
        total += i.quantity * i.unit_cost
    po.order_charge = money(body.order_charge)
    po.total = money(total) + po.order_charge


def _touch(po: PurchaseOrder, status: str | None = None) -> None:
    if status:
        po.status = status
    po.updated_at = utcnow()  # always changes the row, so the version check runs


def _require(po: PurchaseOrder, *allowed: str) -> None:
    if po.status not in allowed:
        raise Conflict(f"Not allowed while the order is {po.status.replace('_', ' ')}", "invalid_status")


def create(db: Session, body: POIn, user: User, location: StockLocation) -> PurchaseOrder:
    """A draft order; its goods will be received into `location` (by default the store's receiving location)."""
    _supplier(db, body.supplier_id)
    po = PurchaseOrder(number=next_number(db, "PO", today_local()), supplier_id=body.supplier_id,
                       expected_date=body.expected_date, expected_date_source="manual" if body.expected_date else None,
                       notes=body.notes, created_by=user.id, status="draft", location_id=location.id)
    db.add(po)
    _set_items(db, po, body)
    db.flush()
    audit.log(db, user.id, "create", "purchase_order", po.id, number=po.number, supplier_id=po.supplier_id,
              total=po.total, order_charge=po.order_charge, items=len(body.items), created_by=user.id,
              location=location.code)
    return po


def update_draft(db: Session, po: PurchaseOrder, body: POIn, user: User,
                 location: StockLocation | None = None) -> PurchaseOrder:
    _require(po, "draft")
    _supplier(db, body.supplier_id)
    if location is not None:
        po.location_id = location.id
    po.supplier_id = body.supplier_id
    po.expected_date = body.expected_date
    po.expected_date_source = "manual" if body.expected_date else None
    po.notes = body.notes
    _set_items(db, po, body)
    _touch(po)
    audit.log(db, user.id, "update", "purchase_order", po.id, number=po.number, total=po.total,
              order_charge=po.order_charge, items=len(body.items))
    return po


def submit(db: Session, po: PurchaseOrder, user: User) -> PurchaseOrder:
    _require(po, "draft")
    _supplier(db, po.supplier_id)
    po.submitted_at, po.submitted_by = utcnow(), user.id
    _touch(po, "pending")
    audit.log(db, user.id, "submit", "purchase_order", po.id, number=po.number)
    return po


def approve(db: Session, po: PurchaseOrder, body: POApproveIn, user: User) -> PurchaseOrder:
    """Self-approval is allowed (approved decision); creator and approver are both recorded."""
    _require(po, "pending")
    supplier = _supplier(db, po.supplier_id)
    if body.expected_date is not None:
        po.expected_date, po.expected_date_source = body.expected_date, "manual"
    elif po.expected_date is None:
        if supplier.lead_time_days is not None:
            days, source = supplier.lead_time_days, "supplier"
        else:
            days, source = get_config(db).default_lead_time_days, "default"  # labelled assumption
        po.expected_date, po.expected_date_source = today_local() + timedelta(days=days), source
    po.approved_at, po.approved_by = utcnow(), user.id
    _touch(po, "approved")
    audit.log(db, user.id, "approve", "purchase_order", po.id, number=po.number, created_by=po.created_by,
              approved_by=user.id, self_approved=po.created_by == user.id, expected_date=po.expected_date,
              expected_date_source=po.expected_date_source)
    return po


def reject(db: Session, po: PurchaseOrder, reason: str, user: User) -> PurchaseOrder:
    _require(po, "pending")
    po.rejected_at, po.rejected_by, po.status_reason = utcnow(), user.id, reason
    _touch(po, "rejected")
    audit.log(db, user.id, "reject", "purchase_order", po.id, number=po.number, reason=reason)
    return po


def cancel(db: Session, po: PurchaseOrder, reason: str, user: User) -> PurchaseOrder:
    _require(po, "draft", "pending", "approved")
    if po.receipts or any(Decimal(i.received_qty) > 0 for i in po.items):
        raise Conflict("Goods have already been received for this order", "has_receipts")
    po.cancelled_at, po.cancelled_by, po.status_reason = utcnow(), user.id, reason
    _touch(po, "cancelled")
    audit.log(db, user.id, "cancel", "purchase_order", po.id, number=po.number, reason=reason)
    return po


def close_short(db: Session, po: PurchaseOrder, reason: str, user: User) -> PurchaseOrder:
    """Write off the undelivered remainder of a partially received order. Received quantities, purchases and stock
    movements stay as they are; the remainder is recorded per line as short_closed_qty, so it never counts as
    incoming stock again. Final: the order cannot be received against, reopened or cancelled afterwards."""
    _require(po, "partially_received")
    closed = []
    for i in po.items:
        rem = i.remaining_qty
        if rem > 0:
            closed.append({"variant_id": i.variant_id, "ordered": _qty(i.quantity), "received": _qty(i.received_qty),
                           "closed_short": _qty(rem)})
            i.short_closed_qty = rem
    po.closed_at, po.closed_by, po.status_reason = utcnow(), user.id, reason
    _touch(po, "closed_short")
    audit.log(db, user.id, "close_short", "purchase_order", po.id, number=po.number, reason=reason,
              closed_at=po.closed_at.isoformat(), lines=closed)
    return po


# ---------- receiving ----------


def _qty(d: Decimal) -> str:
    return format(Decimal(d).normalize(), "f")


def canonical_request(po_id: int, body: ReceiveIn) -> tuple[str, dict]:
    """Fingerprint of everything that defines a delivery. The submitting user is not part of it, so a colleague
    retrying the same delivery is recognised as the same request."""
    canon = {
        "purchase_order_id": po_id,
        "delivery_reference": body.delivery_reference,
        "received_date": body.received_date.isoformat(),
        "supplier_invoice_no": body.supplier_invoice_no.strip(),
        "notes": body.notes.strip(),
        "lines": sorted(({"variant_id": ln.variant_id, "quantity": _qty(ln.quantity)} for ln in body.lines),
                        key=lambda x: x["variant_id"]),
    }
    raw = json.dumps(canon, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest(), canon


def find_receipt(db: Session, po_id: int, reference: str) -> PurchaseOrderReceipt | None:
    return db.scalar(select(PurchaseOrderReceipt).where(PurchaseOrderReceipt.purchase_order_id == po_id,
                                                        PurchaseOrderReceipt.delivery_reference == reference))


def replay_or_conflict(existing: PurchaseOrderReceipt, fingerprint: str, canon: dict) -> PurchaseOrderReceipt:
    if existing.request_fingerprint == fingerprint:
        return existing
    differs = sorted(k for k in canon if canon[k] != (existing.request or {}).get(k))
    raise Conflict(f"Delivery reference {existing.delivery_reference} was already used for this order with "
                   f"different details ({', '.join(differs) or 'request'}). Use a new reference for a new delivery.",
                   "delivery_reference_conflict")


def receive(db: Session, po: PurchaseOrder, body: ReceiveIn, user: User) -> tuple[PurchaseOrderReceipt, bool]:
    """Returns (receipt, replayed). A replay changes nothing; a conflicting reuse raises 409."""
    fingerprint, canon = canonical_request(po.id, body)
    existing = find_receipt(db, po.id, body.delivery_reference)
    if existing is not None:
        return replay_or_conflict(existing, fingerprint, canon), True
    _require(po, *RECEIVABLE)
    if body.received_date > today_local():
        raise DomainError("Received date cannot be in the future", "future_date")
    ids = [ln.variant_id for ln in body.lines]
    if len(ids) != len(set(ids)):
        raise DomainError("Each variant may appear only once in a delivery", "duplicate_item")
    items = {i.variant_id: i for i in po.items}
    for ln in body.lines:
        item = items.get(ln.variant_id)
        if item is None:
            raise DomainError(f"Variant {ln.variant_id} is not on this purchase order", "not_on_order")
        if ln.quantity > item.remaining_qty:
            raise DomainError(f"Receiving {_qty(ln.quantity)} of {item.variant.sku} exceeds the remaining "
                              f"{_qty(item.remaining_qty)}", "over_receipt")

    # Claim the delivery reference first: the unique constraint stops a concurrent duplicate before any stock moves.
    receipt = PurchaseOrderReceipt(purchase_order_id=po.id, delivery_reference=body.delivery_reference,
                                   request_fingerprint=fingerprint, request=canon, received_date=body.received_date,
                                   user_id=user.id)
    db.add(receipt)
    db.flush()
    # The order charge is billed once, with the first delivery; later deliveries carry none.
    first = not db.scalar(select(PurchaseOrderReceipt.id).where(
        PurchaseOrderReceipt.purchase_order_id == po.id, PurchaseOrderReceipt.id != receipt.id).limit(1))
    purchase = create_purchase(db, PurchaseIn(
        supplier_id=po.supplier_id, supplier_invoice_no=body.supplier_invoice_no, purchase_date=body.received_date,
        notes=body.notes or f"{po.number} delivery {body.delivery_reference}",
        order_charge=po.order_charge if first else Decimal("0"),
        items=[PurchaseItemIn(variant_id=ln.variant_id, quantity=ln.quantity, unit_cost=items[ln.variant_id].unit_cost)
               for ln in body.lines]), user, po.location, purchase_order_id=po.id)
    receipt.purchase_id = purchase.id
    for ln in body.lines:
        items[ln.variant_id].received_qty = Decimal(items[ln.variant_id].received_qty) + ln.quantity
    done = all(i.remaining_qty == 0 for i in po.items)
    _touch(po, "received" if done else "partially_received")
    db.flush()
    audit.log(db, user.id, "receive", "purchase_order", po.id, number=po.number,
              delivery_reference=body.delivery_reference, purchase=purchase.number, status=po.status,
              lines=canon["lines"])
    return receipt, False


def receive_and_commit(db: Session, po_id: int, body: ReceiveIn, user: User) -> tuple[int, bool]:
    """Receive in its own transaction and commit. Returns (receipt id, replayed).

    Concurrency: the delivery reference is claimed first, so a simultaneous identical request fails on the unique
    constraint and is answered as a replay (or 409 if its details differ). A simultaneous *different* delivery is
    caught by the order's version check and must be retried against the new remaining quantities. Either way at
    most one set of stock movements is written for a reference.
    """
    po = db.get(PurchaseOrder, po_id)
    if po is None:
        raise NotFound("Purchase order not found")
    try:
        receipt, replayed = receive(db, po, body, user)
        receipt_id = receipt.id
        db.commit()
        return receipt_id, replayed
    except IntegrityError:
        db.rollback()
        existing = find_receipt(db, po_id, body.delivery_reference)
        if existing is None:
            raise Conflict("The order changed while receiving. Reload it and try again.") from None
        return replay_or_conflict(existing, *canonical_request(po_id, body)).id, True
    except StaleDataError:
        db.rollback()
        raise Conflict("The order changed while receiving. Reload it and try again.") from None
