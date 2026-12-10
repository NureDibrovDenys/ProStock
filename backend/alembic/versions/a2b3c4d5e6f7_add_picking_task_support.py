"""Add outbound picking task support to warehouse_task and warehouse_task_step

Revision ID: a2b3c4d5e6f7
Revises: f3a4b5c6d7e8
Create Date: 2026-12-11 01:25:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "a2b3c4d5e6f7"
down_revision: Union[str, None] = "f3a4b5c6d7e8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_PICKING_INDEX = "unique_active_picking_task_per_outbound_order"


def upgrade() -> None:
    op.alter_column(
        "warehouse_task",
        "inbound_order_id",
        existing_type=sa.BigInteger(),
        nullable=True,
    )
    op.add_column(
        "warehouse_task",
        sa.Column(
            "outbound_order_id",
            sa.BigInteger(),
            sa.ForeignKey("outbound_order.outbound_order_id", ondelete="RESTRICT"),
            nullable=True,
        ),
    )
    op.create_index(
        op.f("ix_warehouse_task_outbound_order_id"),
        "warehouse_task",
        ["outbound_order_id"],
        unique=False,
    )
    op.create_check_constraint(
        "check_warehouse_task_single_order",
        "warehouse_task",
        "(inbound_order_id IS NOT NULL) <> (outbound_order_id IS NOT NULL)",
    )
    op.create_index(
        _PICKING_INDEX,
        "warehouse_task",
        ["outbound_order_id"],
        unique=True,
        postgresql_where=sa.text("task_status != 'CANCELED' AND outbound_order_id IS NOT NULL"),
    )

    op.alter_column(
        "warehouse_task_step",
        "inbound_order_item_id",
        existing_type=sa.BigInteger(),
        nullable=True,
    )
    op.add_column(
        "warehouse_task_step",
        sa.Column(
            "outbound_order_item_id",
            sa.BigInteger(),
            sa.ForeignKey("outbound_order_item.outbound_order_item_id", ondelete="RESTRICT"),
            nullable=True,
        ),
    )
    op.create_index(
        op.f("ix_warehouse_task_step_outbound_order_item_id"),
        "warehouse_task_step",
        ["outbound_order_item_id"],
        unique=False,
    )
    op.create_check_constraint(
        "check_warehouse_task_step_single_order_item",
        "warehouse_task_step",
        "(inbound_order_item_id IS NOT NULL) <> (outbound_order_item_id IS NOT NULL)",
    )


def downgrade() -> None:
    op.drop_constraint(
        "check_warehouse_task_step_single_order_item",
        "warehouse_task_step",
        type_="check",
    )
    op.drop_index(
        op.f("ix_warehouse_task_step_outbound_order_item_id"),
        table_name="warehouse_task_step",
    )
    op.drop_column("warehouse_task_step", "outbound_order_item_id")
    op.alter_column(
        "warehouse_task_step",
        "inbound_order_item_id",
        existing_type=sa.BigInteger(),
        nullable=False,
    )

    op.drop_index(_PICKING_INDEX, table_name="warehouse_task")
    op.drop_constraint(
        "check_warehouse_task_single_order",
        "warehouse_task",
        type_="check",
    )
    op.drop_index(op.f("ix_warehouse_task_outbound_order_id"), table_name="warehouse_task")
    op.drop_column("warehouse_task", "outbound_order_id")
    op.alter_column(
        "warehouse_task",
        "inbound_order_id",
        existing_type=sa.BigInteger(),
        nullable=False,
    )
