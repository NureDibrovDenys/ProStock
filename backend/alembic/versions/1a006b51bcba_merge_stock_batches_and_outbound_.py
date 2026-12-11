"""merge stock batches and outbound picking heads

Revision ID: 1a006b51bcba
Revises: 4d308919ab31, b2c3d4e5f6a7
Create Date: 2026-12-11 12:16:00.428747

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '1a006b51bcba'
down_revision: Union[str, None] = ('4d308919ab31', 'b2c3d4e5f6a7')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass