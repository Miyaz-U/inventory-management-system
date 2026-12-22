"""All SQLAlchemy models (fashion retail: stores, each with one or more stock locations)."""

from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import text

from app.core.db import Base

Money = Numeric(12, 2)
Cost = Numeric(12, 4)
Qty = Numeric(12, 3)

ROLES = ("admin", "manager", "cashier")
UNITS = ("pcs", "pair", "set", "m")
GENDERS = ("men", "women", "unisex", "boys", "girls")
MOVEMENT_TYPES = ("stock_in", "purchase", "sale", "return", "stock_out", "adjustment", "transfer_out", "transfer_in",
                  "transit_loss")
PAYMENT_METHODS = ("cash", "upi", "card", "exchange")  # exchange = credit from a returned item
PO_STATUSES = ("draft", "pending", "approved", "rejected", "partially_received", "received", "cancelled",
               "closed_short")
FESTIVAL_TYPES = ("festival", "season", "promotion", "other")
LEAD_TIME_SOURCES = ("supplier", "default", "manual")
RECOMMENDATION_STATUSES = ("open", "approved", "dismissed", "ordered")
MOQ_DECISIONS = ("pending", "accepted", "declined")
LOCATION_TYPES = ("warehouse", "retail_floor", "backroom", "other", "transit")  # transit: system, one per store
TRANSFER_STATUSES = ("draft", "submitted", "approved", "rejected", "dispatched", "partially_received", "received",
                     "cancelled", "closed_short")
SPIKE_CLASSES = ("calendar", "normal", "isolated_spike", "confirmed_change", "skipped")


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

    store_access: Mapped[list["UserStoreAccess"]] = relationship(cascade="all, delete-orphan",
                                                                 order_by="UserStoreAccess.store_id")

    @property
    def store_ids(self) -> list[int]:
        """Stores assigned to this user (administrators have none and may use every store)."""
        return [a.store_id for a in self.store_access]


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
    # Replenishment (R1): Indian state for regional festivals; planning values (None = defaults);
    # marker written by the demo seed so simulated data is never mistaken for real history.
    state_code: Mapped[str] = mapped_column(String(2), default="", server_default="")
    replenishment_config: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    demo_data_info: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class Store(TimestampMixin, Base):
    """A shop. Its details (name, address, GSTIN, UPI ID, state, invoice prefix) are per store; business-wide rules
    stay in StoreSettings."""
    __tablename__ = "stores"
    code: Mapped[str] = mapped_column(String(20), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    address: Mapped[str] = mapped_column(String(300), default="")
    phone: Mapped[str] = mapped_column(String(20), default="")
    gstin: Mapped[str] = mapped_column(String(15), default="")
    upi_id: Mapped[str] = mapped_column(String(60), default="")
    state_code: Mapped[str] = mapped_column(String(2), default="")
    invoice_prefix: Mapped[str] = mapped_column(String(6), default="INV")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    locations: Mapped[list["StockLocation"]] = relationship(back_populates="store", order_by="StockLocation.id")


class StockLocation(TimestampMixin, Base):
    """A place inside a store where stock is kept. At most one sales location (the tills sell from it) and one
    receiving location (deliveries arrive there unless another is chosen) per store."""
    __tablename__ = "stock_locations"
    __table_args__ = (
        UniqueConstraint("store_id", "code", name="uq_location_store_code"),
        CheckConstraint(_in("type", LOCATION_TYPES), name="type"),
        Index("uq_store_sales_location", "store_id", unique=True, sqlite_where=text("is_sales_location = 1")),
        Index("uq_store_receiving_location", "store_id", unique=True,
              sqlite_where=text("is_receiving_location = 1")),
        Index("uq_store_transit_location", "store_id", unique=True, sqlite_where=text("type = 'transit'")),
    )
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id"), index=True)
    code: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(120))
    type: Mapped[str] = mapped_column(String(20), default="retail_floor")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_sales_location: Mapped[bool] = mapped_column(Boolean, default=False)
    is_receiving_location: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    store: Mapped[Store] = relationship(back_populates="locations")

    @property
    def is_system(self) -> bool:
        """The store's In-transit location: holds stock dispatched to this store and not yet received. It is never
        sold from, received into, counted or edited by hand; only stock transfers move stock in and out of it."""
        return self.type == "transit"


