"""purchase order charges

Adds order_charge (the supplier's per-order delivery/handling charge, ₹, ≥ 0) to purchase orders and purchases.
Existing rows get 0, so every stored total stays exactly as it was (total = goods + order_charge). A self-check stops
the upgrade if any total changed. Downgrade is refused once a non-zero charge has been recorded.

Revision ID: cb96353ea669
Revises: fd2544035816
Create Date: 2026-12-21 12:00:00

"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "cb96353ea669"
down_revision: str | Sequence[str] | None = "fd2544035816"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("purchase_orders", "purchases")


def _totals(conn) -> dict:
    return {t: conn.execute(sa.text(f"SELECT COALESCE(SUM(total), 0), COUNT(*) FROM {t}")).one() for t in TABLES}


def upgrade() -> None:
    conn = op.get_bind()
    before = _totals(conn)
    for t in TABLES:
        cols = {c["name"] for c in sa.inspect(conn).get_columns(t)}
        if "order_charge" in cols:
            continue  # repeat-safe
        with op.batch_alter_table(t) as b:
            b.add_column(sa.Column("order_charge", sa.Numeric(12, 2), nullable=False, server_default="0"))
            b.create_check_constraint("order_charge", "order_charge >= 0")
    if _totals(conn) != before:
        raise RuntimeError("purchase order charges: stored totals changed during the upgrade")


def downgrade() -> None:
    conn = op.get_bind()
    for t in TABLES:
        if conn.execute(sa.text(f"SELECT COUNT(*) FROM {t} WHERE order_charge <> 0")).scalar():
            raise RuntimeError(f"Order charges have been recorded on {t}; downgrading would lose them")
    for t in TABLES:
        with op.batch_alter_table(t) as b:
            b.drop_constraint("order_charge", type_="check")
            b.drop_column("order_charge")
