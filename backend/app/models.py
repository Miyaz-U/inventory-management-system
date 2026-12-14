"""All SQLAlchemy models (single-store fashion retail)."""

from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base

Money = Numeric(12, 2)
Cost = Numeric(12, 4)
Qty = Numeric(12, 3)

ROLES = ("admin", "manager", "cashier")
UNITS = ("pcs", "pair", "set", "m")
GENDERS = ("men", "women", "unisex", "boys", "girls")
MOVEMENT_TYPES = ("stock_in", "purchase", "sale", "return", "stock_out", "adjustment")
PAYMENT_METHODS = ("cash", "upi", "card", "exchange")  # exchange = credit from a returned item


def utcnow() -> datetime:
    return datetime.now(UTC)


def _in(col: str, values: tuple[str, ...]) -> str:
    return f"{col} IN ({', '.join(repr(v) for v in values)})"


class TimestampMixin:
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class User(TimestampMixin, Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint(_in("role", ROLES), name="role"),)
    username: Mapped[str] = mapped_column(String(50), unique=True)
    full_name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class StoreSettings(Base):
    __tablename__ = "store_settings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_name: Mapped[str] = mapped_column(String(120), default="My Fashion Store")
    address: Mapped[str] = mapped_column(String(300), default="")
    phone: Mapped[str] = mapped_column(String(20), default="")
    gstin: Mapped[str] = mapped_column(String(15), default="")
    invoice_prefix: Mapped[str] = mapped_column(String(6), default="INV")
    gst_slab_threshold: Mapped[Decimal] = mapped_column(Money, default=Decimal("2500"))
    gst_rate_low: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("5"))
    gst_rate_high: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("18"))
    cashier_max_discount_pct: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("10"))
    return_window_days: Mapped[int] = mapped_column(Integer, default=30)
    default_reorder_level: Mapped[int] = mapped_column(Integer, default=5)
    upi_id: Mapped[str] = mapped_column(String(60), default="", server_default="")


class Brand(TimestampMixin, Base):
    __tablename__ = "brands"
    name: Mapped[str] = mapped_column(String(100), unique=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class Category(TimestampMixin, Base):
    __tablename__ = "categories"
    name: Mapped[str] = mapped_column(String(100), unique=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class Supplier(TimestampMixin, Base):
    __tablename__ = "suppliers"
    name: Mapped[str] = mapped_column(String(150), unique=True)
    phone: Mapped[str] = mapped_column(String(20), default="")
    email: Mapped[str] = mapped_column(String(120), default="")
    gstin: Mapped[str] = mapped_column(String(15), default="")
    address: Mapped[str] = mapped_column(String(300), default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class Product(TimestampMixin, Base):
    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint(_in("unit", UNITS), name="unit"),
        CheckConstraint(_in("gender", GENDERS), name="gender"),
        CheckConstraint("mrp >= 0 AND selling_price >= 0 AND cost_price >= 0", name="prices_positive"),
        CheckConstraint("selling_price <= mrp", name="price_le_mrp"),
        CheckConstraint("gst_rate IS NULL OR (gst_rate >= 0 AND gst_rate <= 28)", name="gst_rate"),
    )
    style_code: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(200), index=True)
    brand_id: Mapped[int | None] = mapped_column(ForeignKey("brands.id"), index=True)
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id"), index=True)
    gender: Mapped[str] = mapped_column(String(10), default="unisex")
    unit: Mapped[str] = mapped_column(String(8), default="pcs")
    description: Mapped[str] = mapped_column(Text, default="")
    mrp: Mapped[Decimal] = mapped_column(Money)
    selling_price: Mapped[Decimal] = mapped_column(Money)
    cost_price: Mapped[Decimal] = mapped_column(Cost, default=Decimal("0"))
    gst_rate: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    brand: Mapped[Brand | None] = relationship()
    category: Mapped[Category | None] = relationship()
    variants: Mapped[list["ProductVariant"]] = relationship(back_populates="product", order_by="ProductVariant.id")


class ProductVariant(TimestampMixin, Base):
    __tablename__ = "product_variants"
    __table_args__ = (
        UniqueConstraint("product_id", "size", "color", name="uq_variant_size_color"),
        CheckConstraint("stock_qty >= 0", name="stock_non_negative"),
        CheckConstraint("avg_cost >= 0 AND reorder_level >= 0", name="non_negative"),
        CheckConstraint("price_override IS NULL OR price_override >= 0", name="price_override"),
    )
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    size: Mapped[str] = mapped_column(String(20))
    color: Mapped[str] = mapped_column(String(40))
    sku: Mapped[str] = mapped_column(String(64), unique=True)
    barcode: Mapped[str] = mapped_column(String(32), unique=True)
    price_override: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    avg_cost: Mapped[Decimal] = mapped_column(Cost, default=Decimal("0"))
    stock_qty: Mapped[Decimal] = mapped_column(Qty, default=Decimal("0"))
    reorder_level: Mapped[Decimal] = mapped_column(Qty, default=Decimal("5"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    version: Mapped[int] = mapped_column(Integer, default=1)

    product: Mapped[Product] = relationship(back_populates="variants")
    __mapper_args__ = {"version_id_col": version}

    @property
    def price(self) -> Decimal:
        return self.price_override if self.price_override is not None else self.product.selling_price


class StockMovement(TimestampMixin, Base):
    __tablename__ = "stock_movements"
    __table_args__ = (
        CheckConstraint(_in("type", MOVEMENT_TYPES), name="type"),
        CheckConstraint("quantity <> 0", name="quantity_nonzero"),
        CheckConstraint("balance_after >= 0", name="balance_non_negative"),
    )
    variant_id: Mapped[int] = mapped_column(ForeignKey("product_variants.id"), index=True)
    type: Mapped[str] = mapped_column(String(16))
    quantity: Mapped[Decimal] = mapped_column(Qty)
    balance_after: Mapped[Decimal] = mapped_column(Qty)
    unit_cost: Mapped[Decimal] = mapped_column(Cost, default=Decimal("0"))
    reason: Mapped[str] = mapped_column(String(200), default="")
    ref_type: Mapped[str | None] = mapped_column(String(20))
    ref_id: Mapped[int | None] = mapped_column(Integer)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))

    variant: Mapped[ProductVariant] = relationship()


class Purchase(TimestampMixin, Base):
    __tablename__ = "purchases"
    number: Mapped[str] = mapped_column(String(20), unique=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), index=True)
    supplier_invoice_no: Mapped[str] = mapped_column(String(50), default="")
    purchase_date: Mapped[date] = mapped_column(Date)
    total: Mapped[Decimal] = mapped_column(Money)
    notes: Mapped[str] = mapped_column(String(300), default="")
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))

    supplier: Mapped[Supplier] = relationship()
    items: Mapped[list["PurchaseItem"]] = relationship(back_populates="purchase", cascade="all, delete-orphan")


