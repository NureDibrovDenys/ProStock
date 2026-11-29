"""LPN container: link to inbound order item and quantity

Кожен LPN-контейнер створюється під час проведення прихідної накладної,
тому зберігає позицію накладної та кількість, яку він покриває, - це
дозволяє надрукувати етикетки саме для цієї поставки.

Revision ID: d1e2f3a4b5c6
Revises: c7d8e9f0a1b2
Create Date: 2026-11-29 17:10:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd1e2f3a4b5c6'
down_revision: Union[str, None] = 'c7d8e9f0a1b2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'lpn_container',
        sa.Column('inbound_order_item_id', sa.BigInteger(), nullable=True),
    )
    op.create_foreign_key(
        'lpn_container_inbound_order_item_id_fkey',
        'lpn_container',
        'inbound_order_item',
        ['inbound_order_item_id'],
        ['inbound_order_item_id'],
        ondelete='SET NULL',
    )
    op.create_index(
        'ix_lpn_container_inbound_order_item_id',
        'lpn_container',
        ['inbound_order_item_id'],
    )
    op.add_column(
        'lpn_container',
        sa.Column('quantity', sa.Numeric(10, 2), nullable=True),
    )


def downgrade() -> None:
    op.drop_column('lpn_container', 'quantity')
    op.drop_index('ix_lpn_container_inbound_order_item_id', table_name='lpn_container')
    op.drop_constraint(
        'lpn_container_inbound_order_item_id_fkey',
        'lpn_container',
        type_='foreignkey',
    )
    op.drop_column('lpn_container', 'inbound_order_item_id')
