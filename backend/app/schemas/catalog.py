from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import Field, field_validator, model_validator

from app.schemas.common import ORM, In

Gender = Literal["men", "women", "unisex", "boys", "girls"]
Unit = Literal["pcs", "pair", "set", "m"]
Money = Decimal


class NamedIn(In):
    name: str = Field(min_length=1, max_length=100)
    is_active: bool = True


class NamedOut(ORM):
    id: int
    name: str
    is_active: bool


class ProductBase(In):
    name: str = Field(min_length=1, max_length=200)
    brand_id: int | None = None
    category_id: int | None = None
    gender: Gender = "unisex"
    unit: Unit = "pcs"
    description: str = Field("", max_length=2000)
    mrp: Decimal = Field(ge=0, le=10_000_000, decimal_places=2)
    selling_price: Decimal = Field(ge=0, le=10_000_000, decimal_places=2)
    cost_price: Decimal = Field(Decimal("0"), ge=0, le=10_000_000, decimal_places=4)
    gst_rate: Decimal | None = Field(None, ge=0, le=28, decimal_places=2)
    is_active: bool = True

    @model_validator(mode="after")
    def _price_le_mrp(self):
        if self.selling_price > self.mrp:
            raise ValueError("Selling price cannot be more than MRP")
        return self


class ProductCreate(ProductBase):
    style_code: str = Field(min_length=2, max_length=40, pattern=r"^[A-Za-z0-9-]+$")

    @field_validator("style_code")
    @classmethod
    def _upper(cls, v: str) -> str:
        return v.upper()


class ProductUpdate(ProductBase):
    pass


class VariantOut(ORM):
    id: int
    product_id: int
    size: str
    color: str
    sku: str
    barcode: str
    price_override: Decimal | None
    price: Decimal
    avg_cost: Decimal
    stock_qty: Decimal
    reorder_level: Decimal
    is_active: bool


class ProductOut(ORM):
    id: int
    style_code: str
    name: str
    brand_id: int | None
    category_id: int | None
    brand: NamedOut | None
    category: NamedOut | None
    gender: str
    unit: str
    description: str
    mrp: Decimal
    selling_price: Decimal
    cost_price: Decimal
    gst_rate: Decimal | None
    is_active: bool
    created_at: datetime


class ProductListOut(ProductOut):
    variant_count: int = 0
    total_stock: Decimal = Decimal("0")


class ProductDetail(ProductOut):
    variants: list[VariantOut]


_label = Field(min_length=1, max_length=20, pattern=r"^[A-Za-z0-9 ./+-]+$")


class VariantGenerate(In):
    sizes: list[str] = Field(min_length=1, max_length=30)
    colors: list[str] = Field(min_length=1, max_length=30)
    reorder_level: Decimal | None = Field(None, ge=0, le=100000)

    @field_validator("sizes", "colors")
    @classmethod
    def _clean(cls, values: list[str]) -> list[str]:
        out: list[str] = []
        for v in values:
            v = " ".join(v.split())
            if not v or len(v) > 40:
                raise ValueError("Each value must be 1–40 characters")
            if v.lower() not in (x.lower() for x in out):
                out.append(v)
        return out


class VariantUpdate(In):
    barcode: str | None = Field(None, pattern=r"^\d{8,14}$")
    price_override: Decimal | None = Field(None, ge=0, le=10_000_000, decimal_places=2)
    reorder_level: Decimal | None = Field(None, ge=0, le=100000)
    is_active: bool | None = None


class VariantSearchOut(VariantOut):
    product_name: str
    style_code: str
    brand: str | None
    category: str | None
    unit: str
    mrp: Decimal
    gst_rate: Decimal | None
    in_transit: Decimal | None = None  # stock list only: transferred to this store, not yet received


class StockChange(In):
    variant_id: int
    location_id: int | None = None
    quantity: Decimal = Field(gt=0, le=1_000_000, decimal_places=3)
    unit_cost: Decimal | None = Field(None, ge=0, le=10_000_000, decimal_places=4)
    reason: str = Field("", max_length=200)


class StockOut(In):
    variant_id: int
    location_id: int | None = None
    quantity: Decimal = Field(gt=0, le=1_000_000, decimal_places=3)
    reason: Literal["damaged", "lost", "returned_to_supplier", "internal_use", "other"]
    note: str = Field("", max_length=150)


class StockAdjust(In):
    variant_id: int
    location_id: int | None = None
    counted_qty: Decimal = Field(ge=0, le=1_000_000, decimal_places=3)
    reason: str = Field("Physical count", max_length=200)


class MovementOut(ORM):
    id: int
    created_at: datetime
    variant_id: int
    type: str
    quantity: Decimal
    balance_after: Decimal
    location_id: int | None = None
    location_code: str | None = None
    unit_cost: Decimal
    reason: str
    ref_type: str | None
    ref_id: int | None
    user_id: int | None
    sku: str
    product_name: str
    size: str
    color: str
    user_name: str | None


class SupplierIn(In):
    name: str = Field(min_length=1, max_length=150)
    phone: str = Field("", max_length=20, pattern=r"^$|^[0-9+ -]{6,20}$")
    email: str = Field("", max_length=120, pattern=r"^$|^[^@\s]+@[^@\s]+\.[^@\s]+$")
    gstin: str = Field("", max_length=15, pattern=r"^$|^[0-9]{2}[A-Z0-9]{13}$")
    address: str = Field("", max_length=300)
    is_active: bool = True
    lead_time_days: int | None = Field(None, ge=0, le=365)
    order_charge: Decimal | None = Field(None, ge=0, le=10_000_000, decimal_places=2)


class SupplierOut(ORM):
    id: int
    name: str
    phone: str
    email: str
    gstin: str
    address: str
    is_active: bool
    lead_time_days: int | None = None
    order_charge: Decimal | None = None
    created_at: datetime


class PurchaseItemIn(In):
    variant_id: int
    quantity: Decimal = Field(gt=0, le=1_000_000, decimal_places=3)
    unit_cost: Decimal = Field(ge=0, le=10_000_000, decimal_places=4)


class PurchaseIn(In):
    supplier_id: int
    location_id: int | None = None
    supplier_invoice_no: str = Field("", max_length=50)
    purchase_date: date
    notes: str = Field("", max_length=300)
    order_charge: Decimal = Field(Decimal("0"), ge=0, le=10_000_000, decimal_places=2)
    items: list[PurchaseItemIn] = Field(min_length=1, max_length=500)


class PurchaseItemOut(ORM):
    id: int
    variant_id: int
    quantity: Decimal
    unit_cost: Decimal
    line_total: Decimal
    sku: str
    product_name: str
    size: str
    color: str


class PurchaseOut(ORM):
    id: int
    number: str
    supplier_id: int
    supplier_name: str
    supplier_invoice_no: str
    purchase_date: date
    order_charge: Decimal = Decimal("0")
    total: Decimal
    notes: str
    created_at: datetime
    item_count: int
    location_id: int | None = None
    location_code: str | None = None


class PurchaseDetail(PurchaseOut):
    items: list[PurchaseItemOut]
