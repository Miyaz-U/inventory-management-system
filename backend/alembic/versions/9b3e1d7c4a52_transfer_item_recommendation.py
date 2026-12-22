"""transfer lines linked to replenishment recommendations

Adds stock_transfer_items.recommendation_id (nullable) for multi-store Phase 3 transfer suggestions: a draft transfer
created from a replenishment recommendation records it, and a partial unique index allows at most one transfer line
per recommendation (duplicate protection, also under concurrent requests). Existing transfer lines get NULL; no other
data changes. Downgrade is refused once a transfer has been created from a recommendation.

Revision ID: 9b3e1d7c4a52
Revises: cb96353ea669
Create Date: 2026-12-22 08:00:00

"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "9b3e1d7c4a52"
down_revision: str | Sequence[str] | None = "cb96353ea669"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "stock_transfer_items"
INDEX = "uq_transfer_item_recommendation"
FK = "fk_stock_transfer_items_recommendation_id_replenishment_recommendations"
WHERE = sa.text("recommendation_id IS NOT NULL")


def upgrade() -> None:
    conn = op.get_bind()
    if "recommendation_id" in {c["name"] for c in sa.inspect(conn).get_columns(TABLE)}:
        return  # repeat-safe
    with op.batch_alter_table(TABLE) as b:
        b.add_column(sa.Column("recommendation_id", sa.Integer(), nullable=True))
        b.create_foreign_key(FK, "replenishment_recommendations", ["recommendation_id"], ["id"])
        b.create_index(INDEX, ["recommendation_id"], unique=True, sqlite_where=WHERE, postgresql_where=WHERE)


def downgrade() -> None:
    conn = op.get_bind()
    if conn.execute(sa.text(f"SELECT COUNT(*) FROM {TABLE} WHERE recommendation_id IS NOT NULL")).scalar():
        raise RuntimeError("Transfers have been created from replenishment recommendations; downgrading would lose "
                           "that link")
    with op.batch_alter_table(TABLE) as b:
        b.drop_index(INDEX)
        b.drop_constraint(FK, type_="foreignkey")
        b.drop_column("recommendation_id")
