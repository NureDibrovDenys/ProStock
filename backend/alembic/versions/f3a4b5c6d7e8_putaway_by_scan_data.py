"""Put-away by scanning: existing data and the active-task index

Проведення накладної тепер лише резервує місце (накладна «В обробці»), а
товар на полицю зараховує комірник. Наявні дані приводимо до цих правил:

* відкриті завдання за накладними, проведеними старим способом (товар уже
  на полицях), скасовуються разом з їхніми незавершеними кроками - інакше
  підтвердження кроку поклало б товар удруге;
* накладні в «В обробці» / «Сформовано завдання» без жодного LPN (статус
  колись виставлено вручну, проведення не було) повертаються в чернетку;
* частковий унікальний індекс активного завдання порівнював статус з
  'canceled', хоча в БД зберігається 'CANCELED', тож під нього потрапляли й
  скасовані завдання і перестворити завдання було неможливо.

Revision ID: f3a4b5c6d7e8
Revises: e2f3a4b5c6d7
Create Date: 2026-12-03 15:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f3a4b5c6d7e8'
down_revision: Union[str, None] = 'e2f3a4b5c6d7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_INDEX = 'unique_active_putaway_task_per_inbound_order'


def upgrade() -> None:
    op.execute(
        """
        UPDATE warehouse_task_step SET step_status = 'CANCELED'
        WHERE step_status = 'PENDING'
          AND warehouser_task_id IN (
              SELECT t.warehouse_task_id
              FROM warehouse_task t
              JOIN inbound_order o ON o.inbound_order_id = t.inbound_order_id
              WHERE o.order_status = 'COMPLETED'
                AND t.task_status IN ('NEW', 'ASSIGNED', 'IN_PROGRESS')
          )
        """
    )
    op.execute(
        """
        UPDATE warehouse_task SET task_status = 'CANCELED'
        WHERE task_status IN ('NEW', 'ASSIGNED', 'IN_PROGRESS')
          AND inbound_order_id IN (
              SELECT inbound_order_id FROM inbound_order WHERE order_status = 'COMPLETED'
          )
        """
    )
    op.execute(
        """
        UPDATE inbound_order o SET order_status = 'DRAFT'
        WHERE o.order_status IN ('IN_PROGRESS', 'READY')
          AND NOT EXISTS (
              SELECT 1 FROM lpn_container c
              JOIN inbound_order_item i ON i.inbound_order_item_id = c.inbound_order_item_id
              WHERE i.inbound_order_id = o.inbound_order_id
          )
        """
    )

    op.drop_index(_INDEX, table_name='warehouse_task')
    op.create_index(
        _INDEX,
        'warehouse_task',
        ['inbound_order_id'],
        unique=True,
        postgresql_where=sa.text("task_status != 'CANCELED'"),
    )


def downgrade() -> None:
    # Скасовані завдання й повернуті в чернетку накладні назад не відновлюємо.
    op.drop_index(_INDEX, table_name='warehouse_task')
    op.create_index(
        _INDEX,
        'warehouse_task',
        ['inbound_order_id'],
        unique=True,
        postgresql_where=sa.text("task_status != 'canceled'"),
    )
