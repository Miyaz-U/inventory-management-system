from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import Field, field_validator

from app.schemas.common import ORM, In
from app.schemas.replenishment import STATE_CODES

Role = Literal["admin", "manager", "cashier"]


class LoginIn(In):
    username: str = Field(min_length=1, max_length=50)
    password: str = Field(min_length=1, max_length=128)


class UserOut(ORM):
    id: int
    username: str
    full_name: str
    role: Role
    is_active: bool
    created_at: datetime
    store_ids: list[int] = []


class TokenOut(ORM):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class ChangePasswordIn(In):
    current_password: str = Field(max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class ProfileUpdate(In):
    """Self-service profile edit: only the signed-in user's own username and full name. Any other field
    (role, is_active, password, id) is rejected by extra="forbid"."""
    username: str | None = Field(None, min_length=3, max_length=50, pattern=r"^[A-Za-z0-9_.-]+$")
    full_name: str | None = Field(None, min_length=1, max_length=120)


class UserCreate(In):
    username: str = Field(min_length=3, max_length=50, pattern=r"^[A-Za-z0-9_.-]+$")
    full_name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=8, max_length=128)
    role: Role
    # Cashiers exactly one store, managers one or more; administrators none (they may use every store). Omitted:
    # the only active store when there is exactly one.
    store_ids: list[int] | None = Field(None, max_length=100)


class UserUpdate(In):
    full_name: str | None = Field(None, min_length=1, max_length=120)
    role: Role | None = None
    is_active: bool | None = None
    password: str | None = Field(None, min_length=8, max_length=128)
    store_ids: list[int] | None = Field(None, max_length=100)


class SettingsIO(ORM):
    store_name: str = Field(min_length=1, max_length=120)
    address: str = Field("", max_length=300)
    phone: str = Field("", max_length=20)
    gstin: str = Field("", max_length=15, pattern=r"^$|^[0-9]{2}[A-Z0-9]{13}$")
    invoice_prefix: str = Field("INV", min_length=1, max_length=6, pattern=r"^[A-Z0-9]+$")
    gst_slab_threshold: Decimal = Field(ge=0)
    gst_rate_low: Decimal = Field(ge=0, le=28)
    gst_rate_high: Decimal = Field(ge=0, le=28)
    cashier_max_discount_pct: Decimal = Field(ge=0, le=100)
    return_window_days: int = Field(ge=0, le=365)
    default_reorder_level: int = Field(ge=0, le=10000)
    upi_id: str = Field("", max_length=60, pattern=r"^$|^[A-Za-z0-9._-]{2,}@[A-Za-z0-9]{2,}$")
    # Store state for regional festival relevance ("" = not set). Optional so older clients that do not
    # send it keep the stored value.
    state_code: str | None = Field(None, max_length=2)

    @field_validator("state_code")
    @classmethod
    def _state(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = v.strip().upper()
        if v and v not in STATE_CODES:
            raise ValueError("Unknown Indian state / union territory code")
        return v


class AuditOut(ORM):
    id: int
    created_at: datetime
    user_id: int | None
    action: str
    entity: str
    entity_id: int | None
    details: dict
