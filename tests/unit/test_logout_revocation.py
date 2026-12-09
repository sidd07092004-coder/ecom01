import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from jose import jwt
from sqlalchemy import Boolean, Column, DateTime, Integer, MetaData, String, Table, create_engine, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.auth.hashing import hash_password
from src.auth.jwt_handler import JWT_ALGORITHM, JWT_SECRET_KEY, create_access_token, decode_access_token
from src.database import Base, get_db
from src.main import app
from src.models import RevokedToken, User
from src.routers.auth import cleanup_expired_revoked_tokens


REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest_asyncio.fixture
async def revocation_db_session_factory():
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


async def _create_user(session_factory, *, email: str, password: str, is_admin: bool = False, phone: str = "1234567890"):
    async with session_factory() as db:
        user = User(
            email=email,
            hashed_password=hash_password(password),
            Name="Test User",
            Phone_Number=phone,
            is_admin=is_admin,
            Address="123 Main St",
            City="Delhi",
            State="DL",
            Zip="110001",
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
        return user


@pytest.mark.asyncio
async def test_login_issues_unique_jti_per_session(revocation_db_session_factory):
    await _create_user(
        revocation_db_session_factory,
        email="user@example.com",
        password="secret123",
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        login_one = await client.post(
            "/auth/login",
            json={"email": "user@example.com", "password": "secret123"},
        )
        login_two = await client.post(
            "/auth/login",
            json={"email": "user@example.com", "password": "secret123"},
        )

    assert login_one.status_code == 200
    assert login_two.status_code == 200
    body_one = login_one.json()
    body_two = login_two.json()
    assert set(body_one.keys()) == {"access_token", "token_type", "email", "is_admin"}

    payload_one = decode_access_token(body_one["access_token"])
    payload_two = decode_access_token(body_two["access_token"])
    assert isinstance(payload_one.get("jti"), str) and payload_one["jti"]
    assert isinstance(payload_two.get("jti"), str) and payload_two["jti"]
    assert payload_one["jti"] != payload_two["jti"]


@pytest.mark.asyncio
async def test_logout_revokes_token_across_protected_endpoints(revocation_db_session_factory):
    user = await _create_user(
        revocation_db_session_factory,
        email="user@example.com",
        password="secret123",
        is_admin=False,
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        login_resp = await client.post(
            "/auth/login",
            json={"email": "user@example.com", "password": "secret123"},
        )
        token = login_resp.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        jti = decode_access_token(token)["jti"]

        # Valid before logout
        assert (await client.get("/auth/address", headers=headers)).status_code == 200
        assert (await client.get("/auth/profile/me", headers=headers)).status_code == 200
        assert (await client.get("/cart/", headers=headers)).status_code == 200
        assert (await client.get("/orders/", headers=headers)).status_code == 200

        # Logout revokes current token
        logout_resp = await client.post("/auth/logout", headers=headers)
        assert logout_resp.status_code == 200
        assert logout_resp.json()["message"] == "Logged out successfully. Please discard your token."
        assert token not in logout_resp.text

        # Same token rejected everywhere after logout
        assert (await client.get("/auth/address", headers=headers)).status_code == 401
        assert (await client.get("/auth/profile/me", headers=headers)).status_code == 401
        assert (await client.get("/cart/", headers=headers)).status_code == 401
        assert (await client.post("/cart/", json={"item_id": 1, "quantity": 1}, headers=headers)).status_code == 401
        assert (await client.get("/orders/", headers=headers)).status_code == 401
        assert (await client.post("/auth/logout", headers=headers)).status_code == 401

    # Persisted in DB without storing raw JWT string
    async with revocation_db_session_factory() as db:
        record = (
            await db.execute(select(RevokedToken).where(RevokedToken.jti == jti))
        ).scalars().first()
        assert record is not None
        assert record.user_id == user.id
        assert record.jti == jti
        assert record.jti != token
        assert record.expires_at is not None
        assert record.revoked_at is not None


@pytest.mark.asyncio
async def test_revoked_admin_token_cannot_access_admin_endpoints(revocation_db_session_factory):
    await _create_user(
        revocation_db_session_factory,
        email="admin@example.com",
        password="admin-secret",
        is_admin=True,
        phone="9999999999",
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        login_resp = await client.post(
            "/auth/login",
            json={"email": "admin@example.com", "password": "admin-secret"},
        )
        headers = {"Authorization": f"Bearer {login_resp.json()['access_token']}"}

        assert (await client.get("/admin/users", headers=headers)).status_code == 200
        assert (await client.post("/auth/logout", headers=headers)).status_code == 200
        assert (await client.get("/admin/users", headers=headers)).status_code == 401


@pytest.mark.asyncio
async def test_logout_revokes_only_current_session_not_other_sessions_or_users(
    revocation_db_session_factory,
):
    await _create_user(
        revocation_db_session_factory,
        email="alice@example.com",
        password="alice-pass",
        phone="1110001111",
    )
    await _create_user(
        revocation_db_session_factory,
        email="bob@example.com",
        password="bob-pass",
        phone="2220002222",
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        alice_session_1 = (
            await client.post(
                "/auth/login",
                json={"email": "alice@example.com", "password": "alice-pass"},
            )
        ).json()["access_token"]
        alice_session_2 = (
            await client.post(
                "/auth/login",
                json={"email": "alice@example.com", "password": "alice-pass"},
            )
        ).json()["access_token"]
        bob_session = (
            await client.post(
                "/auth/login",
                json={"email": "bob@example.com", "password": "bob-pass"},
            )
        ).json()["access_token"]

        logout_resp = await client.post(
            "/auth/logout",
            headers={"Authorization": f"Bearer {alice_session_1}"},
        )
        assert logout_resp.status_code == 200

        # Session 1 is revoked, while Alice's second session and Bob's session continue working
        assert (
            await client.get(
                "/auth/address",
                headers={"Authorization": f"Bearer {alice_session_1}"},
            )
        ).status_code == 401
        assert (
            await client.get(
                "/auth/address",
                headers={"Authorization": f"Bearer {alice_session_2}"},
            )
        ).status_code == 200
        assert (
            await client.get(
                "/auth/address",
                headers={"Authorization": f"Bearer {bob_session}"},
            )
        ).status_code == 200


@pytest.mark.asyncio
async def test_legacy_token_without_jti_invalid_and_expired_tokens_rejected(
    revocation_db_session_factory,
):
    await _create_user(
        revocation_db_session_factory,
        email="legacy@example.com",
        password="legacy-pass",
        phone="3330003333",
    )

    legacy_token_no_jti = jwt.encode(
        {
            "email": "legacy@example.com",
            "is_admin": False,
            "exp": datetime.now(timezone.utc) + timedelta(minutes=30),
        },
        JWT_SECRET_KEY,
        algorithm=JWT_ALGORITHM,
    )
    expired_token = jwt.encode(
        {
            "email": "legacy@example.com",
            "is_admin": False,
            "jti": "expired-jti",
            "exp": datetime.now(timezone.utc) - timedelta(minutes=1),
        },
        JWT_SECRET_KEY,
        algorithm=JWT_ALGORITHM,
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        assert (
            await client.get(
                "/auth/address",
                headers={"Authorization": f"Bearer {legacy_token_no_jti}"},
            )
        ).status_code == 401
        assert (
            await client.get(
                "/auth/address",
                headers={"Authorization": f"Bearer {expired_token}"},
            )
        ).status_code == 401
        assert (
            await client.get(
                "/auth/address",
                headers={"Authorization": "Bearer tampered.token.value"},
            )
        ).status_code == 401


@pytest.mark.asyncio
async def test_cleanup_expired_revoked_tokens_preserves_active_records(
    revocation_db_session_factory,
):
    user = await _create_user(
        revocation_db_session_factory,
        email="cleanup@example.com",
        password="secret",
        phone="4440004444",
    )
    now = datetime.now(timezone.utc)

    async with revocation_db_session_factory() as db:
        db.add_all(
            [
                RevokedToken(
                    jti="expired-1",
                    user_id=user.id,
                    expires_at=now - timedelta(hours=2),
                ),
                RevokedToken(
                    jti="expired-2",
                    user_id=user.id,
                    expires_at=now - timedelta(minutes=1),
                ),
                RevokedToken(
                    jti="active-1",
                    user_id=user.id,
                    expires_at=now + timedelta(hours=2),
                ),
            ]
        )
        await db.commit()

        deleted_count = await cleanup_expired_revoked_tokens(db, limit=1, now=now)
        await db.commit()
        remaining_after_bounded = (
            await db.execute(select(RevokedToken.jti).order_by(RevokedToken.jti))
        ).scalars().all()
        assert deleted_count == 1
        assert len(remaining_after_bounded) == 2
        assert "active-1" in remaining_after_bounded

        deleted_rest = await cleanup_expired_revoked_tokens(db, limit=100, now=now)
        await db.commit()
        remaining_final = (
            await db.execute(select(RevokedToken.jti))
        ).scalars().all()
        assert deleted_rest == 1
        assert remaining_final == ["active-1"]


def test_revoked_tokens_migration_upgrade_and_downgrade_preserves_users(tmp_path):
    migration_path = (
        REPO_ROOT / "alembic" / "versions" / "g5b6c7d8e9f0_add_revoked_tokens_table.py"
    )
    spec = importlib.util.spec_from_file_location("g5b6c7d8e9f0_migration", migration_path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    db_file = tmp_path / "revocation_migration.db"
    engine = create_engine(f"sqlite:///{db_file}")
    metadata = MetaData()
    Table(
        "users",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("email", String),
        Column("hashed_password", String),
        Column("is_admin", Boolean, default=False),
        Column("Name", String, nullable=False),
    )
    metadata.create_all(engine)

    with engine.begin() as conn:
        conn.execute(
            text(
                'INSERT INTO users (id, email, hashed_password, is_admin, "Name") '
                "VALUES (1, 'owner@example.com', 'hash1', 1, 'Owner')"
            )
        )

    with engine.begin() as conn:
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            migration.upgrade()
            # Idempotent re-run should not fail
            migration.upgrade()

    with engine.connect() as conn:
        tables = conn.execute(
            text("SELECT name FROM sqlite_master WHERE type = 'table'")
        ).scalars().all()
        assert "revoked_tokens" in tables
        users = conn.execute(text("SELECT id, email FROM users")).fetchall()
        assert [(u.id, u.email) for u in users] == [(1, "owner@example.com")]

    with engine.begin() as conn:
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            migration.downgrade()

    with engine.connect() as conn:
        tables = conn.execute(
            text("SELECT name FROM sqlite_master WHERE type = 'table'")
        ).scalars().all()
        assert "revoked_tokens" not in tables
        users = conn.execute(text("SELECT id, email FROM users")).fetchall()
        assert [(u.id, u.email) for u in users] == [(1, "owner@example.com")]

    engine.dispose()
