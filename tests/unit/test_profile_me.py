from datetime import datetime, timedelta, timezone

import httpx
import pytest
import pytest_asyncio
from jose import jwt
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.auth.hashing import hash_password
from src.auth.jwt_handler import JWT_ALGORITHM, JWT_SECRET_KEY, create_access_token
from src.database import Base, get_db
from src.main import app
from src.models import User
from src.schemas.user import UserAddressResponse, UserProfileMeResponse


EXPECTED_PROFILE_FIELDS = {
    "id",
    "email",
    "Name",
    "Phone_Number",
    "is_admin",
    "created_at",
    "Address",
}


@pytest_asyncio.fixture
async def profile_db_session_factory():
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


def test_user_profile_me_schema_nested_address():
    now = datetime(2026, 12, 4, 10, 30, 0)
    schema = UserProfileMeResponse(
        id=12,
        email="user@example.com",
        Name="Test User",
        Phone_Number=None,
        is_admin=False,
        created_at=now,
        Address=UserAddressResponse(line1=None, city=None, state=None, zip=None),
    )
    dumped = schema.model_dump()
    assert set(dumped.keys()) == EXPECTED_PROFILE_FIELDS
    assert "hashed_password" not in dumped
    assert dumped["Phone_Number"] is None
    assert dumped["Address"] == {
        "line1": None,
        "city": None,
        "state": None,
        "zip": None,
    }


@pytest.mark.asyncio
async def test_get_profile_me_authenticated_regular_user_returns_nested_address(
    profile_db_session_factory,
):
    async with profile_db_session_factory() as db:
        user = User(
            email="user@example.com",
            hashed_password=hash_password("userpass"),
            Name="Test User",
            Phone_Number="9876543210",
            is_admin=False,
            Address="jhori Enclave",
            City="Delhi",
            State="Delhi",
            Zip="11000",
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)

    token = create_access_token({"email": "user@example.com", "is_admin": False})

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get(
            "/auth/profile/me",
            headers={"Authorization": f"Bearer {token}"},
        )

    assert response.status_code == 200
    body = response.json()
    assert set(body.keys()) == EXPECTED_PROFILE_FIELDS
    assert body["id"] == user.id
    assert body["email"] == "user@example.com"
    assert body["Name"] == "Test User"
    assert body["Phone_Number"] == "9876543210"
    assert body["is_admin"] is False
    assert body["Address"] == {
        "line1": "jhori Enclave",
        "city": "Delhi",
        "state": "Delhi",
        "zip": "11000",
    }
    datetime.fromisoformat(body["created_at"])
    assert "hashed_password" not in body
    assert "access_token" not in body


@pytest.mark.asyncio
async def test_get_profile_me_authenticated_admin_with_null_address_fields(
    profile_db_session_factory,
):
    async with profile_db_session_factory() as db:
        admin = User(
            email="admin@example.com",
            hashed_password=hash_password("adminpass"),
            Name="Admin",
            Phone_Number=None,
            is_admin=True,
            Address=None,
            City=None,
            State=None,
            Zip=None,
        )
        db.add(admin)
        await db.commit()
        await db.refresh(admin)

    token = create_access_token({"email": "admin@example.com", "is_admin": True})

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get(
            "/auth/profile/me",
            headers={"Authorization": f"Bearer {token}"},
        )

    assert response.status_code == 200
    body = response.json()
    assert set(body.keys()) == EXPECTED_PROFILE_FIELDS
    assert body["id"] == admin.id
    assert body["email"] == "admin@example.com"
    assert body["is_admin"] is True
    assert body["Phone_Number"] is None
    assert body["Address"] == {
        "line1": None,
        "city": None,
        "state": None,
        "zip": None,
    }
    assert "hashed_password" not in body


@pytest.mark.asyncio
async def test_get_profile_me_isolates_two_different_users_and_uses_db_truth(
    profile_db_session_factory,
):
    async with profile_db_session_factory() as db:
        user_a = User(
            email="alice@example.com",
            hashed_password=hash_password("pass-a"),
            Name="Alice",
            Phone_Number="1111111111",
            is_admin=False,
            Address="Alice Line 1",
            City="Jaipur",
            State="RJ",
            Zip="302001",
        )
        user_b = User(
            email="bob@example.com",
            hashed_password=hash_password("pass-b"),
            Name="Bob",
            Phone_Number="2222222222",
            is_admin=True,
            Address="Bob Line 1",
            City="Pune",
            State="MH",
            Zip="411001",
        )
        db.add_all([user_a, user_b])
        await db.commit()
        await db.refresh(user_a)
        await db.refresh(user_b)

    token_a = create_access_token({"email": "alice@example.com", "is_admin": True})
    token_b = create_access_token({"email": "bob@example.com", "is_admin": True})

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        resp_a = await client.get(
            f"/auth/profile/me?user_id={user_b.id}&email=bob@example.com",
            headers={"Authorization": f"Bearer {token_a}"},
        )
        resp_b = await client.get(
            "/auth/profile/me",
            headers={"Authorization": f"Bearer {token_b}"},
        )

    assert resp_a.status_code == 200
    assert resp_b.status_code == 200
    assert resp_a.json()["id"] == user_a.id
    assert resp_a.json()["is_admin"] is False
    assert resp_a.json()["Address"]["city"] == "Jaipur"
    assert resp_b.json()["id"] == user_b.id
    assert resp_b.json()["is_admin"] is True
    assert resp_b.json()["Address"]["city"] == "Pune"


