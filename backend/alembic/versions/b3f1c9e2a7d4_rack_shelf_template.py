"""Rack shelf template: rack height and shelf max weight, shelves created from the map

Стелаж отримує висоту та вантажопідйомність полиці, з яких при збереженні мапи
створюються полиці. Стелажам, намальованим раніше (полиць 0, хоча shelves_count > 0),
полиці створюються тут; у стелажах із полицями shelves_count вирівнюється до їх кількості.

Revision ID: b3f1c9e2a7d4
Revises: 977c93526dcb
Create Date: 2026-11-28 12:00:00.000000

"""
from decimal import ROUND_DOWN, Decimal
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b3f1c9e2a7d4'
down_revision: Union[str, None] = '977c93526dcb'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'rack',
        sa.Column('rack_height', sa.Numeric(8, 2), nullable=False, server_default=sa.text('2.00')),
    )
    op.add_column(
        'rack',
        sa.Column('shelf_max_weight', sa.Numeric(10, 3), nullable=False, server_default=sa.text('100.000')),
    )
    op.create_check_constraint('check_rack_height_min', 'rack', 'rack_height > 0')
    op.create_check_constraint('check_rack_shelf_max_weight_min', 'rack', 'shelf_max_weight > 0')
    op.drop_constraint('check_rack_shelves_count_min', 'rack', type_='check')
    op.create_check_constraint('check_rack_shelves_count_min', 'rack', 'shelves_count >= 0')

    bind = op.get_bind()
    taken = set(bind.execute(sa.text('SELECT qr FROM shelf')).scalars().all())
    empty_racks = bind.execute(sa.text(
        """
        SELECT r.rack_id, r.warehouse_id, r.rack_code, r.rack_width, r.rack_length,
               r.rack_height, r.shelf_max_weight, r.shelves_count
        FROM rack r
        WHERE r.shelves_count > 0
          AND NOT EXISTS (SELECT 1 FROM shelf s WHERE s.rack_id = r.rack_id)
        """
    )).mappings().all()

    insert = sa.text(
        """
        INSERT INTO shelf (rack_id, shelf_code, qr, shelf_width, shelf_length, shelf_height,
                           shelf_max_weight, is_occupied, shelf_status)
        VALUES (:rack_id, :code, :qr, :width, :length, :height, :max_weight, false, 'ACTIVE')
        """
    )
    for rack in empty_racks:
        count = rack['shelves_count']
        height = (Decimal(rack['rack_height']) / count).quantize(Decimal('0.01'), rounding=ROUND_DOWN)
        height = max(height, Decimal('0.01'))
        for number in range(1, count + 1):
            code = str(number)
            qr = f"R{rack['rack_code']}-{code}"
            if qr in taken:
                base = f"W{rack['warehouse_id']}-R{rack['rack_code']}-{code}"
                qr, suffix = base, 2
                while qr in taken:
                    qr, suffix = f"{base}-{suffix}", suffix + 1
            taken.add(qr)
            bind.execute(insert, {
                'rack_id': rack['rack_id'],
                'code': code,
                'qr': qr,
                'width': rack['rack_width'],
                'length': rack['rack_length'],
                'height': height,
                'max_weight': rack['shelf_max_weight'],
            })

    # Полиці, додані вручну, - джерело правди для кількості
    bind.execute(sa.text(
        """
        UPDATE rack r
        SET shelves_count = (SELECT COUNT(*) FROM shelf s WHERE s.rack_id = r.rack_id)
        WHERE EXISTS (SELECT 1 FROM shelf s WHERE s.rack_id = r.rack_id)
        """
    ))


def downgrade() -> None:
    # Створені тут полиці лишаються: вони вже могли отримати товар
    op.execute('UPDATE rack SET shelves_count = 1 WHERE shelves_count = 0')
    op.drop_constraint('check_rack_shelves_count_min', 'rack', type_='check')
    op.create_check_constraint('check_rack_shelves_count_min', 'rack', 'shelves_count > 0')
    op.drop_constraint('check_rack_shelf_max_weight_min', 'rack', type_='check')
    op.drop_constraint('check_rack_height_min', 'rack', type_='check')
    op.drop_column('rack', 'shelf_max_weight')
    op.drop_column('rack', 'rack_height')