class PurchaseItem(Base):
    __tablename__ = "purchase_items"
    __table_args__ = (CheckConstraint("quantity > 0 AND unit_cost >= 0", name="positive"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    purchase_id: Mapped[int] = mapped_column(ForeignKey("purchases.id", ondelete="CASCADE"), index=True)
    variant_id: Mapped[int] = mapped_column(ForeignKey("product_variants.id"), index=True)
    quantity: Mapped[Decimal] = mapped_column(Qty)
    unit_cost: Mapped[Decimal] = mapped_column(Cost)
    line_total: Mapped[Decimal] = mapped_column(Money)

    purchase: Mapped[Purchase] = relationship(back_populates="items")
    variant: Mapped[ProductVariant] = relationship()


class Customer(TimestampMixin, Base):
    __tablename__ = "customers"
    phone: Mapped[str] = mapped_column(String(15), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(120), default="")


class Counter(Base):
    __tablename__ = "counters"
    name: Mapped[str] = mapped_column(String(40), primary_key=True)
    value: Mapped[int] = mapped_column(Integer, default=0)


class Sale(TimestampMixin, Base):
    __tablename__ = "sales"
    __table_args__ = (
        CheckConstraint(_in("status", ("completed", "partially_returned", "returned")), name="status"),
    )
    invoice_no: Mapped[str] = mapped_column(String(20), unique=True)
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id"), index=True)
    cashier_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    subtotal: Mapped[Decimal] = mapped_column(Money)
    discount_total: Mapped[Decimal] = mapped_column(Money)
    taxable_total: Mapped[Decimal] = mapped_column(Money)
    cgst: Mapped[Decimal] = mapped_column(Money)
    sgst: Mapped[Decimal] = mapped_column(Money)
    round_off: Mapped[Decimal] = mapped_column(Money)
    total: Mapped[Decimal] = mapped_column(Money)
    status: Mapped[str] = mapped_column(String(20), default="completed")
    idempotency_key: Mapped[str] = mapped_column(String(64), unique=True)

    customer: Mapped[Customer | None] = relationship()
    cashier: Mapped[User] = relationship()
    items: Mapped[list["SaleItem"]] = relationship(back_populates="sale", cascade="all, delete-orphan")
    payments: Mapped[list["Payment"]] = relationship(
        primaryjoin="Sale.id == Payment.sale_id", cascade="all, delete-orphan"
    )
    returns: Mapped[list["SalesReturn"]] = relationship(back_populates="sale")


class SaleItem(Base):
    __tablename__ = "sale_items"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("discount >= 0", name="discount_non_negative"),
        CheckConstraint("returned_qty >= 0 AND returned_qty <= quantity", name="returned_qty"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sale_id: Mapped[int] = mapped_column(ForeignKey("sales.id", ondelete="CASCADE"), index=True)
    variant_id: Mapped[int] = mapped_column(ForeignKey("product_variants.id"), index=True)
    sku: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(200))
    size: Mapped[str] = mapped_column(String(20))
    color: Mapped[str] = mapped_column(String(40))
    quantity: Mapped[Decimal] = mapped_column(Qty)
    unit_price: Mapped[Decimal] = mapped_column(Money)
    discount: Mapped[Decimal] = mapped_column(Money)
    net_amount: Mapped[Decimal] = mapped_column(Money)
    gst_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    taxable_value: Mapped[Decimal] = mapped_column(Money)
    tax_amount: Mapped[Decimal] = mapped_column(Money)
    unit_cost: Mapped[Decimal] = mapped_column(Cost)
    returned_qty: Mapped[Decimal] = mapped_column(Qty, default=Decimal("0"))

    sale: Mapped[Sale] = relationship(back_populates="items")


class SalesReturn(TimestampMixin, Base):
    __tablename__ = "sales_returns"
    number: Mapped[str] = mapped_column(String(20), unique=True)
    sale_id: Mapped[int] = mapped_column(ForeignKey("sales.id"), index=True)
    reason: Mapped[str] = mapped_column(String(200), default="")
    refund_total: Mapped[Decimal] = mapped_column(Money)
    refund_method: Mapped[str] = mapped_column(String(8))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))

    sale: Mapped[Sale] = relationship(back_populates="returns")
    items: Mapped[list["ReturnItem"]] = relationship(back_populates="sales_return", cascade="all, delete-orphan")


