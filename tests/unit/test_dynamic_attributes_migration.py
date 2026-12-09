"""Unit tests for the dynamic product attributes Alembic migration and DB-level constraints."""

import importlib.util
from pathlib import Path

import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
    create_engine,
    event,
    text,
)
from sqlalchemy.exc import IntegrityError

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_attributes_migration():
    migration_path = (
        REPO_ROOT
        / "alembic"
        / "versions"
        / "i7d8e9f0a1b2_add_dynamic_product_attributes.py"
    )
    spec = importlib.util.spec_from_file_location("i7d8e9f0a1b2_migration", migration_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _create_pre_attribute_schema(engine):
    metadata = MetaData()
    Table("users", metadata, Column("id", Integer, primary_key=True), Column("email", String))
    Table("categories", metadata, Column("id", Integer, primary_key=True), Column("name", String))
    Table(
        "items",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("name", String),
        Column("price", Float),
        Column("stock", Integer),
        Column("category", String),
        Column("category_id", Integer, ForeignKey("categories.id")),
        Column("is_featured", Boolean),
        Column("created_at", DateTime),
    )
    Table(
        "cart_items",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("user_id", Integer, ForeignKey("users.id")),
        Column("item_id", Integer, ForeignKey("items.id")),
        Column("quantity", Integer),
        Column("created_at", DateTime),
    )
    Table(
        "orders",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("user_id", Integer, ForeignKey("users.id")),
        Column("total_price", Float),
        Column("status", String),
        Column("created_at", DateTime),
    )
    Table(
        "order_items",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("order_id", Integer, ForeignKey("orders.id")),
        Column("item_name", String),
        Column("item_id", Integer, ForeignKey("items.id")),
        Column("quantity", Integer),
        Column("price_at_time_of_purchase", Float),
    )
    metadata.create_all(engine)


def test_migration_upgrade_constraints_cascades_defaults_and_downgrade(tmp_path):
    db_file = tmp_path / "dynamic_attrs_migration.db"
    engine = create_engine(f"sqlite:///{db_file}")

    @event.listens_for(engine, "connect")
    def _enable_fk(dbapi_conn, _conn_record):
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    _create_pre_attribute_schema(engine)

    with engine.begin() as conn:
        conn.execute(text("INSERT INTO users (id, email) VALUES (1, 'buyer@example.com')"))
        conn.execute(text("INSERT INTO categories (id, name) VALUES (1, 'Decor')"))
        conn.execute(
            text(
                "INSERT INTO items (id, name, price, stock, category, category_id, is_featured) "
                "VALUES (1001, 'Decorative Candle', 500.0, 10, 'Decor', 1, 0), "
                "(1002, 'Brass Lamp', 800.0, 5, 'Decor', 1, 1)"
            )
        )
        conn.execute(
            text("INSERT INTO cart_items (id, user_id, item_id, quantity) VALUES (1, 1, 1001, 2)")
        )
        conn.execute(
            text("INSERT INTO orders (id, user_id, total_price, status) VALUES (1, 1, 500.0, 'Pending')")
        )
        conn.execute(
            text(
                "INSERT INTO order_items (id, order_id, item_name, item_id, quantity, price_at_time_of_purchase) "
                "VALUES (1, 1, 'Decorative Candle', 1001, 1, 500.0)"
            )
        )

    migration = _load_attributes_migration()
    with engine.begin() as conn:
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            migration.upgrade()
            # Idempotent re-run must succeed cleanly
            migration.upgrade()

    with engine.connect() as conn:
        tables = set(
            conn.execute(text("SELECT name FROM sqlite_master WHERE type = 'table'")).scalars().all()
        )
        assert {
            "attribute_master",
            "attribute_master_values",
            "product_attribute_values",
            "cart_items",
            "order_items",
            "items",
        }.issubset(tables)

        # Existing cart_items & order_items get backward-compatible '[]' default
        cart_row = conn.execute(text("SELECT selected_attributes FROM cart_items WHERE id = 1")).scalar_one()
        order_row = conn.execute(text("SELECT selected_attributes FROM order_items WHERE id = 1")).scalar_one()
        assert cart_row == "[]"
        assert order_row == "[]"

    # Verify DB-level defaults, check constraints, unique indexes, composite FK, and ON DELETE CASCADE
    with engine.begin() as conn:
        # DB-level default is_active = TRUE
        conn.execute(
            text("INSERT INTO attribute_master (id, attribute_name, type) VALUES (1, 'Color', 'DROPDOWN')")
        )
        conn.execute(
            text("INSERT INTO attribute_master (id, attribute_name, type) VALUES (2, 'Message', 'TEXTBOX')")
        )
        assert conn.execute(text("SELECT is_active FROM attribute_master WHERE id = 1")).scalar_one() == 1

        # Invalid type rejected by DB check constraint
        with pytest.raises(IntegrityError):
            with conn.begin_nested():
                conn.execute(
                    text("INSERT INTO attribute_master (id, attribute_name, type) VALUES (3, 'Invalid', 'CHECKBOX')")
                )

        # Case-insensitive unique attribute_name
        with pytest.raises(IntegrityError):
            with conn.begin_nested():
                conn.execute(
                    text("INSERT INTO attribute_master (id, attribute_name, type) VALUES (4, 'color', 'DROPDOWN')")
                )

        # DB-level default is_active = TRUE on attribute_master_values
        conn.execute(
            text("INSERT INTO attribute_master_values (id, attribute_master_id, value) VALUES (10, 1, 'Red'), (11, 1, 'Blue')")
        )
        assert conn.execute(text("SELECT is_active FROM attribute_master_values WHERE id = 10")).scalar_one() == 1

        # Case-insensitive unique value per attribute
        with pytest.raises(IntegrityError):
            with conn.begin_nested():
                conn.execute(
                    text("INSERT INTO attribute_master_values (id, attribute_master_id, value) VALUES (12, 1, 'red')")
                )

        # Valid product mappings (DROPDOWN + TEXTBOX NULL)
        conn.execute(
            text("INSERT INTO product_attribute_values (id, product_id, attribute_master_id, value_id) VALUES (1, 1001, 1, 10)")
        )
        conn.execute(
            text("INSERT INTO product_attribute_values (id, product_id, attribute_master_id, value_id) VALUES (2, 1001, 2, NULL)")
        )
        conn.execute(
            text("INSERT INTO product_attribute_values (id, product_id, attribute_master_id, value_id) VALUES (3, 1002, 1, 11)")
        )

        # Duplicate non-null mapping rejected at DB level
        with pytest.raises(IntegrityError):
            with conn.begin_nested():
                conn.execute(
                    text("INSERT INTO product_attribute_values (product_id, attribute_master_id, value_id) VALUES (1001, 1, 10)")
                )

        # Duplicate NULL (TEXTBOX) mapping rejected at DB level
        with pytest.raises(IntegrityError):
            with conn.begin_nested():
                conn.execute(
                    text("INSERT INTO product_attribute_values (product_id, attribute_master_id, value_id) VALUES (1001, 2, NULL)")
                )

        # Value belonging to different attribute rejected at DB level via composite FK
        conn.execute(
            text("INSERT INTO attribute_master (id, attribute_name, type) VALUES (5, 'Size', 'DISPLAY_ONLY')")
        )
        conn.execute(
            text("INSERT INTO attribute_master_values (id, attribute_master_id, value) VALUES (20, 5, '12 Inches')")
        )
        with pytest.raises(IntegrityError):
            with conn.begin_nested():
                conn.execute(
                    text("INSERT INTO product_attribute_values (product_id, attribute_master_id, value_id) VALUES (1001, 1, 20)")
                )

        # Cascade delete: deleting product 1002 removes mapping 3
        conn.execute(text("DELETE FROM items WHERE id = 1002"))
        assert conn.execute(text("SELECT count(*) FROM product_attribute_values WHERE product_id = 1002")).scalar_one() == 0

        # Cascade delete: deleting value 10 removes mapping 1
        conn.execute(text("DELETE FROM attribute_master_values WHERE id = 10"))
        assert conn.execute(text("SELECT count(*) FROM product_attribute_values WHERE id = 1")).scalar_one() == 0

        # Cascade delete: deleting attribute 5 removes value 20; deleting attribute 2 removes mapping 2
        conn.execute(text("DELETE FROM attribute_master WHERE id = 5"))
        assert conn.execute(text("SELECT count(*) FROM attribute_master_values WHERE id = 20")).scalar_one() == 0
        conn.execute(text("DELETE FROM attribute_master WHERE id = 2"))
        assert conn.execute(text("SELECT count(*) FROM product_attribute_values WHERE id = 2")).scalar_one() == 0

    # Downgrade cleanly removes attribute tables and selected_attributes columns while preserving existing tables
    with engine.begin() as conn:
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            migration.downgrade()

    with engine.connect() as conn:
        tables_after = set(
            conn.execute(text("SELECT name FROM sqlite_master WHERE type = 'table'")).scalars().all()
        )
        assert "attribute_master" not in tables_after
        assert "attribute_master_values" not in tables_after
        assert "product_attribute_values" not in tables_after
        assert {"users", "categories", "items", "cart_items", "orders", "order_items"}.issubset(tables_after)

        cart_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(cart_items)")).fetchall()}
        order_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(order_items)")).fetchall()}
        assert "selected_attributes" not in cart_cols
        assert "selected_attributes" not in order_cols
        assert conn.execute(text("SELECT count(*) FROM cart_items")).scalar_one() == 1
        assert conn.execute(text("SELECT count(*) FROM order_items")).scalar_one() == 1

    engine.dispose()
