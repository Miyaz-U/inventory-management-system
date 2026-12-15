"""purchase orders: close short (R1 follow-up)

Adds the closed_short status, who/when closed the order, and per-line short_closed_qty (the undelivered remainder
written off, so it never counts as incoming stock). The received-quantity check now also bounds the closed part.

Revision ID: 71df9dd56d44
Revises: c12437583bba
Create Date: 2026-12-15 06:40:36.870385

"""
from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = '71df9dd56d44'
down_revision: Union[str, Sequence[str], None] = 'c12437583bba'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OLD_STATUSES = "'draft', 'pending', 'approved', 'rejected', 'partially_received', 'received', 'cancelled'"
NEW_STATUSES = OLD_STATUSES + ", 'closed_short'"


def upgrade() -> None:
    with op.batch_alter_table('purchase_order_items', schema=None) as batch_op:
        batch_op.add_column(sa.Column('short_closed_qty', sa.Numeric(precision=12, scale=3), server_default='0',
                                      nullable=False))
        batch_op.drop_constraint('received_le_ordered', type_='check')
        batch_op.create_check_constraint(
            'received_le_ordered',
            'received_qty >= 0 AND short_closed_qty >= 0 AND received_qty + short_closed_qty <= quantity')

    with op.batch_alter_table('purchase_orders', schema=None) as batch_op:
        batch_op.add_column(sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('closed_by', sa.Integer(), nullable=True))
        batch_op.create_foreign_key(batch_op.f('fk_purchase_orders_closed_by_users'), 'users', ['closed_by'], ['id'])
        batch_op.drop_constraint('status', type_='check')
        batch_op.create_check_constraint('status', f'status IN ({NEW_STATUSES})')


def downgrade() -> None:
    # Refuse rather than silently turn closed-short orders back into open ones (their remainder would count as
    # incoming again).
    n = op.get_bind().execute(sa.text("SELECT count(*) FROM purchase_orders WHERE status = 'closed_short'")).scalar()
    if n:
        raise RuntimeError(f"{n} purchase order(s) are closed short; downgrade would lose that state")
    with op.batch_alter_table('purchase_orders', schema=None) as batch_op:
        batch_op.drop_constraint('status', type_='check')
        batch_op.create_check_constraint('status', f'status IN ({OLD_STATUSES})')
        batch_op.drop_constraint(batch_op.f('fk_purchase_orders_closed_by_users'), type_='foreignkey')
        batch_op.drop_column('closed_by')
        batch_op.drop_column('closed_at')

    with op.batch_alter_table('purchase_order_items', schema=None) as batch_op:
        batch_op.drop_constraint('received_le_ordered', type_='check')
        batch_op.create_check_constraint('received_le_ordered', 'received_qty >= 0 AND received_qty <= quantity')
        batch_op.drop_column('short_closed_qty')