class UserStoreAccess(Base):
    """Stores a manager or cashier may work in. Administrators can access every store without rows here."""
    __tablename__ = "user_store_access"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id"), primary_key=True, index=True)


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
    __table_args__ = (
        CheckConstraint("lead_time_days IS NULL OR (lead_time_days >= 0 AND lead_time_days <= 365)",
                        name="lead_time"),
        CheckConstraint("order_charge IS NULL OR order_charge >= 0", name="order_charge"),
    )
    name: Mapped[str] = mapped_column(String(150), unique=True)
    phone: Mapped[str] = mapped_column(String(20), default="")
    email: Mapped[str] = mapped_column(String(120), default="")
    gstin: Mapped[str] = mapped_column(String(15), default="")
    address: Mapped[str] = mapped_column(String(300), default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    lead_time_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    order_charge: Mapped[Decimal | None] = mapped_column(Money, nullable=True)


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
    location_id: Mapped[int] = mapped_column(ForeignKey("stock_locations.id"), index=True)
    type: Mapped[str] = mapped_column(String(16))
    quantity: Mapped[Decimal] = mapped_column(Qty)
    balance_after: Mapped[Decimal] = mapped_column(Qty)
    unit_cost: Mapped[Decimal] = mapped_column(Cost, default=Decimal("0"))
    reason: Mapped[str] = mapped_column(String(200), default="")
    ref_type: Mapped[str | None] = mapped_column(String(20))
    ref_id: Mapped[int | None] = mapped_column(Integer)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))

    variant: Mapped[ProductVariant] = relationship()
    location: Mapped[StockLocation] = relationship()


class InventoryBalance(Base):
    """Stock of one variant at one location. ProductVariant.stock_qty is the total over all locations; both are
    changed only by inventory.apply_movement, in the same transaction."""
    __tablename__ = "inventory_balances"
    __table_args__ = (
        UniqueConstraint("variant_id", "location_id", name="uq_balance_variant_location"),
        CheckConstraint("quantity >= 0", name="quantity_non_negative"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    variant_id: Mapped[int] = mapped_column(ForeignKey("product_variants.id"), index=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("stock_locations.id"), index=True)
    quantity: Mapped[Decimal] = mapped_column(Qty, default=Decimal("0"))
    version: Mapped[int] = mapped_column(Integer, default=1)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    variant: Mapped[ProductVariant] = relationship()
    location: Mapped[StockLocation] = relationship()
    __mapper_args__ = {"version_id_col": version}


class Purchase(TimestampMixin, Base):
    __tablename__ = "purchases"
    __table_args__ = (CheckConstraint("order_charge >= 0", name="order_charge"),)
    number: Mapped[str] = mapped_column(String(20), unique=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), index=True)
    supplier_invoice_no: Mapped[str] = mapped_column(String(50), default="")
    purchase_date: Mapped[date] = mapped_column(Date)
    # Supplier's per-order charge (delivery/handling) on this delivery; total = goods + order_charge. It is not
    # added to the stock's average cost.
    order_charge: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"), server_default="0")
    total: Mapped[Decimal] = mapped_column(Money)
    notes: Mapped[str] = mapped_column(String(300), default="")
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    purchase_order_id: Mapped[int | None] = mapped_column(ForeignKey("purchase_orders.id"), index=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("stock_locations.id"), index=True)  # where goods arrived

    supplier: Mapped[Supplier] = relationship()
    location: Mapped[StockLocation] = relationship()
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
    location_id: Mapped[int] = mapped_column(ForeignKey("stock_locations.id"), index=True)  # where goods left from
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
    location: Mapped[StockLocation] = relationship()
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


# ---------- Stock replenishment (R1 foundation) ----------
# Versioned records: an edit never changes a row; it saves a new version (same lineage_id) and stamps the old
# one superseded_at, so any past date can be reconstructed exactly (point-in-time rule, ARCHITECTURE §7).


class SupplierPrice(TimestampMixin, Base):
    __tablename__ = "supplier_prices"
    __table_args__ = (
        CheckConstraint("(product_id IS NULL) <> (variant_id IS NULL)", name="one_target"),
        CheckConstraint("unit_price >= 0", name="unit_price"),
        CheckConstraint("min_order_qty > 0 AND pack_size > 0", name="quantities"),
        CheckConstraint("valid_until IS NULL OR valid_until >= valid_from", name="validity"),
    )
    lineage_id: Mapped[int | None] = mapped_column(Integer, index=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), index=True)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"), index=True)
    variant_id: Mapped[int | None] = mapped_column(ForeignKey("product_variants.id"), index=True)
    unit_price: Mapped[Decimal] = mapped_column(Cost)  # excluding GST
    min_order_qty: Mapped[Decimal] = mapped_column(Qty, default=Decimal("1"))
    pack_size: Mapped[Decimal] = mapped_column(Qty, default=Decimal("1"))
    valid_from: Mapped[date] = mapped_column(Date)
    valid_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    note: Mapped[str] = mapped_column(String(200), default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    recorded_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))

    supplier: Mapped[Supplier] = relationship()
    product: Mapped[Product | None] = relationship()  # read-only convenience for display labels
    variant: Mapped[ProductVariant | None] = relationship()


