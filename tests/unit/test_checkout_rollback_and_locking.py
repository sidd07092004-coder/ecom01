"""Unit tests for checkout rollback safety, lock query generation, and non-reserving cart behavior."""

from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import event, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.auth.hashing import hash_password
from src.auth.jwt_handler import create_access_token
from src.database import Base, get_db
from src.main import app
from src.models import (
    AttributeMaster,
    AttributeMasterValue,
    CartItem,
    Item,
    Order,
    OrderItem,
    ProductAttributeValue,
    User,
)


@pytest_asyncio.fixture
async def checkout_test_env():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    @event.listens_for(engine.sync_engine, "connect")
    def _enable_fk(dbapi_conn, _conn_record):
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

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
        yield session_factory, engine
    finally:
        app.dependency_overrides.pop(get_db, None)
        await engine.dispose()


async def _seed_two_users_and_items(session_factory):
    async with session_factory() as db:
        u1 = User(
            email="u1@example.com",
            hashed_password=hash_password("pass1"),
            Name="User One",
            Phone_Number="1112223331",
            is_admin=False,
        )
        u2 = User(
            email="u2@example.com",
            hashed_password=hash_password("pass2"),
            Name="User Two",
            Phone_Number="1112223332",
            is_admin=False,
        )
        item1 = Item(
            name="Item One",
            description="First item",
            price=100.0,
            stock=1,
            category="Decor",
        )
        item2 = Item(
            name="Item Two",
            description="Second item",
            price=200.0,
            stock=0,
            category="Decor",
        )
        attr = AttributeMaster(attribute_name="Color", type="DROPDOWN", is_active=True)
        db.add_all([u1, u2, item1, item2, attr])
        await db.flush()
        val_red = AttributeMasterValue(attribute_master_id=attr.id, value="Red", is_active=True)
        val_blue = AttributeMasterValue(attribute_master_id=attr.id, value="Blue", is_active=True)
        db.add_all([val_red, val_blue])
        await db.flush()
        db.add_all(
            [
                ProductAttributeValue(product_id=item1.id, attribute_master_id=attr.id, value_id=val_red.id),
                ProductAttributeValue(product_id=item1.id, attribute_master_id=attr.id, value_id=val_blue.id),
            ]
        )
        await db.commit()
        await db.refresh(u1)
        await db.refresh(u2)
        await db.refresh(item1)
        await db.refresh(item2)
        await db.refresh(attr)
        await db.refresh(val_red)
        await db.refresh(val_blue)

    return {
        "u1": u1,
        "u2": u2,
        "u1_headers": {"Authorization": f"Bearer {create_access_token({'email': u1.email, 'is_admin': False})}"},
        "u2_headers": {"Authorization": f"Bearer {create_access_token({'email': u2.email, 'is_admin': False})}"},
        "item1": item1,
        "item2": item2,
        "attr": attr,
        "val_red": val_red,
        "val_blue": val_blue,
    }


@pytest.mark.asyncio
async def test_adding_to_cart_does_not_reserve_inventory_across_users_and_checkout_is_authoritative(
    checkout_test_env,
):
    session_factory, _ = checkout_test_env
    ctx = await _seed_two_users_and_items(session_factory)
    item1 = ctx["item1"]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        # Both users can add item1 (stock=1) to their carts with different attributes
        r1 = await client.post(
            "/cart/",
            json={
                "item_id": item1.id,
                "quantity": 1,
                "selected_attributes": [{"attribute_id": ctx["attr"].id, "value_id": ctx["val_red"].id}],
            },
            headers=ctx["u1_headers"],
        )
        r2 = await client.post(
            "/cart/",
            json={
                "item_id": item1.id,
                "quantity": 1,
                "selected_attributes": [{"attribute_id": ctx["attr"].id, "value_id": ctx["val_blue"].id}],
            },
            headers=ctx["u2_headers"],
        )
        assert r1.status_code == 201
        assert r2.status_code == 201

        # First user checks out -> succeeds and decrements stock to 0
        o1 = await client.post("/orders/", headers=ctx["u1_headers"])
        assert o1.status_code == 201
        assert o1.json()["items"][0]["selected_attributes"][0]["value"] == "Red"

        # Second user checks out -> rejected with insufficient stock; cart remains intact
        o2 = await client.post("/orders/", headers=ctx["u2_headers"])
        assert o2.status_code == 400
        assert "Insufficient stock" in o2.json()["detail"]

        u2_cart = (await client.get("/cart/", headers=ctx["u2_headers"])).json()
        assert len(u2_cart) == 1
        assert u2_cart[0]["selected_attributes"][0]["value"] == "Blue"


