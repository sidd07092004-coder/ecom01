"""add user hashed password

Revision ID: b7d4e1f2a603
Revises: 9f116a98896e
Create Date: 2026-12-03 15:42:58.615050

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b7d4e1f2a603"
down_revision: Union[str, Sequence[str], None] = "9f116a98896e"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "users" in inspector.get_table_names():
        columns = {column["name"] for column in inspector.get_columns("users")}
        if "hashed_password" not in columns:
            op.add_column("users", sa.Column("hashed_password", sa.String(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "users" in inspector.get_table_names():
        columns = {column["name"] for column in inspector.get_columns("users")}
        if "hashed_password" in columns:
            op.drop_column("users", "hashed_password")
