"""Real PostgreSQL integration tests for FOR UPDATE row-locking concurrency on cart and checkout."""

import asyncio
import os
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.auth.hashing import hash_password
from src.auth.jwt_handler import create_access_token
from src.database import get_db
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
from src.services import locking

TEST_POSTGRES_URL = os.getenv("TEST_POSTGRES_URL")
REPO_ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.skipif(
    not TEST_POSTGRES_URL,
    reason="Set TEST_POSTGRES_URL to execute real PostgreSQL row-locking concurrency tests.",
)


def _run_alembic_migrations_sync(pg_url: str) -> None:
    env = os.environ.copy()
    env["DATABASE_URL"] = pg_url
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"Alembic upgrade head failed on PostgreSQL:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        )


@pytest_asyncio.fixture
async def pg_env():
    assert TEST_POSTGRES_URL is not None
    pg_url = TEST_POSTGRES_URL
    engine = create_async_engine(pg_url, pool_size=10, max_overflow=10)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
    await engine.dispose()

    await asyncio.to_thread(_run_alembic_migrations_sync, pg_url)

    engine = create_async_engine(pg_url, pool_size=10, max_overflow=10)
    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        autoflush=False,
        autocommit=False,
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


async def _seed_pg_users_and_products(session_factory):
    async with session_factory() as db:
        user_a = User(
            email="alice@example.com",
            hashed_password=hash_password("pass-a"),
            Name="Alice",
            Phone_Number="7771110001",
            is_admin=False,
        )
        user_b = User(
            email="bob@example.com",
            hashed_password=hash_password("pass-b"),
            Name="Bob",
            Phone_Number="7771110002",
            is_admin=False,
        )
        item_one = Item(
            name="Single Stock Vase",
            description="Limited hand-painted vase",
            price=500.0,
            stock=1,
            category="Pottery",
            is_featured=True,
        )
        item_two = Item(
            name="Limited Brass Diya",
            description="Artisan diya",
            price=300.0,
            stock=1,
            category="Decor",
            is_featured=False,
        )
        attr_color = AttributeMaster(attribute_name="Color", type="DROPDOWN", is_active=True)
        attr_msg = AttributeMaster(attribute_name="Message", type="TEXTBOX", is_active=True)
        db.add_all([user_a, user_b, item_one, item_two, attr_color, attr_msg])
        await db.flush()

        val_red = AttributeMasterValue(attribute_master_id=attr_color.id, value="Red", is_active=True)
        val_black = AttributeMasterValue(attribute_master_id=attr_color.id, value="Black", is_active=True)
        db.add_all([val_red, val_black])
        await db.flush()

        db.add_all(
            [
                ProductAttributeValue(product_id=item_one.id, attribute_master_id=attr_color.id, value_id=val_red.id),
                ProductAttributeValue(product_id=item_one.id, attribute_master_id=attr_color.id, value_id=val_black.id),
                ProductAttributeValue(product_id=item_one.id, attribute_master_id=attr_msg.id, value_id=None),
            ]
        )
        await db.commit()
        await db.refresh(user_a)
        await db.refresh(user_b)
        await db.refresh(item_one)
        await db.refresh(item_two)
        await db.refresh(attr_color)
        await db.refresh(attr_msg)
        await db.refresh(val_red)
        await db.refresh(val_black)

    return {
        "user_a": user_a,
        "user_b": user_b,
        "headers_a": {"Authorization": f"Bearer {create_access_token({'email': user_a.email, 'is_admin': False})}"},
        "headers_b": {"Authorization": f"Bearer {create_access_token({'email': user_b.email, 'is_admin': False})}"},
        "item_one": item_one,
        "item_two": item_two,
        "attr_color": attr_color,
        "attr_msg": attr_msg,
        "val_red": val_red,
        "val_black": val_black,
    }


