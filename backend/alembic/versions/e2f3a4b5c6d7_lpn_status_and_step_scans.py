"""LPN status and put-away step scan fields

Розміщення товару переходить на сканування: комірник спершу сканує LPN
(приймає контейнер), потім QR цільової полиці. Для цього:

* lpn_container.status - де контейнер: PLANNED (місце зарезервоване),
  RECEIVED (прийнятий), STORED (на полиці), CANCELED. Усі наявні контейнери
  створені старим проведенням, коли товар одразу лягав на полицю, тому
  отримують STORED; нові за замовчуванням - PLANNED.
* warehouse_task_step.lpn_container_id - контейнер кроку (один крок - один LPN);
* warehouse_task_step.lpn_accepted_at / shelf_confirmed_at - коли відскановано
  LPN і полицю.

Revision ID: e2f3a4b5c6d7
Revises: 16291b715789
Create Date: 2026-12-03 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e2f3a4b5c6d7'
down_revision: Union[str, None] = '16291b715789'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_STEP_LPN_FK = 'warehouse_task_step_lpn_container_id_fkey'
_STEP_LPN_INDEX = 'ix_warehouse_task_step_lpn_container_id'
_LPN_STATUS_INDEX = 'ix_lpn_container_status'


def upgrade() -> None:
    # Наявні контейнери вже на полицях; потім змінюємо типове значення для нових.
    op.add_column(
        'lpn_container',
        sa.Column(
            'status',
            sa.String(length=8),
            nullable=False,
            server_default='STORED',
        ),
    )
    op.alter_column('lpn_container', 'status', server_default='PLANNED')
    op.create_index(_LPN_STATUS_INDEX, 'lpn_container', ['status'])

    op.add_column(
        'warehouse_task_step',
        sa.Column('lpn_container_id', sa.BigInteger(), nullable=True),
    )
    op.create_foreign_key(
        _STEP_LPN_FK,
        'warehouse_task_step',
        'lpn_container',
        ['lpn_container_id'],
        ['lpn_container_id'],
        ondelete='SET NULL',
    )
    op.create_index(_STEP_LPN_INDEX, 'warehouse_task_step', ['lpn_container_id'])

    op.add_column(
        'warehouse_task_step',
        sa.Column('lpn_accepted_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        'warehouse_task_step',
        sa.Column('shelf_confirmed_at', sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column('warehouse_task_step', 'shelf_confirmed_at')
    op.drop_column('warehouse_task_step', 'lpn_accepted_at')
    op.drop_index(_STEP_LPN_INDEX, table_name='warehouse_task_step')
    op.drop_constraint(_STEP_LPN_FK, 'warehouse_task_step', type_='foreignkey')
    op.drop_column('warehouse_task_step', 'lpn_container_id')

    op.drop_index(_LPN_STATUS_INDEX, table_name='lpn_container')
    op.drop_column('lpn_container', 'status')
