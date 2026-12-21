"""stores and stock locations (multi-store Phase 1)

Adds stores, stock locations per store, per-location inventory balances and user-store access, and ties every stock
movement, sale, purchase and purchase order to a stock location (replenishment plans and frozen spike rows to a
store).

Existing data is moved without changing any quantity:
  1. one store MAIN, with the details currently in store_settings (row 1, or defaults);
  2. one location MAIN-STOCK in it, which is both the sales and the receiving location;
  3. one balance per variant, equal to its current stock_qty (zero included);
  4. every existing movement, sale, purchase and order is assigned to MAIN-STOCK, plans and spike rows to MAIN;
  5. every non-admin user gets access to MAIN (administrators may use every store).
A self-check then compares balances with stock_qty and the movement count with the count before the migration and
stops the upgrade if anything differs. Each data step only fills what is missing, so a re-run after a partial failure
does not create a second store, location or balance.

Revision ID: ab176ee48d06
Revises: 71df9dd56d44
Create Date: 2026-12-21 04:46:58.157943

"""
from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa

from alembic import op

revision: str = "ab176ee48d06"
down_revision: str | Sequence[str] | None = "71df9dd56d44"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LOCATION_TABLES = ("stock_movements", "sales", "purchases", "purchase_orders")
STORE_TABLES = ("replenishment_plans", "spike_day_classifications")

stores_t = sa.table(
    "stores", sa.column("id", sa.Integer), sa.column("code", sa.String), sa.column("name", sa.String),
    sa.column("address", sa.String), sa.column("phone", sa.String), sa.column("gstin", sa.String),
    sa.column("upi_id", sa.String), sa.column("state_code", sa.String), sa.column("invoice_prefix", sa.String),
    sa.column("is_active", sa.Boolean), sa.column("created_at", sa.DateTime(timezone=True)),
    sa.column("updated_at", sa.DateTime(timezone=True)))
locations_t = sa.table(
    "stock_locations", sa.column("id", sa.Integer), sa.column("store_id", sa.Integer), sa.column("code", sa.String),
    sa.column("name", sa.String), sa.column("type", sa.String), sa.column("is_active", sa.Boolean),
    sa.column("is_sales_location", sa.Boolean), sa.column("is_receiving_location", sa.Boolean),
    sa.column("created_at", sa.DateTime(timezone=True)), sa.column("updated_at", sa.DateTime(timezone=True)))
balances_t = sa.table(
    "inventory_balances", sa.column("variant_id", sa.Integer), sa.column("location_id", sa.Integer),
    sa.column("quantity", sa.Numeric(12, 3)), sa.column("version", sa.Integer),
    sa.column("updated_at", sa.DateTime(timezone=True)))
access_t = sa.table("user_store_access", sa.column("user_id", sa.Integer), sa.column("store_id", sa.Integer))


