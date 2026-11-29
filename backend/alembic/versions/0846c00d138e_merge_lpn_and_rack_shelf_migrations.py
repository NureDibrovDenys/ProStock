"""merge LPN and rack shelf migrations

Revision ID: 0846c00d138e
Revises: 16291b715789, b3f1c9e2a7d4
Create Date: 2026-11-29 13:12:13.254887

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0846c00d138e'
down_revision: Union[str, None] = ('16291b715789', 'b3f1c9e2a7d4')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass