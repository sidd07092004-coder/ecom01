"""add categories, product_images, category_images tables and backfill items.category_id

Revision ID: h6c7d8e9f0a1
Revises: g5b6c7d8e9f0
Create Date: 2026-12-04
"""

import re
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "h6c7d8e9f0a1"
down_revision: Union[str, Sequence[str], None] = "g5b6c7d8e9f0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _slugify(name: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    return cleaned or "category"


def _create_categories_table(bind: sa.Connection, existing_tables: set[str]) -> None:
    if "categories" not in existing_tables:
        op.create_table(
            "categories",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("name", sa.String(), nullable=False),
            sa.Column("slug", sa.String(), nullable=False),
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
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_categories_id", "categories", ["id"], unique=False)
        op.create_index("ix_categories_name", "categories", ["name"], unique=False)
        op.create_index("ix_categories_slug", "categories", ["slug"], unique=True)

    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_categories_name_lower "
        "ON categories (lower(name))"
    )


def _add_items_category_id(bind: sa.Connection, inspector: sa.Inspector, existing_tables: set[str]) -> None:
    if "items" not in existing_tables:
        return

    item_columns = {col["name"] for col in inspector.get_columns("items")}
    if "category_id" in item_columns:
        return

    with op.batch_alter_table("items") as batch_op:
        batch_op.add_column(sa.Column("category_id", sa.Integer(), nullable=True))
        batch_op.create_index("ix_items_category_id", ["category_id"], unique=False)
        batch_op.create_foreign_key(
            "fk_items_category_id_categories",
            "categories",
            ["category_id"],
            ["id"],
            ondelete="SET NULL",
        )


def _create_product_images_table(bind: sa.Connection, existing_tables: set[str]) -> None:
    if "product_images" not in existing_tables:
        op.create_table(
            "product_images",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("product_id", sa.Integer(), nullable=False),
            sa.Column("storage_key", sa.String(), nullable=False),
            sa.Column("original_filename", sa.String(), nullable=False),
            sa.Column("content_type", sa.String(), nullable=False),
            sa.Column("size_bytes", sa.Integer(), nullable=False),
            sa.Column("is_primary", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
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
            sa.ForeignKeyConstraint(["product_id"], ["items.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("storage_key"),
        )
        op.create_index("ix_product_images_id", "product_images", ["id"], unique=False)
        op.create_index(
            "ix_product_images_product_id", "product_images", ["product_id"], unique=False
        )

    where_clause = "is_primary IS TRUE" if bind.dialect.name == "postgresql" else "is_primary = 1"
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_product_images_one_primary "
        f"ON product_images (product_id) WHERE {where_clause}"
    )


def _create_category_images_table(bind: sa.Connection, existing_tables: set[str]) -> None:
    if "category_images" not in existing_tables:
        op.create_table(
            "category_images",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("category_id", sa.Integer(), nullable=False),
            sa.Column("storage_key", sa.String(), nullable=False),
            sa.Column("original_filename", sa.String(), nullable=False),
            sa.Column("content_type", sa.String(), nullable=False),
            sa.Column("size_bytes", sa.Integer(), nullable=False),
            sa.Column("is_primary", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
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
            sa.ForeignKeyConstraint(["category_id"], ["categories.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("storage_key"),
        )
        op.create_index("ix_category_images_id", "category_images", ["id"], unique=False)
        op.create_index(
            "ix_category_images_category_id",
            "category_images",
            ["category_id"],
            unique=False,
        )

    where_clause = "is_primary IS TRUE" if bind.dialect.name == "postgresql" else "is_primary = 1"
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_category_images_one_primary "
        f"ON category_images (category_id) WHERE {where_clause}"
    )


def _backfill_categories_and_items(bind: sa.Connection) -> None:
    inspector = sa.inspect(bind)
    if "items" not in inspector.get_table_names():
        return

    existing_cats = bind.execute(
        sa.text("SELECT id, name, slug FROM categories ORDER BY id ASC")
    ).fetchall()
    categories_by_lower: dict[str, int] = {
        row.name.strip().lower(): row.id for row in existing_cats if row.name
    }
    used_slugs: set[str] = {row.slug for row in existing_cats if row.slug}

    items = bind.execute(
        sa.text("SELECT id, category, category_id FROM items WHERE category IS NOT NULL ORDER BY id ASC")
    ).fetchall()

    for item in items:
        if item.category_id is not None:
            continue
        trimmed = item.category.strip()
        if not trimmed:
            continue

        key = trimmed.lower()
        category_id = categories_by_lower.get(key)
        if category_id is None:
            base_slug = _slugify(trimmed)
            candidate_slug = base_slug
            suffix = 2
            while candidate_slug in used_slugs:
                candidate_slug = f"{base_slug}-{suffix}"
                suffix += 1
            used_slugs.add(candidate_slug)

            bind.execute(
                sa.text("INSERT INTO categories (name, slug) VALUES (:name, :slug)"),
                {"name": trimmed, "slug": candidate_slug},
            )
            category_id = bind.execute(
                sa.text("SELECT id FROM categories WHERE lower(name) = :key ORDER BY id ASC LIMIT 1"),
                {"key": key},
            ).scalar_one()
            categories_by_lower[key] = category_id

        bind.execute(
            sa.text("UPDATE items SET category_id = :cat_id WHERE id = :item_id AND category_id IS NULL"),
            {"cat_id": category_id, "item_id": item.id},
        )


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    _create_categories_table(bind, existing_tables)
    _add_items_category_id(bind, inspector, existing_tables)
    _create_product_images_table(bind, existing_tables)
    _create_category_images_table(bind, existing_tables)
    _backfill_categories_and_items(bind)


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    if "category_images" in existing_tables:
        op.drop_table("category_images")

    if "product_images" in existing_tables:
        op.drop_table("product_images")

    if "items" in existing_tables:
        item_columns = {col["name"] for col in inspector.get_columns("items")}
        if "category_id" in item_columns:
            fk_names = {fk["name"] for fk in inspector.get_foreign_keys("items") if fk.get("name")}
            idx_names = {idx["name"] for idx in inspector.get_indexes("items") if idx.get("name")}
            with op.batch_alter_table("items") as batch_op:
                if "fk_items_category_id_categories" in fk_names:
                    batch_op.drop_constraint("fk_items_category_id_categories", type_="foreignkey")
                if "ix_items_category_id" in idx_names:
                    batch_op.drop_index("ix_items_category_id")
                batch_op.drop_column("category_id")

    if "categories" in existing_tables:
        op.drop_table("categories")