@pytest.mark.asyncio
async def test_patch_address_supports_nested_and_legacy_flat_and_signup_compatibility(
    profile_db_session_factory,
):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        signup_resp = await client.post(
            "/auth/signup",
            json={
                "email": "addruser@example.com",
                "password": "userpass123",
                "Name": "Addr User",
                "Phone_Number": "9988776655",
                "Address": "Initial Line",
                "City": "Noida",
                "State": "UP",
                "Zip": "201301",
            },
        )
        assert signup_resp.status_code == 201

        login_resp = await client.post(
            "/auth/login",
            json={"email": "addruser@example.com", "password": "userpass123"},
        )
        token = login_resp.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        # 1. Nested PATCH updates existing User columns
        nested_patch = await client.patch(
            "/auth/address",
            json={
                "Address": {
                    "line1": "jhori Enclave",
                    "city": "Delhi",
                    "state": "Delhi",
                    "zip": "11000",
                }
            },
            headers=headers,
        )
        assert nested_patch.status_code == 200
        assert nested_patch.json()["Address"] == "jhori Enclave"
        assert nested_patch.json()["City"] == "Delhi"

        me_after_nested = await client.get("/auth/profile/me", headers=headers)
        assert me_after_nested.status_code == 200
        assert me_after_nested.json()["Address"] == {
            "line1": "jhori Enclave",
            "city": "Delhi",
            "state": "Delhi",
            "zip": "11000",
        }

        # 2. Legacy GET /auth/address compatibility
        legacy_get = await client.get("/auth/address", headers=headers)
        assert legacy_get.status_code == 200
        assert legacy_get.json() == {
            "Address": "jhori Enclave",
            "City": "Delhi",
            "State": "Delhi",
            "Zip": "11000",
        }

        # 3. Legacy flat PATCH still works
        flat_patch = await client.patch(
            "/auth/address",
            json={
                "Address": "Flat Road 42",
                "City": "Mumbai",
                "State": "MH",
                "Zip": "400001",
            },
            headers=headers,
        )
        assert flat_patch.status_code == 200
        assert flat_patch.json()["City"] == "Mumbai"

        me_after_flat = await client.get("/auth/profile/me", headers=headers)
        assert me_after_flat.json()["Address"] == {
            "line1": "Flat Road 42",
            "city": "Mumbai",
            "state": "MH",
            "zip": "400001",
        }

        # 4. Mixed/conflicting format rejected cleanly
        conflict_patch = await client.patch(
            "/auth/address",
            json={
                "Address": {"line1": "X", "city": "Delhi", "state": "DL", "zip": "110001"},
                "City": "Mumbai",
            },
            headers=headers,
        )
        assert conflict_patch.status_code == 422

    async with profile_db_session_factory() as db:
        row = (
            await db.execute(select(User).where(User.email == "addruser@example.com"))
        ).scalars().first()
        assert (row.Address, row.City, row.State, row.Zip) == (
            "Flat Road 42",
            "Mumbai",
            "MH",
            "400001",
        )


@pytest.mark.asyncio
async def test_get_profile_me_rejects_missing_invalid_expired_and_deleted_users(
    profile_db_session_factory,
):
    async with profile_db_session_factory() as db:
        deleted_user = User(
            email="deleted@example.com",
            hashed_password=hash_password("secret"),
            Name="Deleted User",
            Phone_Number="4444444444",
            is_admin=False,
        )
        db.add(deleted_user)
        await db.commit()

    valid_token_before_delete = create_access_token(
        {"email": "deleted@example.com", "is_admin": False}
    )
    async with profile_db_session_factory() as db:
        await db.execute(delete(User).where(User.email == "deleted@example.com"))
        await db.commit()

    expired_token = jwt.encode(
        {
            "email": "deleted@example.com",
            "is_admin": False,
            "jti": "expired-jti-1",
            "exp": datetime.now(timezone.utc) - timedelta(minutes=5),
        },
        JWT_SECRET_KEY,
        algorithm=JWT_ALGORITHM,
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        missing_resp = await client.get("/auth/profile/me")
        invalid_resp = await client.get(
            "/auth/profile/me",
            headers={"Authorization": "Bearer not-a-valid-jwt"},
        )
        expired_resp = await client.get(
            "/auth/profile/me",
            headers={"Authorization": f"Bearer {expired_token}"},
        )
        deleted_resp = await client.get(
            "/auth/profile/me",
            headers={"Authorization": f"Bearer {valid_token_before_delete}"},
        )

    assert missing_resp.status_code in (401, 403)
    assert invalid_resp.status_code == 401
    assert expired_resp.status_code == 401
    assert deleted_resp.status_code == 401
