"""Real PostgreSQL integration tests for FOR UPDATE row-locking concurrency on cart and checkout.

Safeguards:
    The ``pg_env`` fixture resets the target database schema via
    ``DROP SCHEMA public CASCADE``. To protect live/production databases, both
    ``TEST_POSTGRES_URL`` (pointing to an explicitly named test database such as
    ``*_test``) and ``JUGNU_ALLOW_TEST_DB_RESET=1`` are required before any
    connection is opened. This module never falls back to ``DATABASE_URL``.

Safe command (using an isolated disposable PostgreSQL container):
    docker run -d --rm --name jugnu-concurrency-test-pg \\
      -e POSTGRES_USER=postgres -e POSTGRES_PASSWORD=testpass -e POSTGRES_DB=jugnu_test \\
      -p 127.0.0.1:15432:5432 postgres:16-alpine
    TEST_POSTGRES_URL="postgresql+asyncpg://postgres:testpass@127.0.0.1:15432/jugnu_test" \\
      JUGNU_ALLOW_TEST_DB_RESET=1 pytest tests/integration/test_postgres_concurrency.py -v
    docker rm -f jugnu-concurrency-test-pg
"""

import asyncio
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import func, select, text
from sqlalchemy.engine.url import make_url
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

TEST_URL_ENV_VAR = "TEST_POSTGRES_URL"
ALLOW_RESET_ENV_VAR = "JUGNU_ALLOW_TEST_DB_RESET"
REPO_ROOT = Path(__file__).resolve().parents[2]

_FORBIDDEN_EXACT_DB_NAMES = frozenset(
    {
        "postgres",
        "template0",
        "template1",
        "jugnuarts",
        "jugnu",
        "app",
        "main",
        "defaultdb",
    }
)
_FORBIDDEN_DB_TOKENS = frozenset(
    {
        "prod",
        "production",
        "live",
        "staging",
        "stage",
        "prd",
        "uat",
        "primary",
        "master",
        "release",
    }
)

requires_test_postgres_url = pytest.mark.skipif(
    not os.getenv(TEST_URL_ENV_VAR),
    reason=(
        "Set TEST_POSTGRES_URL and JUGNU_ALLOW_TEST_DB_RESET=1 to execute "
        "real PostgreSQL row-locking concurrency tests."
    ),
)


def validate_disposable_test_postgres_env(
    pg_url: str | None = None,
    *,
    allow_reset: str | None = None,
) -> str:
    """
    Validate explicit reset opt-in and disposable test database URL before creating
    any SQLAlchemy engine or connecting. Never falls back to DATABASE_URL.
    """
    resolved_allow = (
        os.getenv(ALLOW_RESET_ENV_VAR) if allow_reset is None else allow_reset
    )
    if resolved_allow != "1":
        raise RuntimeError(
            f"Refusing to run destructive PostgreSQL test reset (DROP SCHEMA public CASCADE): "
            f"set {ALLOW_RESET_ENV_VAR}=1 explicitly for a disposable test database."
        )

    resolved_url = os.getenv(TEST_URL_ENV_VAR) if pg_url is None else pg_url
    if not resolved_url or not resolved_url.strip():
        raise RuntimeError(
            f"Refusing to run PostgreSQL integration tests: {TEST_URL_ENV_VAR} is not set. "
            "Never fall back to DATABASE_URL."
        )

    cleaned_url = resolved_url.strip()
    try:
        parsed = make_url(cleaned_url)
    except Exception as exc:
        raise RuntimeError(
            f"Invalid {TEST_URL_ENV_VAR}: unable to parse PostgreSQL connection URL."
        ) from exc

    if not parsed.drivername.startswith("postgresql"):
        raise RuntimeError(
            f"Invalid {TEST_URL_ENV_VAR} dialect '{parsed.drivername}': "
            "only PostgreSQL URLs are permitted."
        )

    raw_db_name = (parsed.database or "").strip()
    if not raw_db_name or "/" in raw_db_name or any(ch.isspace() for ch in raw_db_name):
        raise RuntimeError(
            f"Invalid {TEST_URL_ENV_VAR}: target database name '{raw_db_name}' is missing or invalid."
        )

    db_lower = raw_db_name.lower()
    if db_lower in _FORBIDDEN_EXACT_DB_NAMES:
        raise RuntimeError(
            f"Refusing to reset database '{raw_db_name}': non-test/application database name is blocked."
        )

    tokens = [tok for tok in re.split(r"[^a-z0-9]+", db_lower) if tok]
    if any(tok in _FORBIDDEN_DB_TOKENS for tok in tokens) or any(
        bad in db_lower for bad in ("production", "staging", "release")
    ):
        raise RuntimeError(
            f"Refusing to reset database '{raw_db_name}': production/live/staging naming pattern is blocked."
        )

    is_explicit_test_db = (
        db_lower.endswith("_test")
        or db_lower.endswith("-test")
        or db_lower.startswith("test_")
        or db_lower.startswith("test-")
    )
    if not is_explicit_test_db:
        raise RuntimeError(
            f"Refusing to reset database '{raw_db_name}': target database name must clearly "
            "identify a disposable test database (e.g. end with '_test' or start with 'test_')."
        )

    return cleaned_url


