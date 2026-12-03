"""add user created at

Revision ID: c1a2e3f4b5c6
Revises: b7d4e1f2a603
Create Date: 2026-12-03 16:10:38.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c1a2e3f4b5c6"
down_revision: Union[str, Sequence[str], None] = "b7d4e1f2a603"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "users" in inspector.get_table_names():
        columns = {column["name"] for column in inspector.get_columns("users")}
        if "created_at" not in columns:
            op.add_column(
                "users",
                sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
            )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "users" in inspector.get_table_names():
        columns = {column["name"] for column in inspector.get_columns("users")}
        if "created_at" in columns:
            op.drop_column("users", "created_at")