@pytest.mark.asyncio
async def test_failed_order_creation_rolls_back_stock_orders_and_preserves_cart(checkout_test_env):
    session_factory, _ = checkout_test_env
    ctx = await _seed_two_users_and_items(session_factory)
    item1 = ctx["item1"]
    item2 = ctx["item2"]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        # Put item1 (stock=1) into cart, then test partial failure when item2 (stock=0) is also in cart
        assert (
            await client.post(
                "/cart/",
                json={"item_id": item1.id, "quantity": 1},
                headers=ctx["u1_headers"],
            )
        ).status_code == 201

        async with session_factory() as db:
            db.add(CartItem(user_id=ctx["u1"].id, item_id=item2.id, quantity=1, selected_attributes=[]))
            await db.commit()

        failed_multi = await client.post("/orders/", headers=ctx["u1_headers"])
        assert failed_multi.status_code == 400
        assert "Insufficient stock" in failed_multi.json()["detail"]

    # Stock of item1 must still be 1, zero orders created, cart untouched
    async with session_factory() as db:
        refreshed_item1 = (await db.execute(select(Item).where(Item.id == item1.id))).scalar_one()
        assert refreshed_item1.stock == 1
        assert (await db.execute(select(func.count()).select_from(Order))).scalar_one() == 0
        assert (await db.execute(select(func.count()).select_from(OrderItem))).scalar_one() == 0
        assert (
            await db.execute(select(func.count()).select_from(CartItem).where(CartItem.user_id == ctx["u1"].id))
        ).scalar_one() == 2

    # Now simulate DB commit failure during checkout (after stock decrement, OrderItem insert, and CartItem delete)
    async with session_factory() as db:
        extra = (await db.execute(select(CartItem).where(CartItem.item_id == item2.id))).scalar_one()
        await db.delete(extra)
        await db.commit()

    rollback_called = False

    async def failing_commit_get_db():
        nonlocal rollback_called
        async with session_factory() as session:
            orig_rollback = session.rollback

            async def tracked_rollback():
                nonlocal rollback_called
                rollback_called = True
                await orig_rollback()

            session.commit = AsyncMock(side_effect=SQLAlchemyError("simulated checkout commit failure"))
            session.rollback = tracked_rollback
            yield session

    app.dependency_overrides[get_db] = failing_commit_get_db
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            resp = await client.post("/orders/", headers=ctx["u1_headers"])
        assert resp.status_code == 500
        assert rollback_called is True
    finally:
        app.dependency_overrides[get_db] = lambda: None
        app.dependency_overrides.pop(get_db, None)

        async def restore_get_db():
            async with session_factory() as session:
                yield session

        app.dependency_overrides[get_db] = restore_get_db

    async with session_factory() as db:
        refreshed_item1 = (await db.execute(select(Item).where(Item.id == item1.id))).scalar_one()
        assert refreshed_item1.stock == 1
        assert (await db.execute(select(func.count()).select_from(Order))).scalar_one() == 0
        assert (await db.execute(select(func.count()).select_from(OrderItem))).scalar_one() == 0
        assert (
            await db.execute(select(func.count()).select_from(CartItem).where(CartItem.user_id == ctx["u1"].id))
        ).scalar_one() == 1


@pytest.mark.asyncio
async def test_locking_sql_clauses_and_read_only_get_cart(checkout_test_env, monkeypatch):
    session_factory, engine = checkout_test_env
    ctx = await _seed_two_users_and_items(session_factory)
    item1 = ctx["item1"]

    recorded_for_update_targets: list[str] = []
    orig_execute = AsyncSession.execute

    async def spy_execute(self, statement, *args, **kwargs):
        for_update_clause = getattr(statement, "_for_update_arg", None)
        if for_update_clause is not None:
            recorded_for_update_targets.append(str(statement))
        return await orig_execute(self, statement, *args, **kwargs)

    monkeypatch.setattr(AsyncSession, "execute", spy_execute)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        # GET /cart/ must remain read-only (no FOR UPDATE)
        assert (await client.get("/cart/", headers=ctx["u1_headers"])).status_code == 200
        assert recorded_for_update_targets == []

        # POST /cart/ acquires FOR UPDATE on User row
        assert (
            await client.post(
                "/cart/",
                json={"item_id": item1.id, "quantity": 1},
                headers=ctx["u1_headers"],
            )
        ).status_code == 201
        assert len(recorded_for_update_targets) == 1
        assert "FROM users" in recorded_for_update_targets[0]

        recorded_for_update_targets.clear()
        # POST /orders/ acquires FOR UPDATE on User row, then on Item rows in ascending Item.id order
        assert (await client.post("/orders/", headers=ctx["u1_headers"])).status_code == 201
        assert len(recorded_for_update_targets) == 2
        assert "FROM users" in recorded_for_update_targets[0]
        assert "FROM items" in recorded_for_update_targets[1]
        assert "ORDER BY items.id ASC" in recorded_for_update_targets[1]