class FestivalEvent(TimestampMixin, Base):
    __tablename__ = "festival_events"
    __table_args__ = (
        CheckConstraint(_in("type", FESTIVAL_TYPES), name="type"),
        CheckConstraint("end_date >= start_date", name="dates"),
        CheckConstraint("prep_days >= 0", name="prep_days"),
    )
    lineage_id: Mapped[int | None] = mapped_column(Integer, index=True)
    name: Mapped[str] = mapped_column(String(100))
    type: Mapped[str] = mapped_column(String(10), default="festival")
    start_date: Mapped[date] = mapped_column(Date, index=True)  # when the occurrence happens
    end_date: Mapped[date] = mapped_column(Date)
    states: Mapped[list] = mapped_column(JSON, default=list)  # empty = all India
    category_ids: Mapped[list] = mapped_column(JSON, default=list)  # empty = all categories
    expected_change_pct: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    prep_days: Mapped[int] = mapped_column(Integer, default=0)
    notes: Mapped[str] = mapped_column(String(300), default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_simulated: Mapped[bool] = mapped_column(Boolean, default=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    recorded_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


class PurchaseOrder(TimestampMixin, Base):
    __tablename__ = "purchase_orders"
    __table_args__ = (
        CheckConstraint(_in("status", PO_STATUSES), name="status"),
        CheckConstraint(f"expected_date_source IS NULL OR {_in('expected_date_source', LEAD_TIME_SOURCES)}",
                        name="expected_date_source"),
        CheckConstraint("order_charge >= 0", name="order_charge"),
    )
    number: Mapped[str] = mapped_column(String(20), unique=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), index=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("stock_locations.id"), index=True)  # delivery location
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    expected_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    expected_date_source: Mapped[str | None] = mapped_column(String(10), nullable=True)
    notes: Mapped[str] = mapped_column(String(300), default="")
    # One charge per order (delivery/handling), billed with the first delivery; total = goods + order_charge.
    order_charge: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"), server_default="0")
    total: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    submitted_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rejected_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # closed short
    closed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    status_reason: Mapped[str] = mapped_column(String(300), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    version: Mapped[int] = mapped_column(Integer, default=1)

    supplier: Mapped[Supplier] = relationship()
    location: Mapped[StockLocation] = relationship()
    items: Mapped[list["PurchaseOrderItem"]] = relationship(
        back_populates="purchase_order", cascade="all, delete-orphan", order_by="PurchaseOrderItem.id")
    receipts: Mapped[list["PurchaseOrderReceipt"]] = relationship(
        back_populates="purchase_order", order_by="PurchaseOrderReceipt.id")
    __mapper_args__ = {"version_id_col": version}


class PurchaseOrderItem(Base):
    __tablename__ = "purchase_order_items"
    __table_args__ = (
        UniqueConstraint("purchase_order_id", "variant_id", name="uq_po_item_variant"),
        CheckConstraint("quantity > 0 AND unit_cost >= 0", name="positive"),
        CheckConstraint("received_qty >= 0 AND short_closed_qty >= 0 AND received_qty + short_closed_qty <= quantity",
                        name="received_le_ordered"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    purchase_order_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id", ondelete="CASCADE"), index=True)
    variant_id: Mapped[int] = mapped_column(ForeignKey("product_variants.id"), index=True)
    quantity: Mapped[Decimal] = mapped_column(Qty)
    unit_cost: Mapped[Decimal] = mapped_column(Cost)
    received_qty: Mapped[Decimal] = mapped_column(Qty, default=Decimal("0"))
    # Undelivered quantity written off by "close short": permanently unfulfilled, never incoming again.
    short_closed_qty: Mapped[Decimal] = mapped_column(Qty, default=Decimal("0"), server_default="0")
    recommendation_id: Mapped[int | None] = mapped_column(ForeignKey("replenishment_recommendations.id"),
                                                          index=True)

    purchase_order: Mapped[PurchaseOrder] = relationship(back_populates="items")
    variant: Mapped[ProductVariant] = relationship()

    @property
    def remaining_qty(self) -> Decimal:
        return Decimal(self.quantity) - Decimal(self.received_qty) - Decimal(self.short_closed_qty or 0)


class PurchaseOrderReceipt(TimestampMixin, Base):
    __tablename__ = "purchase_order_receipts"
    __table_args__ = (UniqueConstraint("purchase_order_id", "delivery_reference", name="uq_po_delivery_reference"),)
    purchase_order_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id"), index=True)
    delivery_reference: Mapped[str] = mapped_column(String(50))  # normalised: trimmed, upper case
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    request: Mapped[dict] = mapped_column(JSON, default=dict)  # canonical request, to explain conflicts
    purchase_id: Mapped[int | None] = mapped_column(ForeignKey("purchases.id"), unique=True)
    received_date: Mapped[date] = mapped_column(Date)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))

    purchase_order: Mapped[PurchaseOrder] = relationship(back_populates="receipts")
    purchase: Mapped[Purchase | None] = relationship()


class StockTransfer(TimestampMixin, Base):
    """Stock sent from one store to another (multi-store Phase 2). Moves between locations of one store are immediate
    and need no transfer record. Dispatch moves the stock from the source location into the destination store's
    In-transit location; each receipt moves it from there to the destination location."""
    __tablename__ = "stock_transfers"
    __table_args__ = (
        CheckConstraint(_in("status", TRANSFER_STATUSES), name="status"),
        CheckConstraint("from_location_id <> to_location_id", name="different_locations"),
    )
    number: Mapped[str] = mapped_column(String(20), unique=True)
    from_location_id: Mapped[int] = mapped_column(ForeignKey("stock_locations.id"), index=True)
    to_location_id: Mapped[int] = mapped_column(ForeignKey("stock_locations.id"), index=True)
    transit_location_id: Mapped[int] = mapped_column(ForeignKey("stock_locations.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    notes: Mapped[str] = mapped_column(String(300), default="")
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    submitted_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rejected_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    dispatched_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # received in full or closed short
    closed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    status_reason: Mapped[str] = mapped_column(String(300), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    version: Mapped[int] = mapped_column(Integer, default=1)

    from_location: Mapped[StockLocation] = relationship(foreign_keys=[from_location_id])
    to_location: Mapped[StockLocation] = relationship(foreign_keys=[to_location_id])
    transit_location: Mapped[StockLocation] = relationship(foreign_keys=[transit_location_id])
    items: Mapped[list["StockTransferItem"]] = relationship(
        back_populates="transfer", cascade="all, delete-orphan", order_by="StockTransferItem.id")
    receipts: Mapped[list["StockTransferReceipt"]] = relationship(
        back_populates="transfer", order_by="StockTransferReceipt.id")
    __mapper_args__ = {"version_id_col": version}


class StockTransferItem(Base):
    __tablename__ = "stock_transfer_items"
    __table_args__ = (
        UniqueConstraint("transfer_id", "variant_id", name="uq_transfer_item_variant"),
        CheckConstraint("quantity > 0", name="positive"),
        CheckConstraint("dispatched_qty >= 0 AND dispatched_qty <= quantity", name="dispatched_le_requested"),
        CheckConstraint("received_qty >= 0 AND lost_qty >= 0 AND received_qty + lost_qty <= dispatched_qty",
                        name="received_le_dispatched"),
        Index("uq_transfer_item_recommendation", "recommendation_id", unique=True,
              sqlite_where=text("recommendation_id IS NOT NULL"),
              postgresql_where=text("recommendation_id IS NOT NULL")),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    transfer_id: Mapped[int] = mapped_column(ForeignKey("stock_transfers.id", ondelete="CASCADE"), index=True)
    variant_id: Mapped[int] = mapped_column(ForeignKey("product_variants.id"), index=True)
    quantity: Mapped[Decimal] = mapped_column(Qty)  # requested
    dispatched_qty: Mapped[Decimal] = mapped_column(Qty, default=Decimal("0"))
    received_qty: Mapped[Decimal] = mapped_column(Qty, default=Decimal("0"))
    # Dispatched but never received, written off by "close short" (a transit_loss movement).
    lost_qty: Mapped[Decimal] = mapped_column(Qty, default=Decimal("0"))
    # The replenishment recommendation this line was created from (multi-store Phase 3), if any. At most one
    # transfer line per recommendation, so repeating "create draft transfer" cannot duplicate it.
    recommendation_id: Mapped[int | None] = mapped_column(
        ForeignKey("replenishment_recommendations.id"), nullable=True)

    transfer: Mapped[StockTransfer] = relationship(back_populates="items")
    variant: Mapped[ProductVariant] = relationship()

    @property
    def in_transit_qty(self) -> Decimal:
        return Decimal(self.dispatched_qty) - Decimal(self.received_qty) - Decimal(self.lost_qty)


class StockTransferReceipt(TimestampMixin, Base):
    __tablename__ = "stock_transfer_receipts"
    __table_args__ = (UniqueConstraint("transfer_id", "delivery_reference", name="uq_transfer_delivery_reference"),)
    transfer_id: Mapped[int] = mapped_column(ForeignKey("stock_transfers.id"), index=True)
    delivery_reference: Mapped[str] = mapped_column(String(50))  # normalised: trimmed, upper case
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    request: Mapped[dict] = mapped_column(JSON, default=dict)
    received_date: Mapped[date] = mapped_column(Date)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))

    transfer: Mapped[StockTransfer] = relationship(back_populates="receipts")


class SpikeDayClassification(Base):
    """One frozen row per category-day (filled in R2): depends only on that day and earlier days."""
    __tablename__ = "spike_day_classifications"
    __table_args__ = (
        UniqueConstraint("store_id", "category_key", "day", name="uq_spike_store_category_day"),
        CheckConstraint(_in("classification", SPIKE_CLASSES), name="classification"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id"), index=True)
    category_key: Mapped[int] = mapped_column(Integer)  # category id, 0 = uncategorised
    day: Mapped[date] = mapped_column(Date, index=True)
    gross_units: Mapped[Decimal] = mapped_column(Qty)
    cap_level: Mapped[Decimal | None] = mapped_column(Qty, nullable=True)
    exceeded: Mapped[bool] = mapped_column(Boolean, default=False)
    exceed_count: Mapped[int] = mapped_column(Integer, default=0)
    classification: Mapped[str] = mapped_column(String(20))
    adjusted_units: Mapped[Decimal] = mapped_column(Qty)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ReplenishmentPlan(TimestampMixin, Base):
    __tablename__ = "replenishment_plans"
    __table_args__ = (UniqueConstraint("store_id", "as_of_date", "input_fingerprint",
                                       name="uq_plan_store_date_fingerprint"),)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id"), index=True)
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    as_of_date: Mapped[date] = mapped_column(Date, index=True)
    input_fingerprint: Mapped[str] = mapped_column(String(64))
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    summary: Mapped[dict] = mapped_column(JSON, default=dict)
    backtest: Mapped[dict] = mapped_column(JSON, default=dict)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))

    store: Mapped[Store] = relationship()
    recommendations: Mapped[list["ReplenishmentRecommendation"]] = relationship(
        back_populates="plan", cascade="all, delete-orphan", order_by="ReplenishmentRecommendation.id")


class ReplenishmentRecommendation(TimestampMixin, Base):
    __tablename__ = "replenishment_recommendations"
    __table_args__ = (
        UniqueConstraint("plan_id", "variant_id", name="uq_recommendation_plan_variant"),
        CheckConstraint(_in("status", RECOMMENDATION_STATUSES), name="status"),
        CheckConstraint(f"moq_decision IS NULL OR {_in('moq_decision', MOQ_DECISIONS)}", name="moq_decision"),
        CheckConstraint(f"lead_time_source IS NULL OR {_in('lead_time_source', LEAD_TIME_SOURCES)}",
                        name="lead_time_source"),
        CheckConstraint("recommended_qty >= 0", name="qty"),
    )
    plan_id: Mapped[int] = mapped_column(ForeignKey("replenishment_plans.id", ondelete="CASCADE"), index=True)
    variant_id: Mapped[int] = mapped_column(ForeignKey("product_variants.id"), index=True)
    status: Mapped[str] = mapped_column(String(10), default="open")
    priority: Mapped[str] = mapped_column(String(10), default="low")
    recommended_qty: Mapped[Decimal] = mapped_column(Qty, default=Decimal("0"))
    supplier_id: Mapped[int | None] = mapped_column(ForeignKey("suppliers.id"))
    # Snapshot of the supplier settings used, so past recommendations stay reproducible (§14.3)
    lead_time_days: Mapped[int | None] = mapped_column(Integer)
    lead_time_source: Mapped[str | None] = mapped_column(String(10))
    order_charge: Mapped[Decimal | None] = mapped_column(Money)
    moq_decision: Mapped[str | None] = mapped_column(String(10))
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str] = mapped_column(String(300), default="")
    data: Mapped[dict] = mapped_column(JSON, default=dict)  # figures, evidence, supplier comparison

    plan: Mapped[ReplenishmentPlan] = relationship(back_populates="recommendations")
