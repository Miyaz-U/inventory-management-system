"""stock transfers (multi-store Phase 2)

Adds stock transfers between stores (with items and receipts), the movement types transfer_out, transfer_in and
transit_loss, and the location type transit. Every store gets one In-transit location (code TRANSIT, or TRANSIT-SYS
when a location already uses that code), which holds stock dispatched to the store and not yet received.

No existing quantity, balance or movement changes: the new locations start empty. A self-check stops the upgrade if a
store ends up without exactly one In-transit location or the movement count changed. Re-running only fills what is
missing. Downgrade is refused once any transfer exists or an In-transit location has ever held stock.

Revision ID: fd2544035816
Revises: ab176ee48d06
Create Date: 2026-12-21 07:32:52.522520

"""
from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa

from alembic import op

revision: str = "fd2544035816"
down_revision: str | Sequence[str] | None = "ab176ee48d06"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_MOVEMENTS = ("stock_in", "purchase", "sale", "return", "stock_out", "adjustment")
NEW_MOVEMENTS = (*OLD_MOVEMENTS, "transfer_out", "transfer_in", "transit_loss")
OLD_LOCATIONS = ("warehouse", "retail_floor", "backroom", "other")
NEW_LOCATIONS = (*OLD_LOCATIONS, "transit")
STATUSES = ("draft", "submitted", "approved", "rejected", "dispatched", "partially_received", "received", "cancelled",
            "closed_short")

locations_t = sa.table(
    "stock_locations", sa.column("id", sa.Integer), sa.column("store_id", sa.Integer), sa.column("code", sa.String),
    sa.column("name", sa.String), sa.column("type", sa.String), sa.column("is_active", sa.Boolean),
    sa.column("is_sales_location", sa.Boolean), sa.column("is_receiving_location", sa.Boolean),
    sa.column("created_at", sa.DateTime(timezone=True)), sa.column("updated_at", sa.DateTime(timezone=True)))


def _in(col: str, values: tuple[str, ...]) -> str:
    return f"{col} IN ({', '.join(repr(v) for v in values)})"


def _types(movements: tuple[str, ...], locations: tuple[str, ...]) -> None:
    with op.batch_alter_table("stock_movements") as b:
        b.drop_constraint(op.f("ck_stock_movements_type"), type_="check")
        b.create_check_constraint("type", _in("type", movements))
    with op.batch_alter_table("stock_locations") as b:
        b.drop_constraint(op.f("ck_stock_locations_type"), type_="check")
        b.create_check_constraint("type", _in("type", locations))


