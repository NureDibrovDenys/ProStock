"""update StockMovement table. Change field shelf_id with source_shelf_id and destination_shelf_id

Revision ID: bfaac5d978cf
Revises: cf42df536699
Create Date: 2026-12-13 17:38:34.130648

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'bfaac5d978cf'
down_revision: Union[str, None] = 'cf42df536699'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('stock_movement', sa.Column('source_shelf_id', sa.BigInteger(), nullable=True))
    op.add_column('stock_movement', sa.Column('destination_shelf_id', sa.BigInteger(), nullable=True))
    
    op.execute("""UPDATE stock_movement SET destination_shelf_id = CASE WHEN quantity > 0 THEN shelf_id ELSE NULL END, source_shelf_id = CASE WHEN quantity < 0 THEN shelf_id ELSE NULL END;""")
    
    op.drop_index(op.f('idx_stock_movement_shelf_created'), table_name='stock_movement')
    op.drop_index(op.f('ix_stock_movement_shelf_id'), table_name='stock_movement')
    op.create_index('idx_stock_movement_dest_shelf_created', 'stock_movement', ['destination_shelf_id', sa.literal_column('created_at DESC')], unique=False)
    op.create_index('idx_stock_movement_source_shelf_created', 'stock_movement', ['source_shelf_id', sa.literal_column('created_at DESC')], unique=False)
    op.create_index(op.f('ix_stock_movement_destination_shelf_id'), 'stock_movement', ['destination_shelf_id'], unique=False)
    op.create_index(op.f('ix_stock_movement_source_shelf_id'), 'stock_movement', ['source_shelf_id'], unique=False)
    
    op.drop_constraint(op.f('stock_movement_shelf_id_fkey'), 'stock_movement', type_='foreignkey')
    op.create_foreign_key('fk_stock_movement_dest_shelf', 'stock_movement', 'shelf', ['destination_shelf_id'], ['shelf_id'], ondelete='SET NULL')
    op.create_foreign_key('fk_stock_movement_source_shelf', 'stock_movement', 'shelf', ['source_shelf_id'], ['shelf_id'], ondelete='SET NULL')
    
    op.drop_column('stock_movement', 'shelf_id')


def downgrade() -> None:
    op.add_column('stock_movement', sa.Column('shelf_id', sa.BIGINT(), autoincrement=False, nullable=True))
    
    op.execute("UPDATE stock_movement SET shelf_id = COALESCE(destination_shelf_id, source_shelf_id);")
    op.execute("DELETE FROM stock_movement WHERE shelf_id IS NULL;")
    op.alter_column('stock_movement', 'shelf_id', nullable=False)
    
    # Видаляємо як старі автозгенеровані імена, так і нові (безпечно для будь-якого стану БД)
    op.execute("ALTER TABLE stock_movement DROP CONSTRAINT IF EXISTS stock_movement_source_shelf_id_fkey;")
    op.execute("ALTER TABLE stock_movement DROP CONSTRAINT IF EXISTS stock_movement_destination_shelf_id_fkey;")
    op.execute("ALTER TABLE stock_movement DROP CONSTRAINT IF EXISTS fk_stock_movement_source_shelf;")
    op.execute("ALTER TABLE stock_movement DROP CONSTRAINT IF EXISTS fk_stock_movement_dest_shelf;")
    op.create_foreign_key(op.f('stock_movement_shelf_id_fkey'), 'stock_movement', 'shelf', ['shelf_id'], ['shelf_id'], ondelete='CASCADE')
    
    op.drop_index(op.f('ix_stock_movement_source_shelf_id'), table_name='stock_movement')
    op.drop_index(op.f('ix_stock_movement_destination_shelf_id'), table_name='stock_movement')
    op.drop_index('idx_stock_movement_source_shelf_created', table_name='stock_movement')
    op.drop_index('idx_stock_movement_dest_shelf_created', table_name='stock_movement')
    op.create_index(op.f('ix_stock_movement_shelf_id'), 'stock_movement', ['shelf_id'], unique=False)
    op.create_index(op.f('idx_stock_movement_shelf_created'), 'stock_movement', ['shelf_id', sa.literal_column('created_at DESC')], unique=False)
    
    op.drop_column('stock_movement', 'destination_shelf_id')
    op.drop_column('stock_movement', 'source_shelf_id')