class ReturnItem(Base):
    __tablename__ = "return_items"
    __table_args__ = (CheckConstraint("quantity > 0 AND refund_amount >= 0", name="positive"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    return_id: Mapped[int] = mapped_column(ForeignKey("sales_returns.id", ondelete="CASCADE"), index=True)
    sale_item_id: Mapped[int] = mapped_column(ForeignKey("sale_items.id"), index=True)
    quantity: Mapped[Decimal] = mapped_column(Qty)
    refund_amount: Mapped[Decimal] = mapped_column(Money)
    tax_amount: Mapped[Decimal] = mapped_column(Money)

    sales_return: Mapped[SalesReturn] = relationship(back_populates="items")
    sale_item: Mapped[SaleItem] = relationship()


class Payment(TimestampMixin, Base):
    __tablename__ = "payments"
    __table_args__ = (
        CheckConstraint(_in("method", PAYMENT_METHODS), name="method"),
        CheckConstraint(_in("direction", ("in", "out")), name="direction"),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint(
            "(sale_id IS NOT NULL AND return_id IS NULL) OR (sale_id IS NULL AND return_id IS NOT NULL)",
            name="one_parent",
        ),
    )
    sale_id: Mapped[int | None] = mapped_column(ForeignKey("sales.id", ondelete="CASCADE"), index=True)
    return_id: Mapped[int | None] = mapped_column(ForeignKey("sales_returns.id", ondelete="CASCADE"), index=True)
    method: Mapped[str] = mapped_column(String(10))
    amount: Mapped[Decimal] = mapped_column(Money)
    reference: Mapped[str] = mapped_column(String(60), default="")
    direction: Mapped[str] = mapped_column(String(3), default="in")


class AuditLog(TimestampMixin, Base):
    __tablename__ = "audit_logs"
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    action: Mapped[str] = mapped_column(String(40))
    entity: Mapped[str] = mapped_column(String(40))
    entity_id: Mapped[int | None] = mapped_column(Integer)
    details: Mapped[dict] = mapped_column(JSON, default=dict)

    user: Mapped[User | None] = relationship()


class AIRun(TimestampMixin, Base):
    __tablename__ = "ai_runs"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    question: Mapped[str] = mapped_column(String(500))
    mode: Mapped[str] = mapped_column(String(16))
    agents: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(16))
    response: Mapped[dict] = mapped_column(JSON, default=dict)
    trace: Mapped[list] = mapped_column(JSON, default=list)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(String(500), default="")