@pytest.mark.asyncio
async def test_pg_concurrent_checkout_two_users_stock_one_allows_only_one_success(pg_env):
    session_factory, _ = pg_env
    ctx = await _seed_pg_users_and_products(session_factory)
    item_one = ctx["item_one"]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        # Both users add the last item (stock=1) with different attributes
        assert (
            await client.post(
                "/cart/",
                json={
                    "item_id": item_one.id,
                    "quantity": 1,
                    "selected_attributes": [{"attribute_id": ctx["attr_color"].id, "value_id": ctx["val_red"].id}],
                },
                headers=ctx["headers_a"],
            )
        ).status_code == 201
        assert (
            await client.post(
                "/cart/",
                json={
                    "item_id": item_one.id,
                    "quantity": 1,
                    "selected_attributes": [{"attribute_id": ctx["attr_color"].id, "value_id": ctx["val_black"].id}],
                },
                headers=ctx["headers_b"],
            )
        ).status_code == 201

        # Fire simultaneous checkouts against PostgreSQL
        resp_a, resp_b = await asyncio.gather(
            client.post("/orders/", headers=ctx["headers_a"]),
            client.post("/orders/", headers=ctx["headers_b"]),
        )

    statuses = sorted([resp_a.status_code, resp_b.status_code])
    assert statuses == [201, 400]

    loser = resp_a if resp_a.status_code == 400 else resp_b
    winner = resp_a if resp_a.status_code == 201 else resp_b
    assert "Insufficient stock" in loser.json()["detail"]
    assert len(winner.json()["items"]) == 1

    async with session_factory() as db:
        db_item = (await db.execute(select(Item).where(Item.id == item_one.id))).scalar_one()
        assert db_item.stock == 0
        orders = (await db.execute(select(Order))).scalars().all()
        assert len(orders) == 1
        loser_user_id = ctx["user_a"].id if winner is resp_b else ctx["user_b"].id
        winner_user_id = ctx["user_a"].id if winner is resp_a else ctx["user_b"].id
        assert (
            await db.execute(select(func.count()).select_from(CartItem).where(CartItem.user_id == winner_user_id))
        ).scalar_one() == 0
        assert (
            await db.execute(select(func.count()).select_from(CartItem).where(CartItem.user_id == loser_user_id))
        ).scalar_one() == 1


@pytest.mark.asyncio
async def test_pg_row_lock_blocks_second_checkout_while_first_holds_item_lock(pg_env):
    """Explicitly hold an external PostgreSQL FOR UPDATE lock on Item row while Request 2 runs."""
    session_factory, _ = pg_env
    ctx = await _seed_pg_users_and_products(session_factory)
    item_one = ctx["item_one"]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        assert (
            await client.post(
                "/cart/",
                json={"item_id": item_one.id, "quantity": 1},
                headers=ctx["headers_b"],
            )
        ).status_code == 201

    # Session 1 locks Item row with FOR UPDATE, decrements stock to 0, but hasn't committed yet
    async with session_factory() as locker_db:
        locked_item = (
            await locker_db.execute(
                select(Item).where(Item.id == item_one.id).with_for_update()
            )
        ).scalar_one()
        assert locked_item.stock == 1

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            checkout_task = asyncio.create_task(client.post("/orders/", headers=ctx["headers_b"]))
            # Give Bob's request time to reach SELECT ... FOR UPDATE on items and verify it is blocked
            await asyncio.sleep(0.25)
            assert not checkout_task.done()

            # Check pg_stat_activity shows Bob's transaction waiting on a PostgreSQL lock
            async with session_factory() as observer_db:
                waiting_locks = (
                    await observer_db.execute(
                        text(
                            "SELECT count(*) FROM pg_stat_activity "
                            "WHERE wait_event_type = 'Lock' AND state = 'active'"
                        )
                    )
                ).scalar_one()
                assert waiting_locks >= 1

            # Now decrement stock and commit Session 1 -> Bob's checkout unblocks and sees stock=0!
            locked_item.stock = 0
            await locker_db.commit()

            resp_b = await checkout_task
            assert resp_b.status_code == 400
            assert "Insufficient stock" in resp_b.json()["detail"]


