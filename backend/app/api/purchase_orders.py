from fastapi import APIRouter, Depends, Response
from sqlalchemy import or_, select
from sqlalchemy.orm import joinedload, selectinload

from app.api.pagination import PageParams, paginate
from app.core.deps import DB, ManagerUser
from app.core.errors import NotFound
from app.models import ProductVariant, PurchaseOrder, PurchaseOrderItem, PurchaseOrderReceipt, Supplier
from app.schemas.common import Page
from app.schemas.replenishment import (
    POApproveIn,
    PODetail,
    POIn,
    POOut,
    POReason,
    PORejectIn,
    POStatus,
    ReceiveIn,
    ReceiveResult,
)
from app.services import purchase_orders as svc

router = APIRouter(prefix="/purchase-orders", tags=["purchase orders"])

_FIELDS = ("id", "number", "supplier_id", "status", "expected_date", "expected_date_source", "notes", "total",
           "created_by", "created_at", "submitted_at", "approved_at", "approved_by", "rejected_at", "cancelled_at",
           "closed_at", "closed_by", "status_reason", "version")


def _receipt(r: PurchaseOrderReceipt) -> dict:
    return {"id": r.id, "delivery_reference": r.delivery_reference, "received_date": r.received_date,
            "purchase_id": r.purchase_id, "purchase_number": r.purchase.number if r.purchase else None,
            "user_id": r.user_id, "created_at": r.created_at, "lines": (r.request or {}).get("lines", [])}


def _out(po: PurchaseOrder, detail: bool = False):
    data = {f: getattr(po, f) for f in _FIELDS} | {"supplier_name": po.supplier.name, "item_count": len(po.items)}
    if not detail:
        return POOut.model_validate(data)
    items = [{"id": i.id, "variant_id": i.variant_id, "sku": i.variant.sku, "product_name": i.variant.product.name,
              "size": i.variant.size, "color": i.variant.color, "quantity": i.quantity, "unit_cost": i.unit_cost,
              "received_qty": i.received_qty, "short_closed_qty": i.short_closed_qty,
              "remaining_qty": i.remaining_qty,
              "line_total": round(i.quantity * i.unit_cost, 2)} for i in po.items]
    return PODetail.model_validate(data | {"items": items, "receipts": [_receipt(r) for r in po.receipts]})


def _load(db, po_id: int) -> PurchaseOrder:
    po = db.scalar(select(PurchaseOrder).options(
        joinedload(PurchaseOrder.supplier),
        selectinload(PurchaseOrder.items).joinedload(PurchaseOrderItem.variant).joinedload(ProductVariant.product),
        selectinload(PurchaseOrder.receipts).joinedload(PurchaseOrderReceipt.purchase))
        .where(PurchaseOrder.id == po_id))
    if po is None:
        raise NotFound("Purchase order not found")
    return po


def _done(db, po_id: int) -> PODetail:
    db.commit()
    db.expire_all()
    return _out(_load(db, po_id), detail=True)


@router.get("", response_model=Page[POOut])
def list_orders(_: ManagerUser, db: DB, p: PageParams = Depends(), status: POStatus | None = None,
                supplier_id: int | None = None):
    stmt = (select(PurchaseOrder).options(joinedload(PurchaseOrder.supplier), selectinload(PurchaseOrder.items))
            .order_by(PurchaseOrder.id.desc()))
    if status:
        stmt = stmt.where(PurchaseOrder.status == status)
    if supplier_id:
        stmt = stmt.where(PurchaseOrder.supplier_id == supplier_id)
    if p.q:
        like = f"%{p.q}%"
        stmt = stmt.join(Supplier).where(or_(PurchaseOrder.number.ilike(like), Supplier.name.ilike(like)))
    page = paginate(db, stmt, p)
    page["items"] = [_out(x) for x in page["items"]]
    return page


@router.get("/{po_id}", response_model=PODetail)
def get_order(po_id: int, _: ManagerUser, db: DB):
    return _out(_load(db, po_id), detail=True)


@router.post("", response_model=PODetail, status_code=201)
def create_order(body: POIn, user: ManagerUser, db: DB):
    po = svc.create(db, body, user)
    return _done(db, po.id)


@router.put("/{po_id}", response_model=PODetail)
def update_order(po_id: int, body: POIn, user: ManagerUser, db: DB):
    svc.update_draft(db, _load(db, po_id), body, user)
    return _done(db, po_id)


@router.post("/{po_id}/submit", response_model=PODetail)
def submit_order(po_id: int, user: ManagerUser, db: DB):
    svc.submit(db, _load(db, po_id), user)
    return _done(db, po_id)


@router.post("/{po_id}/approve", response_model=PODetail)
def approve_order(po_id: int, user: ManagerUser, db: DB, body: POApproveIn | None = None):
    svc.approve(db, _load(db, po_id), body or POApproveIn(), user)
    return _done(db, po_id)


@router.post("/{po_id}/reject", response_model=PODetail)
def reject_order(po_id: int, body: PORejectIn, user: ManagerUser, db: DB):
    svc.reject(db, _load(db, po_id), body.reason, user)
    return _done(db, po_id)


@router.post("/{po_id}/cancel", response_model=PODetail)
def cancel_order(po_id: int, user: ManagerUser, db: DB, body: POReason | None = None):
    svc.cancel(db, _load(db, po_id), (body or POReason()).reason, user)
    return _done(db, po_id)


@router.post("/{po_id}/close-short", response_model=PODetail)
def close_short_order(po_id: int, body: PORejectIn, user: ManagerUser, db: DB):
    """Close a partially received order: the undelivered remainder is written off (reason required). Received
    goods, purchases and stock movements are untouched; no further receiving is possible."""
    svc.close_short(db, _load(db, po_id), body.reason, user)
    return _done(db, po_id)


@router.post("/{po_id}/receive", response_model=ReceiveResult, status_code=201)
def receive_order(po_id: int, body: ReceiveIn, user: ManagerUser, db: DB, response: Response):
    """Receive goods (fully or partly). Repeating an identical request returns the existing receipt (200, replayed)
    without changing stock; reusing the reference with different details is rejected (409)."""
    receipt_id, replayed = svc.receive_and_commit(db, po_id, body, user)
    if replayed:
        response.status_code = 200
    db.expire_all()
    po = _load(db, po_id)
    receipt = next(r for r in po.receipts if r.id == receipt_id)
    return {"replayed": replayed, "receipt": _receipt(receipt), "purchase_order": _out(po, detail=True)}
