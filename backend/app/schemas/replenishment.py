"""Schemas for the replenishment foundation (R1): planning settings, festival calendar, supplier prices and
purchase orders. See docs/ARCHITECTURE.md §7."""

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import Field, field_validator, model_validator

from app.schemas.common import ORM, In

# ISO 3166-2:IN state / union-territory codes (store state and festival regional relevance).
STATE_CODES: dict[str, str] = {
    "AN": "Andaman and Nicobar Islands", "AP": "Andhra Pradesh", "AR": "Arunachal Pradesh", "AS": "Assam",
    "BR": "Bihar", "CG": "Chhattisgarh", "CH": "Chandigarh", "DH": "Dadra and Nagar Haveli and Daman and Diu",
    "DL": "Delhi", "GA": "Goa", "GJ": "Gujarat", "HP": "Himachal Pradesh", "HR": "Haryana", "JH": "Jharkhand",
    "JK": "Jammu and Kashmir", "KA": "Karnataka", "KL": "Kerala", "LA": "Ladakh", "LD": "Lakshadweep",
    "MH": "Maharashtra", "ML": "Meghalaya", "MN": "Manipur", "MP": "Madhya Pradesh", "MZ": "Mizoram",
    "NL": "Nagaland", "OD": "Odisha", "PB": "Punjab", "PY": "Puducherry", "RJ": "Rajasthan", "SK": "Sikkim",
    "TN": "Tamil Nadu", "TR": "Tripura", "TS": "Telangana", "UK": "Uttarakhand", "UP": "Uttar Pradesh",
    "WB": "West Bengal",
}

D = Decimal


class ReplenishmentConfig(In):
    """Every planning value (approved plan §6.9). Stored in store_settings.replenishment_config; unset = default."""
    # Sales windows and base rate
    recent_days: int = Field(28, ge=7, le=180)
    long_days: int = Field(90, ge=14, le=730)
    recent_weight: Decimal = Field(D("0.6"), gt=0, lt=1)
    min_history_days: int = Field(14, ge=1, le=180)
    # Trend, seasonality and indicators
    trend_min: Decimal = Field(D("0.7"), gt=0, lt=1)
    trend_max: Decimal = Field(D("1.3"), gt=1, le=5)
    seasonal_min: Decimal = Field(D("0.5"), gt=0, lt=1)
    seasonal_max: Decimal = Field(D("2.0"), gt=1, le=5)
    seasonal_min_valid_months: int = Field(10, ge=1, le=12)
    seasonal_min_month_days: int = Field(15, ge=1, le=28)
    falling_threshold: Decimal = Field(D("0.8"), gt=0, lt=1)
    dead_stock_days: int = Field(90, ge=7, le=730)
    evidence_units: int = Field(10, ge=1, le=10_000)
    partial_day_weight: Decimal = Field(D("0.5"), ge=0, le=1)
    # Spike detection (forward-safe, frozen per day)
    spike_mad_k: Decimal = Field(D("3.5"), gt=0, le=20)
    spike_min_multiple: Decimal = Field(D("3.0"), ge=1, le=50)
    spike_min_units: Decimal = Field(D("5"), ge=0, le=100_000)
    spike_persist_days: int = Field(3, ge=2, le=30)
    spike_persist_window: int = Field(7, ge=2, le=60)
    spike_lookback_days: int = Field(56, ge=14, le=365)
    spike_min_lookback_days: int = Field(28, ge=7, le=365)
    # Planning periods
    review_days: int = Field(14, ge=1, le=180)
    safety_days: int = Field(7, ge=0, le=180)
    lookahead_days: int = Field(60, ge=1, le=365)
    urgency_high_days: int = Field(7, ge=0, le=180)
    backtest_horizon_days: int = Field(14, ge=1, le=90)
    # Transfers between stores (multi-store Phase 3): an assumption, labelled as such wherever it is used
    transfer_days: int = Field(2, ge=0, le=60)
    # Suppliers
    default_lead_time_days: int = Field(14, ge=0, le=365)
    price_max_age_days: int = Field(180, ge=1, le=1095)
    min_on_time_orders: int = Field(3, ge=1, le=100)
    # Support level (qualitative, no numeric confidence)
    support_strong_days: int = Field(60, ge=1, le=730)
    support_strong_units: int = Field(20, ge=1, le=100_000)
    support_max_cv: Decimal = Field(D("0.5"), gt=0, le=10)

    @model_validator(mode="after")
    def _consistent(self):
        problems = []
        if self.recent_days >= self.long_days:
            problems.append("recent_days must be shorter than long_days")
        if self.min_history_days > self.long_days:
            problems.append("min_history_days cannot exceed long_days")
        if self.spike_persist_days > self.spike_persist_window:
            problems.append("spike_persist_days cannot exceed spike_persist_window")
        if self.spike_min_lookback_days > self.spike_lookback_days:
            problems.append("spike_min_lookback_days cannot exceed spike_lookback_days")
        if self.lookahead_days < self.review_days:
            problems.append("lookahead_days must be at least review_days")
        if self.urgency_high_days > self.review_days:
            problems.append("urgency_high_days cannot exceed review_days")
        if problems:
            raise ValueError("; ".join(problems))
        return self


