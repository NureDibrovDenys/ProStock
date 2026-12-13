"""add lpn_container_id and indexes to stock_movement

Revision ID: 2b9c56e7deb8
Revises: 54334bcf7a95
Create Date: 2026-12-12 18:09:25.608180

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '2b9c56e7deb8'
down_revision: Union[str, None] = '54334bcf7a95'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('stock_movement', sa.Column('lpn_container_id', sa.BigInteger(), nullable=True))
    op.create_index('idx_stock_movement_created_at', 'stock_movement', [sa.literal_column('created_at DESC')], unique=False)
    op.create_index('idx_stock_movement_product_created', 'stock_movement', ['product_id', sa.literal_column('created_at DESC')], unique=False)
    op.create_index('idx_stock_movement_shelf_created', 'stock_movement', ['shelf_id', sa.literal_column('created_at DESC')], unique=False)
    op.create_index(op.f('ix_stock_movement_lpn_container_id'), 'stock_movement', ['lpn_container_id'], unique=False)
    op.create_foreign_key('stock_movement_lpn_container_id_fkey', 'stock_movement', 'lpn_container', ['lpn_container_id'], ['lpn_container_id'], ondelete='SET NULL',)


def downgrade() -> None:
    op.drop_constraint('stock_movement_lpn_container_id_fkey', 'stock_movement', type_='foreignkey')
    op.drop_index(op.f('ix_stock_movement_lpn_container_id'), table_name='stock_movement')
    op.drop_index('idx_stock_movement_shelf_created', table_name='stock_movement')
    op.drop_index('idx_stock_movement_product_created', table_name='stock_movement')
    op.drop_index('idx_stock_movement_created_at', table_name='stock_movement')
    op.drop_column('stock_movement', 'lpn_container_id')