def _create_tables() -> None:
    op.create_table(
        "stores",
        sa.Column("code", sa.String(length=20), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("address", sa.String(length=300), nullable=False),
        sa.Column("phone", sa.String(length=20), nullable=False),
        sa.Column("gstin", sa.String(length=15), nullable=False),
        sa.Column("upi_id", sa.String(length=60), nullable=False),
        sa.Column("state_code", sa.String(length=2), nullable=False),
        sa.Column("invoice_prefix", sa.String(length=6), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stores")),
        sa.UniqueConstraint("code", name=op.f("uq_stores_code")),
    )
    with op.batch_alter_table("stores") as b:
        b.create_index(b.f("ix_stores_created_at"), ["created_at"], unique=False)

    op.create_table(
        "stock_locations",
        sa.Column("store_id", sa.Integer(), nullable=False),
        sa.Column("code", sa.String(length=20), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("type", sa.String(length=20), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("is_sales_location", sa.Boolean(), nullable=False),
        sa.Column("is_receiving_location", sa.Boolean(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("type IN ('warehouse', 'retail_floor', 'backroom', 'other')",
                           name=op.f("ck_stock_locations_type")),
        sa.ForeignKeyConstraint(["store_id"], ["stores.id"], name=op.f("fk_stock_locations_store_id_stores")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stock_locations")),
        sa.UniqueConstraint("store_id", "code", name="uq_location_store_code"),
    )
    with op.batch_alter_table("stock_locations") as b:
        b.create_index(b.f("ix_stock_locations_created_at"), ["created_at"], unique=False)
        b.create_index(b.f("ix_stock_locations_store_id"), ["store_id"], unique=False)
        b.create_index("uq_store_receiving_location", ["store_id"], unique=True,
                       sqlite_where=sa.text("is_receiving_location = 1"))
        b.create_index("uq_store_sales_location", ["store_id"], unique=True,
                       sqlite_where=sa.text("is_sales_location = 1"))

    op.create_table(
        "user_store_access",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("store_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["store_id"], ["stores.id"], name=op.f("fk_user_store_access_store_id_stores")),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_user_store_access_user_id_users"),
                                ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id", "store_id", name=op.f("pk_user_store_access")),
    )
    with op.batch_alter_table("user_store_access") as b:
        b.create_index(b.f("ix_user_store_access_store_id"), ["store_id"], unique=False)

    op.create_table(
        "inventory_balances",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("variant_id", sa.Integer(), nullable=False),
        sa.Column("location_id", sa.Integer(), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=12, scale=3), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("quantity >= 0", name=op.f("ck_inventory_balances_quantity_non_negative")),
        sa.ForeignKeyConstraint(["location_id"], ["stock_locations.id"],
                                name=op.f("fk_inventory_balances_location_id_stock_locations")),
        sa.ForeignKeyConstraint(["variant_id"], ["product_variants.id"],
                                name=op.f("fk_inventory_balances_variant_id_product_variants")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inventory_balances")),
        sa.UniqueConstraint("variant_id", "location_id", name="uq_balance_variant_location"),
    )
    with op.batch_alter_table("inventory_balances") as b:
        b.create_index(b.f("ix_inventory_balances_location_id"), ["location_id"], unique=False)
        b.create_index(b.f("ix_inventory_balances_variant_id"), ["variant_id"], unique=False)


def _move_existing_data(conn) -> tuple[int, int]:
    """Steps 1–5 of the docstring. Returns (store id, location id)."""
    now = datetime.now(UTC)
    store_id = conn.scalar(sa.select(stores_t.c.id).order_by(stores_t.c.id).limit(1))
    if store_id is None:
        s = conn.execute(sa.text("SELECT store_name, address, phone, gstin, upi_id, state_code, invoice_prefix "
                                 "FROM store_settings WHERE id = 1")).first()
        conn.execute(stores_t.insert().values(
            code="MAIN", name=s.store_name if s else "My Fashion Store", address=(s.address if s else "") or "",
            phone=(s.phone if s else "") or "", gstin=(s.gstin if s else "") or "",
            upi_id=(s.upi_id if s else "") or "",
            state_code=(s.state_code if s else "") or "", invoice_prefix=(s.invoice_prefix if s else "") or "INV",
            is_active=True, created_at=now, updated_at=now))
        store_id = conn.scalar(sa.select(stores_t.c.id).where(stores_t.c.code == "MAIN"))
    loc_id = conn.scalar(sa.select(locations_t.c.id).where(locations_t.c.store_id == store_id)
                         .order_by(locations_t.c.id).limit(1))
    if loc_id is None:
        conn.execute(locations_t.insert().values(
            store_id=store_id, code="MAIN-STOCK", name="Main stock", type="retail_floor", is_active=True,
            is_sales_location=True, is_receiving_location=True, created_at=now, updated_at=now))
        loc_id = conn.scalar(sa.select(locations_t.c.id).where(locations_t.c.store_id == store_id))
    for vid, q in conn.execute(sa.text(
            "SELECT v.id, v.stock_qty FROM product_variants v WHERE NOT EXISTS (SELECT 1 FROM inventory_balances b "
            "WHERE b.variant_id = v.id AND b.location_id = :loc)"), {"loc": loc_id}).all():
        conn.execute(balances_t.insert().values(variant_id=vid, location_id=loc_id, quantity=q, version=1,
                                                updated_at=now))
    for (uid,) in conn.execute(sa.text(
            "SELECT u.id FROM users u WHERE u.role != 'admin' AND NOT EXISTS (SELECT 1 FROM user_store_access a "
            "WHERE a.user_id = u.id AND a.store_id = :sid)"), {"sid": store_id}).all():
        conn.execute(access_t.insert().values(user_id=uid, store_id=store_id))
    return store_id, loc_id


def _self_check(conn, movements_before: int) -> None:
    problems = []
    mismatched = conn.scalar(sa.text(
        "SELECT COUNT(*) FROM product_variants v WHERE v.stock_qty != (SELECT COALESCE(SUM(b.quantity), 0) "
        "FROM inventory_balances b WHERE b.variant_id = v.id)"))
    if mismatched:
        problems.append(f"{mismatched} variant(s) whose location balances do not add up to stock_qty")
    if (after := conn.scalar(sa.text("SELECT COUNT(*) FROM stock_movements"))) != movements_before:
        problems.append(f"stock movement count changed ({movements_before} -> {after})")
    for t in LOCATION_TABLES:
        if n := conn.scalar(sa.text(f"SELECT COUNT(*) FROM {t} WHERE location_id IS NULL")):
            problems.append(f"{n} row(s) of {t} without a stock location")
    for t in STORE_TABLES:
        if n := conn.scalar(sa.text(f"SELECT COUNT(*) FROM {t} WHERE store_id IS NULL")):
            problems.append(f"{n} row(s) of {t} without a store")
    if problems:
        raise RuntimeError("Store/location migration self-check failed: " + "; ".join(problems))


def upgrade() -> None:
    conn = op.get_bind()
    movements_before = conn.scalar(sa.text("SELECT COUNT(*) FROM stock_movements"))
    _create_tables()
    for t in LOCATION_TABLES:
        with op.batch_alter_table(t) as b:
            b.add_column(sa.Column("location_id", sa.Integer(), nullable=True))
    for t in STORE_TABLES:
        with op.batch_alter_table(t) as b:
            b.add_column(sa.Column("store_id", sa.Integer(), nullable=True))

    store_id, loc_id = _move_existing_data(conn)
    for t in LOCATION_TABLES:
        conn.execute(sa.text(f"UPDATE {t} SET location_id = :loc WHERE location_id IS NULL"), {"loc": loc_id})
    for t in STORE_TABLES:
        conn.execute(sa.text(f"UPDATE {t} SET store_id = :sid WHERE store_id IS NULL"), {"sid": store_id})
    _self_check(conn, movements_before)

    for t in LOCATION_TABLES:
        with op.batch_alter_table(t) as b:
            b.alter_column("location_id", existing_type=sa.Integer(), nullable=False)
            b.create_index(b.f(f"ix_{t}_location_id"), ["location_id"], unique=False)
            b.create_foreign_key(b.f(f"fk_{t}_location_id_stock_locations"), "stock_locations", ["location_id"],
                                 ["id"])
    with op.batch_alter_table("replenishment_plans") as b:
        b.alter_column("store_id", existing_type=sa.Integer(), nullable=False)
        b.drop_constraint("uq_plan_date_fingerprint", type_="unique")
        b.create_index(b.f("ix_replenishment_plans_store_id"), ["store_id"], unique=False)
        b.create_unique_constraint("uq_plan_store_date_fingerprint", ["store_id", "as_of_date", "input_fingerprint"])
        b.create_foreign_key(b.f("fk_replenishment_plans_store_id_stores"), "stores", ["store_id"], ["id"])
    with op.batch_alter_table("spike_day_classifications") as b:
        b.alter_column("store_id", existing_type=sa.Integer(), nullable=False)
        b.drop_constraint("uq_spike_category_day", type_="unique")
        b.create_index(b.f("ix_spike_day_classifications_store_id"), ["store_id"], unique=False)
        b.create_unique_constraint("uq_spike_store_category_day", ["store_id", "category_key", "day"])
        b.create_foreign_key(b.f("fk_spike_day_classifications_store_id_stores"), "stores", ["store_id"], ["id"])


def downgrade() -> None:
    """Back to one store. Refused once a second store or location exists, because location balances would then have
    nowhere to go; stock_qty already holds the totals, so nothing else is lost."""
    conn = op.get_bind()
    if conn.scalar(sa.text("SELECT COUNT(*) FROM stores")) > 1 or \
            conn.scalar(sa.text("SELECT COUNT(*) FROM stock_locations")) > 1:
        raise RuntimeError("Cannot downgrade: more than one store or stock location exists")
    with op.batch_alter_table("spike_day_classifications") as b:
        b.drop_constraint("fk_spike_day_classifications_store_id_stores", type_="foreignkey")
        b.drop_constraint("uq_spike_store_category_day", type_="unique")
        b.drop_index("ix_spike_day_classifications_store_id")
        b.create_unique_constraint("uq_spike_category_day", ["category_key", "day"])
        b.drop_column("store_id")
    with op.batch_alter_table("replenishment_plans") as b:
        b.drop_constraint("fk_replenishment_plans_store_id_stores", type_="foreignkey")
        b.drop_constraint("uq_plan_store_date_fingerprint", type_="unique")
        b.drop_index("ix_replenishment_plans_store_id")
        b.create_unique_constraint("uq_plan_date_fingerprint", ["as_of_date", "input_fingerprint"])
        b.drop_column("store_id")
    for t in LOCATION_TABLES:
        with op.batch_alter_table(t) as b:
            b.drop_constraint(f"fk_{t}_location_id_stock_locations", type_="foreignkey")
            b.drop_index(f"ix_{t}_location_id")
            b.drop_column("location_id")
    op.drop_table("inventory_balances")
    op.drop_table("user_store_access")
    op.drop_table("stock_locations")
    op.drop_table("stores")
