from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.auth.hashing import hash_password
from src.auth.jwt_handler import create_access_token
from src.database import Base, get_db
from src.dependencies import get_admin_user
from src.main import app
from src.models import User


@pytest_asyncio.fixture
async def admin_users_env():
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
        app.dependency_overrides.pop(get_admin_user, None)
        await engine.dispose()


@pytest.mark.asyncio
async def test_get_admin_users_serializes_nullable_and_populated_phone_numbers(admin_users_env):
    session_factory = admin_users_env

    async with session_factory() as db:
        admin_no_phone = User(
            email="admin@example.com",
            hashed_password=hash_password("adminpass"),
            Name="Seeded Admin",
            Phone_Number=None,
            is_admin=True,
        )
        user_with_phone = User(
            email="alice@example.com",
            hashed_password=hash_password("alicepass"),
            Name="Alice",
            Phone_Number="9876543210",
            Address="12 Craft Lane",
            City="Jaipur",
            State="Rajasthan",
            Zip="302001",
            is_admin=False,
        )
        user_null_phone = User(
            email="bob@example.com",
            hashed_password=hash_password("bobpass"),
            Name="Bob NullPhone",
            Phone_Number=None,
            is_admin=False,
        )
        db.add_all([admin_no_phone, user_with_phone, user_null_phone])
        await db.commit()
        await db.refresh(admin_no_phone)
        await db.refresh(user_with_phone)
        await db.refresh(user_null_phone)
        # Also simulate a legacy user row with NULL created_at and NULL is_admin
        await db.execute(
            text(
                'INSERT INTO users (email, hashed_password, is_admin, created_at, "Name", "Phone_Number") '
                "VALUES ('legacy@example.com', 'hash', NULL, NULL, 'Legacy User', NULL)"
            )
        )
        await db.commit()

    admin_headers = {
        "Authorization": f"Bearer {create_access_token({'email': 'admin@example.com', 'is_admin': True})}"
    }
    regular_headers = {
        "Authorization": f"Bearer {create_access_token({'email': 'alice@example.com', 'is_admin': False})}"
    }

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        # 1-4. Regression test: GET /admin/users handles NULL Phone_Number, populated Phone_Number, and legacy NULL created_at/is_admin
        resp = await client.get("/admin/users", headers=admin_headers)
        assert resp.status_code == 200
        users_body = resp.json()
        assert len(users_body) == 4
        by_email = {u["email"]: u for u in users_body}

        assert by_email["admin@example.com"]["Phone_Number"] is None
        assert by_email["admin@example.com"]["is_admin"] is True
        assert by_email["alice@example.com"]["Phone_Number"] == "9876543210"
        assert by_email["alice@example.com"]["City"] == "Jaipur"
        assert by_email["bob@example.com"]["Phone_Number"] is None
        assert by_email["legacy@example.com"]["Phone_Number"] is None
        assert by_email["legacy@example.com"]["created_at"] is None
        assert by_email["legacy@example.com"]["is_admin"] is False

        # 6. Sensitive fields are never exposed
        for row in users_body:
            assert "hashed_password" not in row
            assert "password" not in row
            assert "jti" not in row
            assert "access_token" not in row

        # 9. PUT /admin/users/{user_id}/admin works safely when target user's Phone_Number is NULL
        promote_resp = await client.put(
            f"/admin/users/{user_null_phone.id}/admin",
            json={"is_admin": True},
            headers=admin_headers,
        )
        assert promote_resp.status_code == 200
        assert promote_resp.json()["id"] == user_null_phone.id
        assert promote_resp.json()["is_admin"] is True
        assert promote_resp.json()["Phone_Number"] is None
        assert "hashed_password" not in promote_resp.json()

        assert (
            await client.put(
                "/admin/users/999999/admin",
                json={"is_admin": False},
                headers=admin_headers,
            )
        ).status_code == 404

        # Related auth user endpoints also serialize nullable Phone_Number cleanly
        me_admin = await client.get("/auth/profile/me", headers=admin_headers)
        assert me_admin.status_code == 200
        assert me_admin.json()["Phone_Number"] is None

        me_alice = await client.get("/auth/profile/me", headers=regular_headers)
        assert me_alice.status_code == 200
        assert me_alice.json()["Phone_Number"] == "9876543210"

        addr_alice = await client.get("/auth/address", headers=regular_headers)
        assert addr_alice.status_code == 200
        assert addr_alice.json()["City"] == "Jaipur"

        # 7. Regular authenticated user rejected with 403
        non_admin_resp = await client.get("/admin/users", headers=regular_headers)
        assert non_admin_resp.status_code == 403

        # 8. Unauthenticated user rejected: invalid/revoked bearer token -> 401; missing header -> 401/403
        invalid_auth_resp = await client.get(
            "/admin/users", headers={"Authorization": "Bearer invalid.jwt.token"}
        )
        assert invalid_auth_resp.status_code == 401
        missing_auth_resp = await client.get("/admin/users")
        assert missing_auth_resp.status_code in (401, 403)


@pytest.mark.asyncio
async def test_get_admin_users_empty_table_returns_empty_list(admin_users_env):
    async def override_admin():
        return User(id=1, email="virtual-admin@example.com", Name="Admin", is_admin=True)

    app.dependency_overrides[get_admin_user] = override_admin

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        resp = await client.get("/admin/users")
        assert resp.status_code == 200
        assert resp.json() == []


@pytest.mark.asyncio
async def test_get_admin_users_logs_db_failure_without_exposing_secrets(admin_users_env, caplog):
    session_factory = admin_users_env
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

    async def override_admin():
        return User(id=1, email="admin@example.com", Name="Admin", is_admin=True)

    async def failing_get_db():
        async with session_factory() as session:
            session.execute = AsyncMock(
                side_effect=SQLAlchemyError("SELECT * FROM users postgresql://secret:pw@host/db")
            )
            yield session

    app.dependency_overrides[get_admin_user] = override_admin
    app.dependency_overrides[get_db] = failing_get_db

    with caplog.at_level("ERROR"):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            resp = await client.get("/admin/users")

    assert resp.status_code == 500
    assert resp.json() == {"detail": "Failed to retrieve users."}
    assert "secret:pw" not in resp.text
    assert "SELECT" not in resp.text
    assert "Database error retrieving users list" in caplog.text
