from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import Field, field_validator

from app.schemas.common import ORM, In
from app.schemas.replenishment import STATE_CODES

LocationType = Literal["warehouse", "retail_floor", "backroom", "other"]
CODE = r"^[A-Za-z0-9][A-Za-z0-9_-]*$"


def _state(v: str | None) -> str | None:
    if v is None:
        return v
    v = v.strip().upper()
    if v and v not in STATE_CODES:
        raise ValueError("Unknown Indian state / union territory code")
    return v


class StoreFields(In):
    name: str = Field(min_length=1, max_length=120)
    address: str = Field("", max_length=300)
    phone: str = Field("", max_length=20)
    gstin: str = Field("", max_length=15, pattern=r"^$|^[0-9]{2}[A-Z0-9]{13}$")
    upi_id: str = Field("", max_length=60, pattern=r"^$|^[A-Za-z0-9._-]{2,}@[A-Za-z0-9]{2,}$")
    state_code: str = Field("", max_length=2)
    invoice_prefix: str = Field("INV", min_length=1, max_length=6, pattern=r"^[A-Z0-9]+$")

    @field_validator("state_code")
    @classmethod
    def _st(cls, v):
        return _state(v)


class StoreCreate(StoreFields):
    code: str = Field(min_length=2, max_length=12, pattern=CODE)
    location_name: str = Field("Main stock", min_length=1, max_length=120)
    location_type: LocationType = "retail_floor"


class StoreUpdate(In):
    name: str | None = Field(None, min_length=1, max_length=120)
    address: str | None = Field(None, max_length=300)
    phone: str | None = Field(None, max_length=20)
    gstin: str | None = Field(None, max_length=15, pattern=r"^$|^[0-9]{2}[A-Z0-9]{13}$")
    upi_id: str | None = Field(None, max_length=60, pattern=r"^$|^[A-Za-z0-9._-]{2,}@[A-Za-z0-9]{2,}$")
    state_code: str | None = Field(None, max_length=2)
    invoice_prefix: str | None = Field(None, min_length=1, max_length=6, pattern=r"^[A-Z0-9]+$")
    is_active: bool | None = None

    @field_validator("state_code")
    @classmethod
    def _st(cls, v):
        return _state(v)


class LocationOut(ORM):
    id: int
    store_id: int
    code: str
    name: str
    type: str
    is_active: bool
    is_sales_location: bool
    is_receiving_location: bool
    is_system: bool = False


class StoreOut(ORM):
    id: int
    code: str
    name: str
    address: str
    phone: str
    gstin: str
    upi_id: str
    state_code: str
    invoice_prefix: str
    is_active: bool
    created_at: datetime
    locations: list[LocationOut]


class LocationCreate(In):
    code: str = Field(min_length=2, max_length=20, pattern=CODE)
    name: str = Field(min_length=1, max_length=120)
    type: LocationType = "retail_floor"
    is_sales_location: bool = False
    is_receiving_location: bool = False


class LocationUpdate(In):
    name: str | None = Field(None, min_length=1, max_length=120)
    type: LocationType | None = None
    is_active: bool | None = None
    is_sales_location: bool | None = None
    is_receiving_location: bool | None = None


class BalanceOut(ORM):
    variant_id: int
    sku: str
    product_name: str
    size: str
    color: str
    location_id: int
    location_code: str
    location_name: str
    quantity: Decimal


class ConsolidatedOut(ORM):
    variant_id: int
    sku: str
    product_name: str
    size: str
    color: str
    by_store: dict[str, Decimal]  # on hand
    in_transit: Decimal = Decimal(0)  # dispatched between these stores, not yet received
    total: Decimal
