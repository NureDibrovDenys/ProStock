"""migration

Revision ID: cf42df536699
Revises: 2b9c56e7deb8
Create Date: 2026-12-12 20:25:34.161000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'cf42df536699'
down_revision: Union[str, None] = '2b9c56e7deb8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint('stock_movement_lpn_container_id_fkey', 'stock_movement', type_='foreignkey')
    op.create_foreign_key('stock_movement_lpn_container_id_fkey', 'stock_movement', 'lpn_container', ['lpn_container_id'], ['lpn_container_id'], ondelete='RESTRICT',)


def downgrade() -> None:
    op.drop_constraint('stock_movement_lpn_container_id_fkey', 'stock_movement', type_='foreignkey')
    op.create_foreign_key('stock_movement_lpn_container_id_fkey', 'stock_movement', 'lpn_container', ['lpn_container_id'], ['lpn_container_id'], ondelete='SET NULL',)