@pytest.mark.asyncio
async def test_pg_concurrent_cart_mutation_and_checkout_same_user_preserves_cart_lines(pg_env):
    """Verify User row FOR UPDATE serializes cart mutation + checkout for the same user."""
    session_factory, _ = pg_env
    ctx = await _seed_pg_users_and_products(session_factory)
    item_one = ctx["item_one"]
    item_two = ctx["item_two"]
    user_a = ctx["user_a"]

    # Case 1: Checkout holds User row lock first while POST /cart/ arrives concurrently.
    # POST /cart/ must block until checkout commits, so the newly added item_two is NOT lost.
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        assert (
            await client.post(
                "/cart/",
                json={
                    "item_id": item_one.id,
                    "quantity": 1,
                    "selected_attributes": [{"attribute_id": ctx["attr_color"].id, "value_id": ctx["val_red"].id}],
                },
                headers=ctx["headers_a"],
            )
        ).status_code == 201

    checkout_acquired_lock = asyncio.Event()
    release_checkout = asyncio.Event()
    orig_lock_user = locking.lock_user_for_update
    import src.routers.orders as orders_router

    async def instrumented_order_user_lock(db: AsyncSession, user_id: int) -> None:
        await orig_lock_user(db, user_id)
        if user_id == user_a.id:
            checkout_acquired_lock.set()
            await release_checkout.wait()

    orders_router.lock_user_for_update = instrumented_order_user_lock
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            checkout_task = asyncio.create_task(client.post("/orders/", headers=ctx["headers_a"]))
            await checkout_acquired_lock.wait()

            # Fire POST /cart/ while checkout holds User(A) FOR UPDATE lock
            add_task = asyncio.create_task(
                client.post(
                    "/cart/",
                    json={"item_id": item_two.id, "quantity": 1},
                    headers=ctx["headers_a"],
                )
            )
            await asyncio.sleep(0.25)
            # POST /cart/ MUST be blocked by PostgreSQL on User row lock!
            assert not add_task.done()

            release_checkout.set()
            checkout_resp, add_resp = await asyncio.gather(checkout_task, add_task)

            assert checkout_resp.status_code == 201
            assert add_resp.status_code == 201
            assert len(checkout_resp.json()["items"]) == 1
            assert checkout_resp.json()["items"][0]["item_id"] == item_one.id

            # Cart MUST still contain item_two (NOT silently deleted by checkout cleanup!)
            remaining_cart = (await client.get("/cart/", headers=ctx["headers_a"])).json()
            assert [c["item_id"] for c in remaining_cart] == [item_two.id]
            cart_line_id = remaining_cart[0]["id"]
    finally:
        orders_router.lock_user_for_update = orig_lock_user

    # Case 2: Cart mutation (PUT /cart/items/{id}) acquires User lock first while checkout arrives concurrently.
    # Give item_two stock=2, then PUT updates qty 1 -> 2 while checkout blocks, so checkout MUST order qty 2!
    async with session_factory() as db:
        row_two = (await db.execute(select(Item).where(Item.id == item_two.id))).scalar_one()
        row_two.stock = 2
        await db.commit()

    import src.routers.cart as cart_router

    put_acquired_lock = asyncio.Event()
    release_put = asyncio.Event()

    async def instrumented_cart_user_lock(db: AsyncSession, user_id: int) -> None:
        await orig_lock_user(db, user_id)
        if user_id == user_a.id:
            put_acquired_lock.set()
            await release_put.wait()

    cart_router.lock_user_for_update = instrumented_cart_user_lock
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            put_task = asyncio.create_task(
                client.put(
                    f"/cart/items/{cart_line_id}",
                    json={"quantity": 2},
                    headers=ctx["headers_a"],
                )
            )
            await put_acquired_lock.wait()

            checkout_task_2 = asyncio.create_task(client.post("/orders/", headers=ctx["headers_a"]))
            await asyncio.sleep(0.25)
            # Checkout MUST be blocked on User(A) row lock until PUT commits!
            assert not checkout_task_2.done()

            release_put.set()
            put_resp, checkout_resp_2 = await asyncio.gather(put_task, checkout_task_2)
            assert put_resp.status_code == 200
            assert checkout_resp_2.status_code == 201
            assert checkout_resp_2.json()["items"][0]["quantity"] == 2
    finally:
        cart_router.lock_user_for_update = orig_lock_user


