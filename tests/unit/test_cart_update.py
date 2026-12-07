from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.auth.hashing import hash_password
from src.auth.jwt_handler import create_access_token
from src.database import Base, get_db
from src.main import app
from src.models import CartItem, Category, Item, User


@pytest_asyncio.fixture
async def cart_db_session_factory():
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


async def _seed_user_and_item(session_factory):
    async with session_factory() as db:
        user_a = User(
            email="cartuser@example.com",
            hashed_password=hash_password("pass123"),
            Name="Cart User",
            Phone_Number="5551112222",
            is_admin=False,
        )
        user_b = User(
            email="otheruser@example.com",
            hashed_password=hash_password("pass456"),
            Name="Other User",
            Phone_Number="5553334444",
            is_admin=False,
        )
        cat = Category(name="Electronics", slug="electronics")
        db.add_all([user_a, user_b, cat])
        await db.flush()
        item = Item(
            name="Test Product",
            description="Handcrafted artwork",
            price=99.99,
            stock=10,
            category="Stale Legacy String",
            category_id=cat.id,
            image="https://example.com/image.jpg",
        )
        db.add(item)
        await db.commit()
        await db.refresh(user_a)
        await db.refresh(user_b)
        await db.refresh(item)
        return user_a, user_b, item


@pytest.mark.asyncio
async def test_put_cart_updates_quantity_and_returns_cart_item_in_db(cart_db_session_factory):
    user_a, _, item = await _seed_user_and_item(cart_db_session_factory)
    token = create_access_token({"email": user_a.email, "is_admin": False})
    headers = {"Authorization": f"Bearer {token}"}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        add_resp = await client.post(
            "/cart/",
            json={"item_id": item.id, "quantity": 2},
            headers=headers,
        )
        assert add_resp.status_code == 201
        cart_row_id = add_resp.json()["id"]

        put_resp = await client.put(
            f"/cart/{item.id}",
            json={"quantity": 5},
            headers=headers,
        )
        get_resp = await client.get("/cart/", headers=headers)

    assert put_resp.status_code == 200
    body = put_resp.json()
    assert body == {
        "id": cart_row_id,
        "item_id": item.id,
        "quantity": 5,
        "name": "Test Product",
        "category_id": item.category_id,
        "category": "Electronics",
        "category_name": "Electronics",
        "price": 99.99,
        "image": "https://example.com/image.jpg",
        "primary_image_url": "https://example.com/image.jpg",
        "selected_attributes": [],
    }
    assert get_resp.status_code == 200
    assert get_resp.json() == [body]

    async with cart_db_session_factory() as db:
        stored = (
            await db.execute(
                select(CartItem).where(
                    CartItem.user_id == user_a.id,
                    CartItem.item_id == item.id,
                )
            )
        ).scalars().first()
        assert stored is not None
        assert stored.quantity == 5


@pytest.mark.asyncio
async def test_put_cart_cannot_update_another_users_cart_item(cart_db_session_factory):
    user_a, user_b, item = await _seed_user_and_item(cart_db_session_factory)
    token_a = create_access_token({"email": user_a.email, "is_admin": False})
    token_b = create_access_token({"email": user_b.email, "is_admin": False})

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        await client.post(
            "/cart/",
            json={"item_id": item.id, "quantity": 2},
            headers={"Authorization": f"Bearer {token_a}"},
        )
        resp_b = await client.put(
            f"/cart/{item.id}",
            json={"quantity": 4},
            headers={"Authorization": f"Bearer {token_b}"},
        )

    assert resp_b.status_code == 404
    assert resp_b.json()["detail"] == "Item not found in cart"

    async with cart_db_session_factory() as db:
        stored = (
            await db.execute(select(CartItem).where(CartItem.user_id == user_a.id))
        ).scalars().first()
        assert stored.quantity == 2


@pytest.mark.asyncio
async def test_put_cart_rejects_missing_item_insufficient_stock_and_invalid_quantity(
    cart_db_session_factory,
):
    user_a, _, item = await _seed_user_and_item(cart_db_session_factory)
    token = create_access_token({"email": user_a.email, "is_admin": False})
    headers = {"Authorization": f"Bearer {token}"}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        missing_resp = await client.put(
            f"/cart/{item.id}",
            json={"quantity": 3},
            headers=headers,
        )
        assert missing_resp.status_code == 404

        await client.post(
            "/cart/",
            json={"item_id": item.id, "quantity": 2},
            headers=headers,
        )

        over_stock_resp = await client.put(
            f"/cart/{item.id}",
            json={"quantity": 50},
            headers=headers,
        )
        zero_qty_resp = await client.put(
            f"/cart/{item.id}",
            json={"quantity": 0},
            headers=headers,
        )
        neg_qty_resp = await client.put(
            f"/cart/{item.id}",
            json={"quantity": -2},
            headers=headers,
        )

    assert over_stock_resp.status_code == 400
    assert "Insufficient stock" in over_stock_resp.json()["detail"]
    assert zero_qty_resp.status_code == 400
    assert neg_qty_resp.status_code == 400

    async with cart_db_session_factory() as db:
        stored = (
            await db.execute(select(CartItem).where(CartItem.user_id == user_a.id))
        ).scalars().first()
        assert stored.quantity == 2


@pytest.mark.asyncio
async def test_put_cart_handles_missing_related_product_safely(cart_db_session_factory):
    user_a, _, item = await _seed_user_and_item(cart_db_session_factory)
    async with cart_db_session_factory() as db:
        orphaned = CartItem(user_id=user_a.id, item_id=999999, quantity=1)
        db.add(orphaned)
        await db.commit()

    token = create_access_token({"email": user_a.email, "is_admin": False})

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        resp = await client.put(
            "/cart/999999",
            json={"quantity": 2},
            headers={"Authorization": f"Bearer {token}"},
        )

    assert resp.status_code == 404
    assert resp.json()["detail"] == "Related product not found"


@pytest.mark.asyncio
async def test_put_cart_rolls_back_on_database_commit_error(cart_db_session_factory):
    user_a, _, item = await _seed_user_and_item(cart_db_session_factory)
    async with cart_db_session_factory() as db:
        db.add(CartItem(user_id=user_a.id, item_id=item.id, quantity=2))
        await db.commit()

    rollback_called = False

    async def failing_get_db():
        nonlocal rollback_called
        async with cart_db_session_factory() as session:
            orig_rollback = session.rollback

            async def tracked_rollback():
                nonlocal rollback_called
                rollback_called = True
                await orig_rollback()

            session.commit = AsyncMock(side_effect=SQLAlchemyError("simulated commit failure"))
            session.rollback = tracked_rollback
            yield session

    app.dependency_overrides[get_db] = failing_get_db
    token = create_access_token({"email": user_a.email, "is_admin": False})

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        resp = await client.put(
            f"/cart/{item.id}",
            json={"quantity": 4},
            headers={"Authorization": f"Bearer {token}"},
        )

    assert resp.status_code == 500
    assert rollback_called is True

    async with cart_db_session_factory() as db:
        stored = (
            await db.execute(
                select(CartItem).where(
                    CartItem.user_id == user_a.id,
                    CartItem.item_id == item.id,
                )
            )
        ).scalars().first()
        assert stored.quantity == 2