class ConfigOut(ORM):
    config: ReplenishmentConfig
    defaults: ReplenishmentConfig
    customised: list[str]


# ---------- Festival calendar ----------
FestivalType = Literal["festival", "season", "promotion", "other"]


class FestivalIn(In):
    name: str = Field(min_length=1, max_length=100)
    type: FestivalType = "festival"
    start_date: date
    end_date: date
    states: list[str] = Field(default_factory=list, max_length=len(STATE_CODES))
    category_ids: list[int] = Field(default_factory=list, max_length=200)
    expected_change_pct: Decimal | None = Field(None, ge=-90, le=500, decimal_places=2)
    prep_days: int = Field(0, ge=0, le=365)
    notes: str = Field("", max_length=300)
    is_active: bool = True

    @field_validator("states")
    @classmethod
    def _states(cls, v: list[str]) -> list[str]:
        v = sorted({s.strip().upper() for s in v})
        bad = [s for s in v if s not in STATE_CODES]
        if bad:
            raise ValueError(f"Unknown state code(s): {', '.join(bad)}")
        return v

    @field_validator("category_ids")
    @classmethod
    def _cats(cls, v: list[int]) -> list[int]:
        return sorted(set(v))

    @model_validator(mode="after")
    def _dates(self):
        if self.end_date < self.start_date:
            raise ValueError("end_date must be on or after start_date")
        if (self.end_date - self.start_date).days > 366:
            raise ValueError("An entry can cover at most 367 days")
        return self


class FestivalOut(ORM):
    id: int
    lineage_id: int
    name: str
    type: str
    start_date: date
    end_date: date
    states: list[str]
    category_ids: list[int]
    expected_change_pct: Decimal | None
    prep_days: int
    notes: str
    is_active: bool
    is_simulated: bool
    recorded_at: datetime
    superseded_at: datetime | None
    recorded_by: int | None


# ---------- Supplier prices ----------
class SupplierPriceIn(In):
    product_id: int | None = None
    variant_id: int | None = None
    unit_price: Decimal = Field(ge=0, le=10_000_000, decimal_places=4)
    min_order_qty: Decimal = Field(D("1"), gt=0, le=1_000_000, decimal_places=3)
    pack_size: Decimal = Field(D("1"), gt=0, le=1_000_000, decimal_places=3)
    valid_from: date
    valid_until: date | None = None
    note: str = Field("", max_length=200)
    is_active: bool = True

    @model_validator(mode="after")
    def _target(self):
        if (self.product_id is None) == (self.variant_id is None):
            raise ValueError("Give exactly one of product_id or variant_id")
        if self.valid_until is not None and self.valid_until < self.valid_from:
            raise ValueError("valid_until must be on or after valid_from")
        return self


class SupplierPriceOut(ORM):
    id: int
    lineage_id: int
    supplier_id: int
    product_id: int | None
    variant_id: int | None
    unit_price: Decimal
    min_order_qty: Decimal
    pack_size: Decimal
    valid_from: date
    valid_until: date | None
    note: str
    is_active: bool
    recorded_at: datetime
    superseded_at: datetime | None
    recorded_by: int | None
    target_label: str = ""  # display only: "Product size · colour (SKU)" or "Product (whole product, style)"

    @model_validator(mode="before")
    @classmethod
    def _target_label(cls, obj):
        if isinstance(obj, dict):
            return obj
        data = {f: getattr(obj, f) for f in cls.model_fields if f != "target_label"}
        v, p = getattr(obj, "variant", None), getattr(obj, "product", None)
        if v is not None:
            data["target_label"] = f"{v.product.name} {v.size} · {v.color} ({v.sku})"
        elif p is not None:
            data["target_label"] = f"{p.name} (whole product, {p.style_code})"
        return data


