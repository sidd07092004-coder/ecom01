import importlib.util
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Boolean, Column, DateTime, Float, Integer, MetaData, String, Table, create_engine, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import selectinload

from src.auth.hashing import hash_password
from src.auth.jwt_handler import create_access_token
from src.database import Base, get_db
from src.main import app
from src.models import Category, Item, User


REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_categories_migration():
    migration_path = (
        REPO_ROOT / "alembic" / "versions" / "h6c7d8e9f0a1_add_categories_and_image_tables.py"
    )
    spec = importlib.util.spec_from_file_location("h6c7d8e9f0a1_migration", migration_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_creates_categories_backfills_trimmed_case_insensitive_and_downgrades(tmp_path):
    db_file = tmp_path / "legacy_items.db"
    engine = create_engine(f"sqlite:///{db_file}")

    metadata = MetaData()
    Table(
        "users",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("email", String),
        Column("Name", String, nullable=False),
    )
    Table(
        "items",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("name", String),
        Column("description", String),
        Column("price", Float),
        Column("stock", Integer),
        Column("category", String),
        Column("image", String),
        Column("is_featured", Boolean),
        Column("created_at", DateTime),
    )
    metadata.create_all(engine)

    with engine.begin() as conn:
        conn.execute(text('INSERT INTO users (id, email, "Name") VALUES (1, \'a@b.com\', \'Admin\')'))
        conn.execute(
            text(
                "INSERT INTO items (id, name, description, price, stock, category, image, is_featured) VALUES "
                "(1, 'Kurta', 'Silk', 50.0, 5, 'Clothing', 'https://legacy.example/1.jpg', 0), "
                "(2, 'Scarf', 'Cotton', 20.0, 3, 'clothing', NULL, 0), "
                "(3, 'Shawl', 'Wool', 80.0, 2, ' Clothing ', NULL, 1), "
                "(4, 'Lamp', 'Brass', 100.0, 4, 'Decor', NULL, 0), "
                "(5, 'Uncategorized', 'Misc', 10.0, 1, '   ', NULL, 0), "
                "(6, 'NullCat', 'Misc', 15.0, 1, NULL, NULL, 0)"
            )
        )

    migration = _load_categories_migration()
    with engine.begin() as conn:
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            migration.upgrade()
            # Confirm idempotent re-run does not duplicate categories
            migration.upgrade()

    with engine.connect() as conn:
        tables = set(
            conn.execute(text("SELECT name FROM sqlite_master WHERE type = 'table'")).scalars().all()
        )
        assert {"categories", "product_images", "category_images", "items", "users"}.issubset(tables)

        categories = conn.execute(text("SELECT id, name, slug FROM categories ORDER BY id")).fetchall()
        assert len(categories) == 2
        assert [(c.name, c.slug) for c in categories] == [
            ("Clothing", "clothing"),
            ("Decor", "decor"),
        ]

        items = conn.execute(
            text("SELECT id, category, category_id FROM items ORDER BY id")
        ).fetchall()
        clothing_id = categories[0].id
        decor_id = categories[1].id
        # Original category strings preserved; trimmed/case-insensitive matched to same category_id
        assert [(r.id, r.category, r.category_id) for r in items] == [
            (1, "Clothing", clothing_id),
            (2, "clothing", clothing_id),
            (3, " Clothing ", clothing_id),
            (4, "Decor", decor_id),
            (5, "   ", None),
            (6, None, None),
        ]

    with engine.begin() as conn:
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            migration.downgrade()

    with engine.connect() as conn:
        tables_after = set(
            conn.execute(text("SELECT name FROM sqlite_master WHERE type = 'table'")).scalars().all()
        )
        assert "categories" not in tables_after
        assert "product_images" not in tables_after
        assert "category_images" not in tables_after
        item_cols = {
            row[1] for row in conn.execute(text("PRAGMA table_info(items)")).fetchall()
        }
        assert "category_id" not in item_cols
        assert conn.execute(text("SELECT count(*) FROM items")).scalar() == 6
        assert conn.execute(text("SELECT count(*) FROM users")).scalar() == 1

    engine.dispose()


@pytest_asyncio.fixture
async def catalog_session_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    async def override_get_db():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    try:
        yield session_factory
    finally:
        app.dependency_overrides.pop(get_db, None)
        await engine.dispose()


async def _seed_admin_and_token(session_factory):
    async with session_factory() as db:
        admin = User(
            email="admin@example.com",
            hashed_password=hash_password("adminpass"),
            Name="Admin",
            Phone_Number=None,
            is_admin=True,
        )
        db.add(admin)
        await db.commit()
    return create_access_token({"email": "admin@example.com", "is_admin": True})


@pytest.mark.asyncio
async def test_items_create_and_update_synchronize_category_relationship(catalog_session_factory):
    token = await _seed_admin_and_token(catalog_session_factory)
    headers = {"Authorization": f"Bearer {token}"}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        # Create categories through dedicated category management first
        cat_pottery = (
            await client.post("/admin/categories", json={"name": "Pottery"}, headers=headers)
        ).json()
        cat_tableware = (
            await client.post("/admin/categories", json={"name": "Tableware"}, headers=headers)
        ).json()
        pottery_id = cat_pottery["id"]

        # Create products referencing category_id (no implicit category auto-creation)
        p1 = await client.post(
            "/items/",
            json={
                "name": "Blue Vase",
                "description": "Ceramic vase",
                "price": 120.0,
                "stock": 5,
                "category_id": pottery_id,
                "is_featured": True,
            },
            headers=headers,
        )
        p2 = await client.post(
            "/items/",
            json={
                "name": "Clay Bowl",
                "description": "Handmade bowl",
                "price": 60.0,
                "stock": 8,
                "category_id": pottery_id,
                "is_featured": False,
            },
            headers=headers,
        )
        assert p1.status_code == 201
        assert p2.status_code == 201
        assert p1.json()["category_id"] == pottery_id
        assert p2.json()["category_id"] == pottery_id
        assert p1.json()["category_details"]["slug"] == "pottery"
        assert p1.json()["images"] == []
        assert p1.json()["primary_image_url"] is None
        assert p1.json()["image"] is None

        # Updating p2's category_id moves Clay Bowl to Tableware while Pottery keeps Blue Vase
        upd = await client.put(
            f"/items/{p2.json()['id']}",
            json={"category_id": cat_tableware["id"]},
            headers=headers,
        )
        assert upd.status_code == 200
        assert upd.json()["category"] == "Tableware"
        assert upd.json()["category_name"] == "Tableware"
        assert upd.json()["category_id"] == cat_tableware["id"]

        # Product endpoints load authoritative Category data cleanly
        assert (await client.get("/items/products")).status_code == 200
        assert (await client.get("/items/products/categories")).json() == ["Pottery", "Tableware"]
        by_name = await client.get("/items/products/Pottery")
        assert by_name.status_code == 200
        assert [i["name"] for i in by_name.json()] == ["Blue Vase"]
        by_slug = await client.get("/items/products/pottery")
        assert by_slug.status_code == 200
        assert [i["name"] for i in by_slug.json()] == ["Blue Vase"]
        assert (await client.get(f"/items/{p1.json()['id']}")).status_code == 200
        assert (await client.get("/items/homepage/latest")).status_code == 200
        assert (await client.get("/items/homepage/featured")).status_code == 200
        assert (await client.get("/items/admin_stock", headers=headers)).status_code == 200
        assert (await client.get("/admin/products/search?q=tableware", headers=headers)).status_code == 200

    async with catalog_session_factory() as db:
        cats = (
            await db.execute(
                select(Category).options(selectinload(Category.products)).order_by(Category.id)
            )
        ).scalars().all()
        assert [(c.name, [p.name for p in c.products]) for c in cats] == [
            ("Pottery", ["Blue Vase"]),
            ("Tableware", ["Clay Bowl"]),
        ]
        # Verify case-insensitive unique count
        pottery_count = (
            await db.execute(select(func.count()).select_from(Category).where(func.lower(Category.name) == "pottery"))
        ).scalar_one()
        assert pottery_count == 1
