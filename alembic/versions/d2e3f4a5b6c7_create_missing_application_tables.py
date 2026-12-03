"""create missing application tables

Revision ID: d2e3f4a5b6c7
Revises: c1a2e3f4b5c6
Create Date: 2026-12-03 17:10:00.000000

"""
from typing import Sequence, Union

from alembic import op

from src import models
from src.database import Base


revision: str = "d2e3f4a5b6c7"
down_revision: Union[str, Sequence[str], None] = "c1a2e3f4b5c6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    Base.metadata.create_all(bind=op.get_bind(), checkfirst=True)


def downgrade() -> None:
    pass