def _run_alembic_migrations_sync(pg_url: str) -> None:
    validated_url = validate_disposable_test_postgres_env(pg_url=pg_url)
    env = os.environ.copy()
    env["DATABASE_URL"] = validated_url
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
    pg_url = validate_disposable_test_postgres_env()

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


@requires_test_postgres_url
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


@requires_test_postgres_url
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


@requires_test_postgres_url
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


@requires_test_postgres_url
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


@pytest.mark.asyncio
async def test_pg_env_rejects_missing_opt_in_before_connection_or_reset(monkeypatch):
    """Missing JUGNU_ALLOW_TEST_DB_RESET=1 must fail before engine creation or SQL execution."""
    monkeypatch.setenv(
        TEST_URL_ENV_VAR,
        "postgresql+asyncpg://postgres:testpass@127.0.0.1:15432/jugnu_test",
    )
    monkeypatch.delenv(ALLOW_RESET_ENV_VAR, raising=False)

    engine_calls = []
    migration_calls = []
    monkeypatch.setattr(
        sys.modules[__name__],
        "create_async_engine",
        lambda *args, **kwargs: engine_calls.append((args, kwargs)),
    )
    monkeypatch.setattr(
        sys.modules[__name__],
        "_run_alembic_migrations_sync",
        lambda *args, **kwargs: migration_calls.append((args, kwargs)),
    )

    gen = pg_env.__wrapped__()
    with pytest.raises(RuntimeError, match=ALLOW_RESET_ENV_VAR):
        await gen.__anext__()

    assert engine_calls == []
    assert migration_calls == []

    # Non-'1' opt-in values must also be rejected before engine creation
    monkeypatch.setenv(ALLOW_RESET_ENV_VAR, "true")
    gen_false = pg_env.__wrapped__()
    with pytest.raises(RuntimeError, match=ALLOW_RESET_ENV_VAR):
        await gen_false.__anext__()

    assert engine_calls == []
    assert migration_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "unsafe_url",
    [
        "postgresql+asyncpg://jugnuartsadmin:secret@localhost:5432/jugnuarts",
        "postgresql+asyncpg://postgres:secret@localhost:5432/postgres",
        "postgresql+asyncpg://postgres:secret@localhost:5432/prod",
        "postgresql+asyncpg://postgres:secret@localhost:5432/production",
        "postgresql+asyncpg://postgres:secret@localhost:5432/jugnu_prod",
        "postgresql+asyncpg://postgres:secret@localhost:5432/jugnu_live",
        "postgresql+asyncpg://postgres:secret@localhost:5432/prod_test",
        "postgresql+asyncpg://postgres:secret@localhost:5432/live_test",
        "postgresql+asyncpg://postgres:secret@localhost:5432/production_test",
        "postgresql+asyncpg://postgres:secret@localhost:5432/staging_test",
        "postgresql+asyncpg://postgres:secret@localhost:5432/template1",
        "postgresql+asyncpg://postgres:secret@localhost:5432/",
        "sqlite+aiosqlite:///test.db",
    ],
)
async def test_pg_env_rejects_production_or_non_test_db_before_connection(
    monkeypatch, unsafe_url: str
):
    """Production, live, default, or ambiguous database URLs must fail before connecting."""
    monkeypatch.setenv(ALLOW_RESET_ENV_VAR, "1")
    monkeypatch.setenv(TEST_URL_ENV_VAR, unsafe_url)

    engine_calls = []
    migration_calls = []
    monkeypatch.setattr(
        sys.modules[__name__],
        "create_async_engine",
        lambda *args, **kwargs: engine_calls.append((args, kwargs)),
    )
    monkeypatch.setattr(
        sys.modules[__name__],
        "_run_alembic_migrations_sync",
        lambda *args, **kwargs: migration_calls.append((args, kwargs)),
    )

    gen = pg_env.__wrapped__()
    with pytest.raises(RuntimeError):
        await gen.__anext__()

    assert engine_calls == []
    assert migration_calls == []


