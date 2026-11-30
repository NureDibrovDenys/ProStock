"""LPN container: link to inbound order item and quantity

Кожен LPN-контейнер створюється під час проведення прихідної накладної,
тому зберігає позицію накладної та кількість, яку він покриває, - це
дозволяє надрукувати етикетки саме для цієї поставки.

Ідемпотентність: ті самі колонки/індекс/FK раніше додавала міграція
7b0307f675c1 з гілки feature/qr-labels (в main не змерджена). Бази, які
колись мігрували тією гілкою, вже мають ці об'єкти - upgrade їх пропускає,
а не падає з DuplicateColumnError.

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

_FK_NAME = 'lpn_container_inbound_order_item_id_fkey'
_INDEX_NAME = 'ix_lpn_container_inbound_order_item_id'


def _existing_objects() -> tuple[set[str], set[str], set[str]]:
    """Колонки, індекси та FK таблиці lpn_container, які вже є в БД."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = {column['name'] for column in inspector.get_columns('lpn_container')}
    indexes = {index['name'] for index in inspector.get_indexes('lpn_container')}
    foreign_keys = {fk['name'] for fk in inspector.get_foreign_keys('lpn_container')}
    return columns, indexes, foreign_keys


def upgrade() -> None:
    columns, indexes, foreign_keys = _existing_objects()

    if 'inbound_order_item_id' not in columns:
        op.add_column(
            'lpn_container',
            sa.Column('inbound_order_item_id', sa.BigInteger(), nullable=True),
        )
        columns.add('inbound_order_item_id')

    if _FK_NAME not in foreign_keys and 'inbound_order_item_id' in columns:
        op.create_foreign_key(
            _FK_NAME,
            'lpn_container',
            'inbound_order_item',
            ['inbound_order_item_id'],
            ['inbound_order_item_id'],
            ondelete='SET NULL',
        )

    if _INDEX_NAME not in indexes:
        op.create_index(
            _INDEX_NAME,
            'lpn_container',
            ['inbound_order_item_id'],
        )

    if 'quantity' not in columns:
        op.add_column(
            'lpn_container',
            sa.Column('quantity', sa.Numeric(10, 2), nullable=True),
        )


def downgrade() -> None:
    columns, indexes, foreign_keys = _existing_objects()

    if 'quantity' in columns:
        op.drop_column('lpn_container', 'quantity')

    if _INDEX_NAME in indexes:
        op.drop_index(_INDEX_NAME, table_name='lpn_container')

    if _FK_NAME in foreign_keys:
        op.drop_constraint(
            _FK_NAME,
            'lpn_container',
            type_='foreignkey',
        )

    if 'inbound_order_item_id' in columns:
        op.drop_column('lpn_container', 'inbound_order_item_id')
