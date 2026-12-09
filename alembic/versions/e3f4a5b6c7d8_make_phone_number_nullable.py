"""make phone number nullable

Revision ID: e3f4a5b6c7d8
Revises: d2e3f4a5b6c7
Create Date: 2026-12-04
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e3f4a5b6c7d8"
down_revision: Union[str, Sequence[str], None] = "d2e3f4a5b6c7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "users" not in inspector.get_table_names():
        return

    columns = {column["name"]: column for column in inspector.get_columns("users")}
    if "Phone_Number" in columns and not columns["Phone_Number"]["nullable"]:
        op.alter_column(
            "users",
            "Phone_Number",
            existing_type=sa.String(),
            nullable=True,
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "users" not in inspector.get_table_names():
        return

    op.execute('UPDATE "users" SET "Phone_Number" = \'\' WHERE "Phone_Number" IS NULL')
    op.alter_column(
        "users",
        "Phone_Number",
        existing_type=sa.String(),
        nullable=False,
    )