@pytest.mark.asyncio
async def test_pg_env_never_falls_back_to_database_url(monkeypatch):
    """Unset TEST_POSTGRES_URL must fail immediately even if DATABASE_URL points to a test DB."""
    monkeypatch.setenv(ALLOW_RESET_ENV_VAR, "1")
    monkeypatch.delenv(TEST_URL_ENV_VAR, raising=False)
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+asyncpg://postgres:testpass@127.0.0.1:15432/jugnu_test",
    )

    engine_calls = []
    monkeypatch.setattr(
        sys.modules[__name__],
        "create_async_engine",
        lambda *args, **kwargs: engine_calls.append((args, kwargs)),
    )

    gen = pg_env.__wrapped__()
    with pytest.raises(RuntimeError, match=TEST_URL_ENV_VAR):
        await gen.__anext__()

    assert engine_calls == []


@pytest.mark.asyncio
async def test_pg_env_accepts_dedicated_test_database_with_explicit_opt_in(monkeypatch):
    """Dedicated *_test database with JUGNU_ALLOW_TEST_DB_RESET=1 passes validation and runs setup."""
    test_url = "postgresql+asyncpg://postgres:testpass@127.0.0.1:15432/jugnu_test"
    monkeypatch.setenv(TEST_URL_ENV_VAR, test_url)
    monkeypatch.setenv(ALLOW_RESET_ENV_VAR, "1")

    # Verify other safe test naming variants are accepted too
    assert validate_disposable_test_postgres_env(
        "postgresql+asyncpg://postgres:testpass@127.0.0.1:15432/jugnuarts_test",
        allow_reset="1",
    ).endswith("/jugnuarts_test")
    assert validate_disposable_test_postgres_env(
        "postgresql+asyncpg://postgres:testpass@127.0.0.1:15432/test_jugnu",
        allow_reset="1",
    ).endswith("/test_jugnu")
    assert validate_disposable_test_postgres_env(
        "postgresql+asyncpg://postgres:testpass@127.0.0.1:15432/product_test",
        allow_reset="1",
    ).endswith("/product_test")

    executed_sql: list[str] = []
    migrated_urls: list[str] = []
    disposed_count = 0

    class FakeBeginCtx:
        async def __aenter__(self):
            return SimpleNamespace(
                execute=AsyncMock(side_effect=lambda stmt: executed_sql.append(str(stmt)))
            )

        async def __aexit__(self, exc_type, exc, tb):
            return False

    class FakeEngine:
        def begin(self):
            return FakeBeginCtx()

        async def dispose(self):
            nonlocal disposed_count
            disposed_count += 1

    created_urls: list[str] = []

    def fake_create_async_engine(url, **kwargs):
        created_urls.append(url)
        return FakeEngine()

    monkeypatch.setattr(sys.modules[__name__], "create_async_engine", fake_create_async_engine)
    monkeypatch.setattr(
        sys.modules[__name__],
        "_run_alembic_migrations_sync",
        lambda url: migrated_urls.append(url),
    )
    monkeypatch.setattr(
        sys.modules[__name__],
        "async_sessionmaker",
        lambda **kwargs: "fake_session_factory",
    )

    gen = pg_env.__wrapped__()
    session_factory, engine = await gen.__anext__()
    try:
        assert session_factory == "fake_session_factory"
        assert isinstance(engine, FakeEngine)
        assert created_urls == [test_url, test_url]
        assert executed_sql == ["DROP SCHEMA public CASCADE", "CREATE SCHEMA public"]
        assert migrated_urls == [test_url]
    finally:
        await gen.aclose()

    assert disposed_count == 2