@pytest.mark.asyncio
async def test_pg_concurrent_multi_item_reverse_order_checkout_no_deadlock_and_cart_merge_rules(pg_env):
    session_factory, _ = pg_env
    ctx = await _seed_pg_users_and_products(session_factory)
    item_one = ctx["item_one"]
    item_two = ctx["item_two"]

    # Give stock=2 to item_one and item_two for testing both attribute merge/split and multi-item locking
    async with session_factory() as db:
        for iid in (item_one.id, item_two.id):
            row = (await db.execute(select(Item).where(Item.id == iid))).scalar_one()
            row.stock = 2
        await db.commit()

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        # Test attribute merge & separate cart lines on PostgreSQL JSONB
        line1 = await client.post(
            "/cart/",
            json={
                "item_id": item_one.id,
                "quantity": 1,
                "selected_attributes": [
                    {"attribute_id": ctx["attr_color"].id, "value_id": ctx["val_red"].id},
                    {"attribute_id": ctx["attr_msg"].id, "text_value": "Hello"},
                ],
            },
            headers=ctx["headers_a"],
        )
        # Identical normalized selection in reversed order merges quantity -> 2
        line1_merged = await client.post(
            "/cart/",
            json={
                "item_id": item_one.id,
                "quantity": 1,
                "selected_attributes": [
                    {"attribute_id": ctx["attr_msg"].id, "text_value": "  Hello  "},
                    {"attribute_id": ctx["attr_color"].id, "value_id": ctx["val_red"].id},
                ],
            },
            headers=ctx["headers_a"],
        )
        assert line1.status_code == 201 and line1_merged.status_code == 201
        assert line1_merged.json()["id"] == line1.json()["id"]
        assert line1_merged.json()["quantity"] == 2

        # Separate line for item_two on User A (added in order item_one -> item_two)
        assert (
            await client.post(
                "/cart/",
                json={"item_id": item_two.id, "quantity": 1},
                headers=ctx["headers_a"],
            )
        ).status_code == 201

        # User B adds in REVERSE item ID order: item_two -> item_one (separate attribute lines)
        assert (
            await client.post(
                "/cart/",
                json={"item_id": item_two.id, "quantity": 1},
                headers=ctx["headers_b"],
            )
        ).status_code == 201
        assert (
            await client.post(
                "/cart/",
                json={
                    "item_id": item_one.id,
                    "quantity": 1,
                    "selected_attributes": [{"attribute_id": ctx["attr_color"].id, "value_id": ctx["val_black"].id}],
                },
                headers=ctx["headers_b"],
            )
        ).status_code == 201

        # Concurrent multi-item checkout: item_one stock=2, User A wants 2, User B wants 1 -> only 1 succeeds, ZERO deadlock!
        resp_a, resp_b = await asyncio.gather(
            client.post("/orders/", headers=ctx["headers_a"]),
            client.post("/orders/", headers=ctx["headers_b"]),
        )
        assert sorted([resp_a.status_code, resp_b.status_code]) == [201, 400]

        winner = resp_a if resp_a.status_code == 201 else resp_b
        # Verify historical JSONB snapshot preserved in order response
        assert any(
            item["item_id"] == item_one.id and len(item["selected_attributes"]) >= 1
            for item in winner.json()["items"]
        )
