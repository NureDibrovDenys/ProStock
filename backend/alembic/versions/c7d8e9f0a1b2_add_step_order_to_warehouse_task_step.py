"""Warehouse task step: explicit execution order

Кроки розміщення виконуються в порядку пріоритету (ABC-клас товару,
потім відстань полиці до точки входу), тому порядок зберігається в БД,
а не виводиться з id.

Revision ID: c7d8e9f0a1b2
Revises: b3f1c9e2a7d4
Create Date: 2026-11-29 16:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c7d8e9f0a1b2'
down_revision: Union[str, None] = 'b3f1c9e2a7d4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'warehouse_task_step',
        sa.Column(
            'step_order',
            sa.Integer(),
            nullable=False,
            server_default=sa.text('0'),
        ),
    )
    op.create_check_constraint(
        'check_warehouse_task_step_order_non_negative',
        'warehouse_task_step',
        'step_order >= 0',
    )


def downgrade() -> None:
    op.drop_constraint(
        'check_warehouse_task_step_order_non_negative',
        'warehouse_task_step',
        type_='check',
    )
    op.drop_column('warehouse_task_step', 'step_order')
