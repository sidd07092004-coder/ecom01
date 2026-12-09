"""add case-insensitive unique index on users email

Revision ID: f4a5b6c7d8e9
Revises: e3f4a5b6c7d8
Create Date: 2026-12-04
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f4a5b6c7d8e9"
down_revision: Union[str, Sequence[str], None] = "e3f4a5b6c7d8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INDEX_NAME = "uq_users_email_lower"


def _index_exists(bind: sa.Connection) -> bool:
    if bind.dialect.name == "postgresql":
        return bool(
            bind.execute(
                sa.text(
                    "SELECT 1 FROM pg_indexes "
                    "WHERE schemaname = current_schema() "
                    "AND tablename = 'users' "
                    "AND indexname = :index_name"
                ),
                {"index_name": INDEX_NAME},
            ).scalar()
        )
    if bind.dialect.name == "sqlite":
        return bool(
            bind.execute(
                sa.text(
                    "SELECT 1 FROM sqlite_master "
                    "WHERE type = 'index' AND tbl_name = 'users' AND name = :index_name"
                ),
                {"index_name": INDEX_NAME},
            ).scalar()
        )
    return False


def _find_case_insensitive_duplicates(bind: sa.Connection) -> list[sa.Row]:
    return bind.execute(
        sa.text(
            "SELECT id, email, is_admin "
            "FROM users "
            "WHERE email IS NOT NULL "
            "AND lower(email) IN ("
            "  SELECT lower(email) "
            "  FROM users "
            "  WHERE email IS NOT NULL "
            "  GROUP BY lower(email) "
            "  HAVING count(*) > 1"
            ") "
            "ORDER BY lower(email), id"
        )
    ).fetchall()


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "users" not in inspector.get_table_names():
        return

    if _index_exists(bind):
        print(f"Unique index {INDEX_NAME} already exists on users(lower(email)).", flush=True)
        return

    conflicting_rows = _find_case_insensitive_duplicates(bind)
    if conflicting_rows:
        print(
            f"WARNING: Unique index {INDEX_NAME} was NOT created because duplicate "
            "case-insensitive emails already exist in users "
            "(existing rows were not modified or deleted):",
            flush=True,
        )
        for row in conflicting_rows:
            print(
                f"  - conflict user id={row.id}, email={row.email!r}, is_admin={bool(row.is_admin)}",
                flush=True,
            )
        return

    op.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS {INDEX_NAME} ON users (lower(email))")
    print(f"Unique index {INDEX_NAME} created on users(lower(email)).", flush=True)


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "users" not in inspector.get_table_names():
        return

    op.execute(f"DROP INDEX IF EXISTS {INDEX_NAME}")
