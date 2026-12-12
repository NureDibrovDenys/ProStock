"""merge audit log and stock task heads

Revision ID: 54334bcf7a95
Revises: 1a006b51bcba, ef6efb3a4e32
Create Date: 2026-12-11 18:54:49.052783

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '54334bcf7a95'
down_revision: Union[str, None] = ('1a006b51bcba', 'ef6efb3a4e32')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass