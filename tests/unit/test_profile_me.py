from datetime import datetime, timedelta, timezone

import httpx
import pytest
import pytest_asyncio
from jose import jwt
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.auth.hashing import hash_password, verify_password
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


@pytest.mark.asyncio
async def test_patch_address_partial_updates_null_clearing_empty_and_unauthenticated(
    profile_db_session_factory,
):
    async with profile_db_session_factory() as db:
        user = User(
            email="partial_addr@example.com",
            hashed_password=hash_password("pass123"),
            Name="Addr Tester",
            Phone_Number="9111111111",
            is_admin=False,
            Address="Initial Street 10",
            City="Jaipur",
            State="Rajasthan",
            Zip="302001",
        )
        db.add(user)
        await db.commit()

    headers = {
        "Authorization": f"Bearer {create_access_token({'email': 'partial_addr@example.com', 'is_admin': False})}"
    }

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        # Unauthenticated rejected
        assert (
            await client.patch("/auth/address", json={"Address": {"city": "Delhi"}})
        ).status_code in (401, 403)

        # Empty payloads rejected with 400
        assert (
            await client.patch("/auth/address", json={}, headers=headers)
        ).status_code == 400
        assert (
            await client.patch("/auth/address", json={"Address": {}}, headers=headers)
        ).status_code == 400

        # 1. Update only nested city -> line1, state, zip remain intact
        r_city = await client.patch(
            "/auth/address",
            json={"Address": {"city": "Delhi"}},
            headers=headers,
        )
        assert r_city.status_code == 200
        assert r_city.json() == {
            "message": "Address updated successfully",
            "Address": "Initial Street 10",
            "City": "Delhi",
            "State": "Rajasthan",
            "Zip": "302001",
        }

        # 2. Update only nested state
        r_state = await client.patch(
            "/auth/address",
            json={"Address": {"state": "Delhi NCR"}},
            headers=headers,
        )
        assert r_state.status_code == 200
        assert r_state.json()["Address"] == "Initial Street 10"
        assert r_state.json()["City"] == "Delhi"
        assert r_state.json()["State"] == "Delhi NCR"
        assert r_state.json()["Zip"] == "302001"

        # 3. Update only nested zip
        r_zip = await client.patch(
            "/auth/address",
            json={"Address": {"zip": "110001"}},
            headers=headers,
        )
        assert r_zip.status_code == 200
        assert r_zip.json()["Zip"] == "110001"
        assert r_zip.json()["State"] == "Delhi NCR"

        # 4. Update only nested line1
        r_line1 = await client.patch(
            "/auth/address",
            json={"Address": {"line1": "New Street"}},
            headers=headers,
        )
        assert r_line1.status_code == 200
        assert r_line1.json()["Address"] == "New Street"
        assert r_line1.json()["City"] == "Delhi"
        assert r_line1.json()["State"] == "Delhi NCR"
        assert r_line1.json()["Zip"] == "110001"

        # 5. Update only legacy flat City and Zip
        r_flat_city = await client.patch(
            "/auth/address",
            json={"City": "Mumbai"},
            headers=headers,
        )
        assert r_flat_city.status_code == 200
        assert r_flat_city.json()["City"] == "Mumbai"
        assert r_flat_city.json()["Address"] == "New Street"
        assert r_flat_city.json()["State"] == "Delhi NCR"
        assert r_flat_city.json()["Zip"] == "110001"

        r_flat_zip = await client.patch(
            "/auth/address",
            json={"Zip": "400001"},
            headers=headers,
        )
        assert r_flat_zip.status_code == 200
        assert r_flat_zip.json()["Zip"] == "400001"
        assert r_flat_zip.json()["City"] == "Mumbai"

        # 6. Explicit null clears only the targeted nullable field
        r_clear_nested = await client.patch(
            "/auth/address",
            json={"Address": {"zip": None}},
            headers=headers,
        )
        assert r_clear_nested.status_code == 200
        assert r_clear_nested.json()["Zip"] is None
        assert r_clear_nested.json()["Address"] == "New Street"
        assert r_clear_nested.json()["City"] == "Mumbai"
        assert r_clear_nested.json()["State"] == "Delhi NCR"

        r_clear_flat = await client.patch(
            "/auth/address",
            json={"Address": None},
            headers=headers,
        )
        assert r_clear_flat.status_code == 200
        assert r_clear_flat.json()["Address"] is None
        assert r_clear_flat.json()["City"] == "Mumbai"
        assert r_clear_flat.json()["State"] == "Delhi NCR"

        # Verify GET /auth/address and GET /auth/profile/me reflect exact DB state
        assert (await client.get("/auth/address", headers=headers)).json() == {
            "Address": None,
            "City": "Mumbai",
            "State": "Delhi NCR",
            "Zip": None,
        }
        assert (await client.get("/auth/profile/me", headers=headers)).json()["Address"] == {
            "line1": None,
            "city": "Mumbai",
            "state": "Delhi NCR",
            "zip": None,
        }


@pytest.mark.asyncio
async def test_patch_profile_details_partial_updates_validations_and_security(
    profile_db_session_factory,
):
    async with profile_db_session_factory() as db:
        user_a = User(
            email="alice@example.com",
            hashed_password=hash_password("alicepass"),
            Name="Alice Original",
            Phone_Number="9000000001",
            is_admin=False,
            Address="Alice St",
            City="Pune",
            State="MH",
            Zip="411001",
        )
        user_b = User(
            email="Bob@Example.com",
            hashed_password=hash_password("bobpass"),
            Name="Bob",
            Phone_Number="9000000002",
            is_admin=False,
        )
        db.add_all([user_a, user_b])
        await db.commit()
        await db.refresh(user_a)

    token_a = create_access_token({"email": "alice@example.com", "is_admin": False})
    headers_a = {"Authorization": f"Bearer {token_a}"}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        # Unauthenticated rejected
        assert (
            await client.patch("/auth/profile/details", json={"Name": "Nope"})
        ).status_code in (401, 403)

        # Empty payload rejected with 400
        assert (
            await client.patch("/auth/profile/details", json={}, headers=headers_a)
        ).status_code == 400

        # Reject null/blank Name, null email, invalid email, blank phone
        assert (
            await client.patch("/auth/profile/details", json={"Name": None}, headers=headers_a)
        ).status_code == 422
        assert (
            await client.patch("/auth/profile/details", json={"Name": "   "}, headers=headers_a)
        ).status_code == 422
        assert (
            await client.patch("/auth/profile/details", json={"email": None}, headers=headers_a)
        ).status_code == 422
        assert (
            await client.patch("/auth/profile/details", json={"email": "not-an-email"}, headers=headers_a)
        ).status_code == 422
        assert (
            await client.patch("/auth/profile/details", json={"Phone_Number": "  "}, headers=headers_a)
        ).status_code == 422

        # 1. Update only Name -> email and Phone_Number remain unchanged
        r_name = await client.patch(
            "/auth/profile/details",
            json={"Name": "  Alice Updated  "},
            headers=headers_a,
        )
        assert r_name.status_code == 200
        assert r_name.json()["Name"] == "Alice Updated"
        assert r_name.json()["email"] == "alice@example.com"
        assert r_name.json()["Phone_Number"] == "9000000001"

        # 2. Update only Phone_Number
        r_phone = await client.patch(
            "/auth/profile/details",
            json={"Phone_Number": "9876543210"},
            headers=headers_a,
        )
        assert r_phone.status_code == 200
        assert r_phone.json()["Name"] == "Alice Updated"
        assert r_phone.json()["Phone_Number"] == "9876543210"

        # 3. Allow keeping own unchanged email & Phone_Number without false 409
        r_same = await client.patch(
            "/auth/profile/details",
            json={"email": "alice@example.com", "Phone_Number": "9876543210"},
            headers=headers_a,
        )
        assert r_same.status_code == 200

        # 4. Reject duplicate email (case-insensitive) and duplicate phone with 409
        assert (
            await client.patch(
                "/auth/profile/details",
                json={"email": "bob@example.com"},
                headers=headers_a,
            )
        ).status_code == 409
        assert (
            await client.patch(
                "/auth/profile/details",
                json={"Phone_Number": "9000000002"},
                headers=headers_a,
            )
        ).status_code == 409

        # 5. Explicitly clearing nullable Phone_Number works
        r_clear_phone = await client.patch(
            "/auth/profile/details",
            json={"Phone_Number": None},
            headers=headers_a,
        )
        assert r_clear_phone.status_code == 200
        assert r_clear_phone.json()["Phone_Number"] is None
        assert r_clear_phone.json()["Name"] == "Alice Updated"

        # 6. Update Name and Phone_Number together
        r_multi = await client.patch(
            "/auth/profile/details",
            json={"Name": "Alice Final", "Phone_Number": "9123456789"},
            headers=headers_a,
        )
        assert r_multi.status_code == 200
        assert r_multi.json()["Name"] == "Alice Final"
        assert r_multi.json()["Phone_Number"] == "9123456789"
        assert r_multi.json()["email"] == "alice@example.com"

        # 7. Clients cannot modify is_admin, id, created_at, or hashed_password
        assert (
            await client.patch(
                "/auth/profile/details",
                json={"is_admin": True},
                headers=headers_a,
            )
        ).status_code == 400
        r_tamper = await client.patch(
            "/auth/profile/details",
            json={
                "Name": "Alice Secure",
                "is_admin": True,
                "hashed_password": "tampered",
                "password": "tampered",
                "id": 99999,
            },
            headers=headers_a,
        )
        assert r_tamper.status_code == 200

        # 8. Update only email -> succeeding, and existing token with old email no longer authenticates
        r_email = await client.patch(
            "/auth/profile/details",
            json={"email": "alice.new@example.com"},
            headers=headers_a,
        )
        assert r_email.status_code == 200
        assert r_email.json()["email"] == "alice.new@example.com"
        assert r_email.json()["Name"] == "Alice Secure"
        assert r_email.json()["Phone_Number"] == "9123456789"

        # Old JWT no longer authenticates because JWT identifies user by old email claim
        assert (await client.get("/auth/profile/me", headers=headers_a)).status_code == 401

        # Re-login with new email works and preserves address + profile fields
        login_new = await client.post(
            "/auth/login",
            json={"email": "alice.new@example.com", "password": "alicepass"},
        )
        assert login_new.status_code == 200
        new_headers = {"Authorization": f"Bearer {login_new.json()['access_token']}"}
        me_resp = (await client.get("/auth/profile/me", headers=new_headers)).json()
        assert me_resp["Name"] == "Alice Secure"
        assert me_resp["Phone_Number"] == "9123456789"
        assert me_resp["Address"] == {
            "line1": "Alice St",
            "city": "Pune",
            "state": "MH",
            "zip": "411001",
        }

    async with profile_db_session_factory() as db:
        stored_a = (await db.execute(select(User).where(User.id == user_a.id))).scalar_one()
        assert stored_a.is_admin is False
        assert verify_password("alicepass", stored_a.hashed_password) is True


