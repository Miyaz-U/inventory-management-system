"""upi id and exchange payment method

Revision ID: b64eed23dfca
Revises: 11edda0e4e1e
Create Date: 2026-12-14 09:29:54.459982

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b64eed23dfca'
down_revision: Union[str, Sequence[str], None] = '11edda0e4e1e'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("store_settings") as batch:
        batch.add_column(sa.Column("upi_id", sa.String(length=60), nullable=False, server_default=""))
    with op.batch_alter_table("payments") as batch:
        batch.drop_constraint(op.f("ck_payments_method"), type_="check")
        batch.alter_column("method", existing_type=sa.String(length=8), type_=sa.String(length=10))
        batch.create_check_constraint("method", "method IN ('cash', 'upi', 'card', 'exchange')")


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("payments") as batch:
        batch.drop_constraint(op.f("ck_payments_method"), type_="check")
        batch.alter_column("method", existing_type=sa.String(length=10), type_=sa.String(length=8))
        batch.create_check_constraint("method", "method IN ('cash', 'upi', 'card')")
    with op.batch_alter_table("store_settings") as batch:
        batch.drop_column("upi_id")
