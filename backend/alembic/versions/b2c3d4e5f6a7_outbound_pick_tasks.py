"""Outbound picking tasks: task and step may belong to an outbound order

Відбір за вихідною накладною використовує ту саму модель завдання, що й
розміщення, тому:

* warehouse_task.inbound_order_id стає необов'язковим;
* додається warehouse_task.outbound_order_id (nullable, FK);
* рівно одне з двох посилань має бути заповнене (CHECK);
* активне завдання на відбір - одне на вихідну накладну (частковий індекс);
* warehouse_task_step.inbound_order_item_id стає необов'язковим і додається
  outbound_order_item_id.

Revision ID: b2c3d4e5f6a7
Revises: f3a4b5c6d7e8
Create Date: 2026-12-11 04:10:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'b2c3d4e5f6a7'
down_revision: Union[str, None] = 'f3a4b5c6d7e8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column("warehouse_task", "inbound_order_id", nullable=True)
    op.add_column(
        "warehouse_task",
        sa.Column("outbound_order_id", sa.BigInteger(), nullable=True),
    )
    op.create_foreign_key(
        "warehouse_task_outbound_order_id_fkey",
        "warehouse_task",
        "outbound_order",
        ["outbound_order_id"],
        ["outbound_order_id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "ix_warehouse_task_outbound_order_id",
        "warehouse_task",
        ["outbound_order_id"],
    )
    op.create_index(
        "unique_active_pick_task_per_outbound_order",
        "warehouse_task",
        ["outbound_order_id"],
        unique=True,
        postgresql_where=sa.text("task_status != 'CANCELED'"),
    )
    op.create_check_constraint(
        "check_warehouse_task_has_order",
        "warehouse_task",
        "inbound_order_id IS NOT NULL OR outbound_order_id IS NOT NULL",
    )

    op.alter_column(
        "warehouse_task_step", "inbound_order_item_id", nullable=True
    )
    op.add_column(
        "warehouse_task_step",
        sa.Column("outbound_order_item_id", sa.BigInteger(), nullable=True),
    )
    op.create_foreign_key(
        "warehouse_task_step_outbound_order_item_id_fkey",
        "warehouse_task_step",
        "outbound_order_item",
        ["outbound_order_item_id"],
        ["outbound_order_item_id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "ix_warehouse_task_step_outbound_order_item_id",
        "warehouse_task_step",
        ["outbound_order_item_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_warehouse_task_step_outbound_order_item_id",
        table_name="warehouse_task_step",
    )
    op.drop_constraint(
        "warehouse_task_step_outbound_order_item_id_fkey",
        "warehouse_task_step",
        type_="foreignkey",
    )
    op.drop_column("warehouse_task_step", "outbound_order_item_id")
    op.alter_column(
        "warehouse_task_step", "inbound_order_item_id", nullable=False
    )

    op.drop_constraint(
        "check_warehouse_task_has_order", "warehouse_task", type_="check"
    )
    op.drop_index(
        "unique_active_pick_task_per_outbound_order",
        table_name="warehouse_task",
    )
    op.drop_index(
        "ix_warehouse_task_outbound_order_id", table_name="warehouse_task"
    )
    op.drop_constraint(
        "warehouse_task_outbound_order_id_fkey",
        "warehouse_task",
        type_="foreignkey",
    )
    op.drop_column("warehouse_task", "outbound_order_id")
    op.alter_column("warehouse_task", "inbound_order_id", nullable=False)