@pytest.mark.asyncio
async def test_patch_profile_password_requires_old_and_new_password_unchanged(
    profile_db_session_factory,
):
    async with profile_db_session_factory() as db:
        user = User(
            email="pwuser@example.com",
            hashed_password=hash_password("OldPass123"),
            Name="PW User",
            Phone_Number="9555555555",
            is_admin=False,
        )
        db.add(user)
        await db.commit()

    headers = {
        "Authorization": f"Bearer {create_access_token({'email': 'pwuser@example.com', 'is_admin': False})}"
    }

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        # Never allow password update using only new_password
        assert (
            await client.patch(
                "/auth/profile/password",
                json={"new_password": "NewPass456"},
                headers=headers,
            )
        ).status_code == 422
        assert (
            await client.patch(
                "/auth/profile/password",
                json={"old_password": "OldPass123"},
                headers=headers,
            )
        ).status_code == 422

        # Wrong old password rejected
        wrong_old = await client.patch(
            "/auth/profile/password",
            json={"old_password": "WrongPassword", "new_password": "NewPass456"},
            headers=headers,
        )
        assert wrong_old.status_code == 400

        # Valid change succeeds and updates password hash
        ok_resp = await client.patch(
            "/auth/profile/password",
            json={"old_password": "OldPass123", "new_password": "NewPass456"},
            headers=headers,
        )
        assert ok_resp.status_code == 200
        assert ok_resp.json() == {"message": "Password updated successfully"}

        assert (
            await client.post(
                "/auth/login",
                json={"email": "pwuser@example.com", "password": "OldPass123"},
            )
        ).status_code == 400
        assert (
            await client.post(
                "/auth/login",
                json={"email": "pwuser@example.com", "password": "NewPass456"},
            )
        ).status_code == 200


def test_swagger_openapi_profile_patch_schemas_and_examples():
    schema = app.openapi()
    components = schema["components"]["schemas"]

    # UserUpdate must have NO required fields in Swagger
    user_update_schema = components["UserUpdate"]
    assert user_update_schema.get("required", []) == []
    assert {"Name", "email", "Phone_Number"}.issubset(set(user_update_schema["properties"].keys()))

    # UserUpdateAddress must have NO required fields and partial example {"Address": {"city": "Delhi"}}
    addr_update_schema = components["UserUpdateAddress"]
    assert addr_update_schema.get("required", []) == []
    assert addr_update_schema.get("example") == {"Address": {"city": "Delhi"}}

    # PATCH /auth/address OpenAPI examples must include {"Address": {"city": "Delhi"}}
    addr_patch_op = schema["paths"]["/auth/address"]["patch"]
    addr_examples = addr_patch_op["requestBody"]["content"]["application/json"]["examples"]
    assert addr_examples["update_city"]["value"] == {"Address": {"city": "Delhi"}}

    # UserUpdatePassword must still require both old_password and new_password
    pw_schema = components["UserUpdatePassword"]
    assert set(pw_schema.get("required", [])) == {"old_password", "new_password"}
