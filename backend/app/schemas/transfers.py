"""Stock transfers between stores and moves between locations of one store (multi-store Phase 2)."""

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import Field, field_validator

from app.schemas.common import ORM, In

TransferStatus = Literal["draft", "submitted", "approved", "rejected", "dispatched", "partially_received", "received",
                         "cancelled", "closed_short"]
Qty = Decimal


class TransferItemIn(In):
    variant_id: int
    quantity: Qty = Field(gt=0, le=1_000_000, decimal_places=3)


class TransferIn(In):
    from_location_id: int
    to_location_id: int
    notes: str = Field("", max_length=300)
    items: list[TransferItemIn] = Field(min_length=1, max_length=500)


class TransferReason(In):
    reason: str = Field("", max_length=300)


class TransferReasonRequired(In):
    reason: str = Field(min_length=1, max_length=300)

    @field_validator("reason")
    @classmethod
    def _r(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("A reason is required")
        return v


class TransferReceiveLineIn(In):
    variant_id: int
    quantity: Qty = Field(gt=0, le=1_000_000, decimal_places=3)


class TransferReceiveIn(In):
    delivery_reference: str = Field(min_length=1, max_length=50)
    received_date: date
    location_id: int | None = None  # default: the transfer's destination location
    notes: str = Field("", max_length=300)
    lines: list[TransferReceiveLineIn] = Field(min_length=1, max_length=500)

    @field_validator("delivery_reference")
    @classmethod
    def _ref(cls, v: str) -> str:
        v = " ".join(v.split()).upper()
        if not v:
            raise ValueError("delivery_reference is required")
        return v


class MoveIn(In):
    """Move stock between two locations of the active store, immediately (no approval)."""
    variant_id: int
    from_location_id: int
    to_location_id: int
    quantity: Qty = Field(gt=0, le=1_000_000, decimal_places=3)
    reason: str = Field("", max_length=200)


class MoveOut(ORM):
    variant_id: int
    sku: str
    quantity: Qty
    from_location_id: int
    from_location_code: str
    from_qty: Qty
    to_location_id: int
    to_location_code: str
    to_qty: Qty
    store_total: Qty


class TransferItemOut(ORM):
    id: int
    variant_id: int
    sku: str
    product_name: str
    size: str
    color: str
    unit: str
    quantity: Qty
    dispatched_qty: Qty
    received_qty: Qty
    lost_qty: Qty
    in_transit_qty: Qty


class TransferReceiptOut(ORM):
    id: int
    delivery_reference: str
    received_date: date
    location_code: str | None
    user_id: int
    created_at: datetime
    lines: list[dict]


class TransferOut(ORM):
    id: int
    number: str
    status: str
    from_store_id: int
    from_store_code: str
    from_store_name: str
    from_location_id: int
    from_location_code: str
    from_location_name: str
    to_store_id: int
    to_store_code: str
    to_store_name: str
    to_location_id: int
    to_location_code: str
    to_location_name: str
    direction: Literal["outgoing", "incoming", "other"]
    notes: str
    created_by: int
    created_at: datetime
    submitted_at: datetime | None
    approved_at: datetime | None
    approved_by: int | None
    rejected_at: datetime | None
    cancelled_at: datetime | None
    dispatched_at: datetime | None
    dispatched_by: int | None
    closed_at: datetime | None
    closed_by: int | None
    status_reason: str
    version: int
    item_count: int
    total_qty: Qty
    in_transit_qty: Qty
    actions: list[str]  # what this user may do now


class TransferDetail(TransferOut):
    items: list[TransferItemOut]
    receipts: list[TransferReceiptOut]


class DirectoryLocation(ORM):
    id: int
    code: str
    name: str
    type: str


class DirectoryStore(ORM):
    id: int
    code: str
    name: str
    locations: list[DirectoryLocation]