# ---------- Purchase orders ----------
POStatus = Literal["draft", "pending", "approved", "rejected", "partially_received", "received", "cancelled",
                   "closed_short"]


class POItemIn(In):
    variant_id: int
    quantity: Decimal = Field(gt=0, le=1_000_000, decimal_places=3)
    unit_cost: Decimal = Field(ge=0, le=10_000_000, decimal_places=4)


class POIn(In):
    supplier_id: int
    location_id: int | None = None
    expected_date: date | None = None
    notes: str = Field("", max_length=300)
    order_charge: Decimal = Field(Decimal("0"), ge=0, le=10_000_000, decimal_places=2)  # billed with 1st delivery
    items: list[POItemIn] = Field(min_length=1, max_length=500)


class POReason(In):
    reason: str = Field("", max_length=300)


class PORejectIn(In):
    reason: str = Field(min_length=1, max_length=300)


class POApproveIn(In):
    expected_date: date | None = None


class ReceiveLineIn(In):
    variant_id: int
    quantity: Decimal = Field(gt=0, le=1_000_000, decimal_places=3)


class ReceiveIn(In):
    delivery_reference: str = Field(min_length=1, max_length=50)
    received_date: date
    supplier_invoice_no: str = Field("", max_length=50)
    notes: str = Field("", max_length=300)
    lines: list[ReceiveLineIn] = Field(min_length=1, max_length=500)

    @field_validator("delivery_reference")
    @classmethod
    def _ref(cls, v: str) -> str:
        v = " ".join(v.split()).upper()
        if not v:
            raise ValueError("delivery_reference is required")
        return v


class POItemOut(ORM):
    id: int
    variant_id: int
    sku: str
    product_name: str
    size: str
    color: str
    quantity: Decimal
    unit_cost: Decimal
    received_qty: Decimal
    short_closed_qty: Decimal
    remaining_qty: Decimal
    line_total: Decimal


class ReceiptOut(ORM):
    id: int
    delivery_reference: str
    received_date: date
    purchase_id: int | None
    purchase_number: str | None
    user_id: int
    created_at: datetime
    lines: list[dict]


class POOut(ORM):
    id: int
    number: str
    supplier_id: int
    supplier_name: str
    status: str
    expected_date: date | None
    expected_date_source: str | None
    notes: str
    order_charge: Decimal = Decimal("0")
    total: Decimal
    created_by: int
    created_at: datetime
    submitted_at: datetime | None
    approved_at: datetime | None
    approved_by: int | None
    rejected_at: datetime | None
    cancelled_at: datetime | None
    closed_at: datetime | None
    closed_by: int | None
    status_reason: str
    version: int
    item_count: int
    location_id: int | None = None
    location_code: str | None = None


class PODetail(POOut):
    items: list[POItemOut]
    receipts: list[ReceiptOut]


class ReceiveResult(ORM):
    replayed: bool
    receipt: ReceiptOut
    purchase_order: PODetail


# ---------- Replenishment plans (R2) ----------


class RecommendationApproveIn(In):
    supplier_id: int | None = None  # default: the recommended supplier; must be eligible in the comparison
    accept_moq: bool | None = None  # required when the chosen supplier's minimum order exceeds the quantity
    # Required: the unit price the manager confirms (excluding GST); the comparison price is reference only.
    unit_price: Decimal | None = Field(None, gt=0, le=10_000_000, decimal_places=4)
    reason: str = Field("", max_length=300)


class RecommendationTransferIn(In):
    """Create a draft transfer from another store for a purchase line (multi-store Phase 3)."""
    from_location_id: int  # a location of a store offered in the line's transfer options
    quantity: Decimal | None = Field(None, gt=0, le=1_000_000, decimal_places=3)  # default: the suggested quantity
    notes: str = Field("", max_length=200)


class RecommendationDismissIn(In):
    reason: str = Field(min_length=1, max_length=300)