def _create_tables() -> None:
    op.create_table(
        "stock_transfers",
        sa.Column("number", sa.String(length=20), nullable=False),
        sa.Column("from_location_id", sa.Integer(), nullable=False),
        sa.Column("to_location_id", sa.Integer(), nullable=False),
        sa.Column("transit_location_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("notes", sa.String(length=300), nullable=False),
        sa.Column("created_by", sa.Integer(), nullable=False),
        *[c for k in ("submitted", "approved", "rejected", "cancelled", "dispatched", "closed")
          for c in (sa.Column(f"{k}_at", sa.DateTime(timezone=True), nullable=True),
                    sa.Column(f"{k}_by", sa.Integer(), nullable=True))],
        sa.Column("status_reason", sa.String(length=300), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(_in("status", STATUSES), name=op.f("ck_stock_transfers_status")),
        sa.CheckConstraint("from_location_id <> to_location_id",
                           name=op.f("ck_stock_transfers_different_locations")),
        *[sa.ForeignKeyConstraint([f"{k}_location_id"], ["stock_locations.id"],
                                  name=op.f(f"fk_stock_transfers_{k}_location_id_stock_locations"))
          for k in ("from", "to", "transit")],
        *[sa.ForeignKeyConstraint([f"{k}_by"], ["users.id"], name=op.f(f"fk_stock_transfers_{k}_by_users"))
          for k in ("created", "submitted", "approved", "rejected", "cancelled", "dispatched", "closed")],
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stock_transfers")),
        sa.UniqueConstraint("number", name=op.f("uq_stock_transfers_number")),
    )
    with op.batch_alter_table("stock_transfers") as b:
        for c in ("from_location_id", "to_location_id", "transit_location_id", "status", "dispatched_at",
                  "created_at"):
            b.create_index(b.f(f"ix_stock_transfers_{c}"), [c], unique=False)
    op.create_table(
        "stock_transfer_items",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("transfer_id", sa.Integer(), nullable=False),
        sa.Column("variant_id", sa.Integer(), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=12, scale=3), nullable=False),
        sa.Column("dispatched_qty", sa.Numeric(precision=12, scale=3), nullable=False),
        sa.Column("received_qty", sa.Numeric(precision=12, scale=3), nullable=False),
        sa.Column("lost_qty", sa.Numeric(precision=12, scale=3), nullable=False),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_stock_transfer_items_positive")),
        sa.CheckConstraint("dispatched_qty >= 0 AND dispatched_qty <= quantity",
                           name=op.f("ck_stock_transfer_items_dispatched_le_requested")),
        sa.CheckConstraint("received_qty >= 0 AND lost_qty >= 0 AND received_qty + lost_qty <= dispatched_qty",
                           name=op.f("ck_stock_transfer_items_received_le_dispatched")),
        sa.ForeignKeyConstraint(["transfer_id"], ["stock_transfers.id"], ondelete="CASCADE",
                                name=op.f("fk_stock_transfer_items_transfer_id_stock_transfers")),
        sa.ForeignKeyConstraint(["variant_id"], ["product_variants.id"],
                                name=op.f("fk_stock_transfer_items_variant_id_product_variants")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stock_transfer_items")),
        sa.UniqueConstraint("transfer_id", "variant_id", name="uq_transfer_item_variant"),
    )
    with op.batch_alter_table("stock_transfer_items") as b:
        for c in ("transfer_id", "variant_id"):
            b.create_index(b.f(f"ix_stock_transfer_items_{c}"), [c], unique=False)
    op.create_table(
        "stock_transfer_receipts",
        sa.Column("transfer_id", sa.Integer(), nullable=False),
        sa.Column("delivery_reference", sa.String(length=50), nullable=False),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("request", sa.JSON(), nullable=False),
        sa.Column("received_date", sa.Date(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["transfer_id"], ["stock_transfers.id"],
                                name=op.f("fk_stock_transfer_receipts_transfer_id_stock_transfers")),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_stock_transfer_receipts_user_id_users")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stock_transfer_receipts")),
        sa.UniqueConstraint("transfer_id", "delivery_reference", name="uq_transfer_delivery_reference"),
    )
    with op.batch_alter_table("stock_transfer_receipts") as b:
        for c in ("transfer_id", "created_at"):
            b.create_index(b.f(f"ix_stock_transfer_receipts_{c}"), [c], unique=False)


def _add_transit_locations(conn) -> None:
    now = datetime.now(UTC)
    for (store_id,) in conn.execute(sa.text(
            "SELECT s.id FROM stores s WHERE NOT EXISTS (SELECT 1 FROM stock_locations l "
            "WHERE l.store_id = s.id AND l.type = 'transit') ORDER BY s.id")).all():
        taken = {c.upper() for (c,) in conn.execute(
            sa.text("SELECT code FROM stock_locations WHERE store_id = :s"), {"s": store_id}).all()}
        code = next(c for c in ("TRANSIT", "TRANSIT-SYS", "TRANSIT-SYS-2", "TRANSIT-SYS-3") if c not in taken)
        conn.execute(locations_t.insert().values(
            store_id=store_id, code=code, name="In transit", type="transit", is_active=True, is_sales_location=False,
            is_receiving_location=False, created_at=now, updated_at=now))


def _self_check(conn, movements_before: int) -> None:
    problems = []
    if n := conn.scalar(sa.text(
            "SELECT COUNT(*) FROM stores s WHERE (SELECT COUNT(*) FROM stock_locations l "
            "WHERE l.store_id = s.id AND l.type = 'transit') != 1")):
        problems.append(f"{n} store(s) without exactly one In-transit location")
    if (after := conn.scalar(sa.text("SELECT COUNT(*) FROM stock_movements"))) != movements_before:
        problems.append(f"stock movement count changed ({movements_before} -> {after})")
    if problems:
        raise RuntimeError("Stock transfer migration self-check failed: " + "; ".join(problems))


def upgrade() -> None:
    conn = op.get_bind()
    movements_before = conn.scalar(sa.text("SELECT COUNT(*) FROM stock_movements"))
    _types(NEW_MOVEMENTS, NEW_LOCATIONS)
    with op.batch_alter_table("stock_locations") as b:
        b.create_index("uq_store_transit_location", ["store_id"], unique=True,
                       sqlite_where=sa.text("type = 'transit'"))
    _create_tables()
    _add_transit_locations(conn)
    _self_check(conn, movements_before)


def downgrade() -> None:
    conn = op.get_bind()
    used = conn.scalar(sa.text("SELECT COUNT(*) FROM stock_transfers")) or conn.scalar(sa.text(
        "SELECT COUNT(*) FROM stock_movements m JOIN stock_locations l ON l.id = m.location_id "
        "WHERE l.type = 'transit' OR m.type IN ('transfer_out', 'transfer_in', 'transit_loss')"))
    if used:
        raise RuntimeError("Stock transfers have been used; downgrading would lose transfer history and in-transit "
                           "stock. Restore a backup taken before the upgrade instead.")
    conn.execute(sa.text("DELETE FROM inventory_balances WHERE location_id IN "
                         "(SELECT id FROM stock_locations WHERE type = 'transit')"))
    conn.execute(sa.text("DELETE FROM stock_locations WHERE type = 'transit'"))
    op.drop_table("stock_transfer_receipts")
    op.drop_table("stock_transfer_items")
    op.drop_table("stock_transfers")
    with op.batch_alter_table("stock_locations") as b:
        b.drop_index("uq_store_transit_location")
    _types(OLD_MOVEMENTS, OLD_LOCATIONS)
