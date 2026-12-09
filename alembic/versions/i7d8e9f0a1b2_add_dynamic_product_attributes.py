"""add dynamic product attribute tables and selected_attributes on cart_items and order_items

Revision ID: i7d8e9f0a1b2
Revises: h6c7d8e9f0a1
Create Date: 2026-12-05
"""

from typing import Optional, Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import NoInspectionAvailable


revision: str = "i7d8e9f0a1b2"
down_revision: Union[str, Sequence[str], None] = "h6c7d8e9f0a1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _create_attribute_master_table(existing_tables: set[str]) -> None:
    if "attribute_master" not in existing_tables:
        op.create_table(
            "attribute_master",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("attribute_name", sa.String(), nullable=False),
            sa.Column("type", sa.String(), nullable=False),
            sa.Column(
                "is_active",
                sa.Boolean(),
                nullable=False,
                server_default=sa.true(),
            ),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.CheckConstraint(
                "type IN ('DROPDOWN', 'TEXTBOX', 'DISPLAY_ONLY')",
                name="ck_attribute_master_type",
            ),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_attribute_master_id", "attribute_master", ["id"], unique=False)
        op.create_index(
            "ix_attribute_master_attribute_name",
            "attribute_master",
            ["attribute_name"],
            unique=False,
        )
        op.create_index(
            "ix_attribute_master_is_active",
            "attribute_master",
            ["is_active"],
            unique=False,
        )

    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_attribute_master_name_lower "
        "ON attribute_master (lower(attribute_name))"
    )


def _create_attribute_master_values_table(existing_tables: set[str]) -> None:
    if "attribute_master_values" not in existing_tables:
        op.create_table(
            "attribute_master_values",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("attribute_master_id", sa.Integer(), nullable=False),
            sa.Column("value", sa.String(), nullable=False),
            sa.Column(
                "is_active",
                sa.Boolean(),
                nullable=False,
                server_default=sa.true(),
            ),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.ForeignKeyConstraint(
                ["attribute_master_id"],
                ["attribute_master.id"],
                name="fk_attribute_master_values_attr_id",
                ondelete="CASCADE",
            ),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint(
                "id",
                "attribute_master_id",
                name="uq_attribute_master_values_id_attr",
            ),
        )
        op.create_index(
            "ix_attribute_master_values_id",
            "attribute_master_values",
            ["id"],
            unique=False,
        )
        op.create_index(
            "ix_attribute_master_values_attribute_master_id",
            "attribute_master_values",
            ["attribute_master_id"],
            unique=False,
        )
        op.create_index(
            "ix_attribute_master_values_is_active",
            "attribute_master_values",
            ["is_active"],
            unique=False,
        )

    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_attribute_master_values_attr_value_lower "
        "ON attribute_master_values (attribute_master_id, lower(value))"
    )


def _create_product_attribute_values_table(existing_tables: set[str]) -> None:
    if "product_attribute_values" not in existing_tables:
        op.create_table(
            "product_attribute_values",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("product_id", sa.Integer(), nullable=False),
            sa.Column("attribute_master_id", sa.Integer(), nullable=False),
            sa.Column("value_id", sa.Integer(), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.ForeignKeyConstraint(
                ["product_id"],
                ["items.id"],
                name="fk_pav_product_id_items",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["attribute_master_id"],
                ["attribute_master.id"],
                name="fk_pav_attribute_master_id",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["value_id"],
                ["attribute_master_values.id"],
                name="fk_pav_value_id",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["value_id", "attribute_master_id"],
                ["attribute_master_values.id", "attribute_master_values.attribute_master_id"],
                name="fk_pav_value_belongs_to_attr",
                ondelete="CASCADE",
            ),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(
            "ix_product_attribute_values_id",
            "product_attribute_values",
            ["id"],
            unique=False,
        )
        op.create_index(
            "ix_product_attribute_values_product_id",
            "product_attribute_values",
            ["product_id"],
            unique=False,
        )
        op.create_index(
            "ix_product_attribute_values_attribute_master_id",
            "product_attribute_values",
            ["attribute_master_id"],
            unique=False,
        )
        op.create_index(
            "ix_product_attribute_values_value_id",
            "product_attribute_values",
            ["value_id"],
            unique=False,
        )

    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_pav_product_attr_value "
        "ON product_attribute_values (product_id, attribute_master_id, value_id) "
        "WHERE value_id IS NOT NULL"
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_pav_product_attr_null_value "
        "ON product_attribute_values (product_id, attribute_master_id) "
        "WHERE value_id IS NULL"
    )


def _add_selected_attributes_column(
    inspector: Optional[sa.Inspector],
    existing_tables: set[str],
    table_name: str,
) -> None:
    if inspector is not None:
        if table_name not in existing_tables:
            return
        columns = {col["name"] for col in inspector.get_columns(table_name)}
        if "selected_attributes" in columns:
            return

    col_type = sa.JSON().with_variant(
        postgresql.JSONB(astext_type=sa.Text()), "postgresql"
    )
    with op.batch_alter_table(table_name) as batch_op:
        batch_op.add_column(
            sa.Column(
                "selected_attributes",
                col_type,
                nullable=False,
                server_default=sa.text("'[]'"),
            )
        )


def _drop_selected_attributes_column(
    inspector: Optional[sa.Inspector],
    existing_tables: set[str],
    table_name: str,
) -> None:
    if inspector is not None:
        if table_name not in existing_tables:
            return
        columns = {col["name"] for col in inspector.get_columns(table_name)}
        if "selected_attributes" not in columns:
            return

    with op.batch_alter_table(table_name) as batch_op:
        batch_op.drop_column("selected_attributes")


def _inspect_schema(bind: sa.Connection) -> tuple[Optional[sa.Inspector], Optional[set[str]]]:
    try:
        inspector = sa.inspect(bind)
        return inspector, set(inspector.get_table_names())
    except NoInspectionAvailable:
        return None, None


def upgrade() -> None:
    bind = op.get_bind()
    inspector, existing_tables = _inspect_schema(bind)
    tables_set = existing_tables if existing_tables is not None else set()

    _create_attribute_master_table(tables_set)
    _create_attribute_master_values_table(tables_set)
    _create_product_attribute_values_table(tables_set)
    _add_selected_attributes_column(inspector, tables_set, "cart_items")
    _add_selected_attributes_column(inspector, tables_set, "order_items")


def downgrade() -> None:
    bind = op.get_bind()
    inspector, existing_tables = _inspect_schema(bind)
    tables_set = (
        existing_tables
        if existing_tables is not None
        else {
            "order_items",
            "cart_items",
            "product_attribute_values",
            "attribute_master_values",
            "attribute_master",
        }
    )

    _drop_selected_attributes_column(inspector, tables_set, "order_items")
    _drop_selected_attributes_column(inspector, tables_set, "cart_items")

    if "product_attribute_values" in tables_set:
        op.drop_table("product_attribute_values")

    if "attribute_master_values" in tables_set:
        op.drop_table("attribute_master_values")

    if "attribute_master" in tables_set:
        op.drop_table("attribute_master")
