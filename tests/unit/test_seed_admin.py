import asyncio
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from scripts import seed_admin as seed_module
from scripts.seed_admin import (
    acquire_admin_seed_lock,
    read_configuration,
    seed_admin,
    verify_existing_password,
)
from src.auth.hashing import hash_password, verify_password
from src.database import Base
from src.models import User


@pytest_asyncio.fixture
async def seed_db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    async with session_factory() as db:
        yield db
    await engine.dispose()


@pytest.mark.asyncio
async def test_seed_admin_creates_configured_admin_when_no_admins_exist(seed_db):
    result = await seed_admin(
        seed_db,
        email="admin@example.com",
        password="admin123",
    )

    assert result.created is True
    assert result.reason == "created"
    assert result.existing_email == "admin@example.com"

    row = (await seed_db.execute(select(User))).scalars().first()
    assert row is not None
    assert row.email == "admin@example.com"
    assert row.is_admin is True
    assert row.Phone_Number is None
    assert row.hashed_password != "admin123"
    assert verify_password("admin123", row.hashed_password)
    await seed_db.commit()
    assert await verify_existing_password(
        seed_db,
        email="admin@example.com",
        password="admin123",
    )


@pytest.mark.asyncio
async def test_seed_admin_creates_configured_admin_when_other_admin_exists(seed_db):
    owner_hash = hash_password("owner-secret")
    seed_db.add(
        User(
            email="owner@example.com",
            hashed_password=owner_hash,
            is_admin=True,
            Name="Owner Admin",
            Phone_Number="9990001111",
        )
    )
    await seed_db.commit()

    result = await seed_admin(
        seed_db,
        email="admin@example.com",
        password="admin123",
    )

    assert result.created is True
    assert result.reason == "created"
    assert result.existing_email == "admin@example.com"

    admins = (
        await seed_db.execute(select(User).where(User.is_admin.is_(True)).order_by(User.id))
    ).scalars().all()
    assert [admin.email for admin in admins] == ["owner@example.com", "admin@example.com"]
    assert admins[0].hashed_password == owner_hash
    assert verify_password("admin123", admins[1].hashed_password)


@pytest.mark.asyncio
async def test_seed_admin_supports_multiple_admin_accounts(seed_db):
    for index in range(1, 4):
        seed_db.add(
            User(
                email=f"admin{index}@example.com",
                hashed_password=hash_password(f"secret-{index}"),
                is_admin=True,
                Name=f"Existing Admin {index}",
                Phone_Number=None,
            )
        )
    await seed_db.commit()

    result = await seed_admin(
        seed_db,
        email="admin@example.com",
        password="admin123",
    )
    second_seeded = await seed_admin(
        seed_db,
        email="ops-admin@example.com",
        password="ops-password",
    )

    assert result.created is True
    assert second_seeded.created is True

    admins = (
        await seed_db.execute(select(User).where(User.is_admin.is_(True)).order_by(User.id))
    ).scalars().all()
    assert len(admins) == 5
    assert {admin.email for admin in admins} == {
        "admin1@example.com",
        "admin2@example.com",
        "admin3@example.com",
        "admin@example.com",
        "ops-admin@example.com",
    }


@pytest.mark.asyncio
async def test_seed_admin_does_not_create_duplicate_for_existing_admin_email(seed_db):
    seed_db.add(
        User(
            email="owner@example.com",
            hashed_password=hash_password("owner-secret"),
            is_admin=True,
            Name="Owner",
            Phone_Number=None,
        )
    )
    seed_db.add(
        User(
            email="admin@example.com",
            hashed_password=hash_password("existing-secret"),
            is_admin=True,
            Name="Primary Admin",
            Phone_Number=None,
        )
    )
    await seed_db.commit()

    result = await seed_admin(
        seed_db,
        email="admin@example.com",
        password="admin123",
    )

    assert result.created is False
    assert result.reason == "admin_exists"
    assert result.existing_email == "admin@example.com"

    matching = (
        await seed_db.execute(
            select(User).where(func.lower(User.email) == "admin@example.com")
        )
    ).scalars().all()
    assert len(matching) == 1


@pytest.mark.asyncio
async def test_seed_admin_is_idempotent_and_preserves_password(seed_db):
    first = await seed_admin(seed_db, email="admin@example.com", password="first-secret")
    assert first.created is True
    row = (await seed_db.execute(select(User))).scalars().first()
    original_hash = row.hashed_password
    await seed_db.commit()

    second = await seed_admin(
        seed_db,
        email="admin@example.com",
        password="different-secret",
    )
    third = await seed_admin(
        seed_db,
        email="ADMIN@example.com",
        password="another-secret",
    )

    assert second.created is False
    assert second.reason == "admin_exists"
    assert third.created is False
    assert third.reason == "admin_exists"

    rows = (await seed_db.execute(select(User))).scalars().all()
    assert len(rows) == 1
    assert rows[0].hashed_password == original_hash
    assert verify_password("first-secret", rows[0].hashed_password)
    assert not verify_password("different-secret", rows[0].hashed_password)


@pytest.mark.asyncio
async def test_seed_admin_does_not_promote_matching_non_admin(seed_db):
    original_hash = hash_password("user-secret")
    seed_db.add(
        User(
            email="admin@example.com",
            hashed_password=original_hash,
            is_admin=False,
            Name="Regular User",
            Phone_Number="123",
        )
    )
    await seed_db.commit()

    result = await seed_admin(
        seed_db,
        email="admin@example.com",
        password="admin123",
    )

    assert result.created is False
    assert result.reason == "email_exists"
    assert result.existing_email == "admin@example.com"

    row = (await seed_db.execute(select(User))).scalars().first()
    assert row.is_admin is False
    assert row.hashed_password == original_hash
    assert row.Name == "Regular User"
    assert row.Phone_Number == "123"


@pytest.mark.asyncio
async def test_seed_admin_uses_case_insensitive_email_comparison(seed_db):
    mixed_admin_hash = hash_password("mixed-admin-secret")
    mixed_user_hash = hash_password("mixed-user-secret")
    seed_db.add_all(
        [
            User(
                email="MixedAdmin@Example.com",
                hashed_password=mixed_admin_hash,
                is_admin=True,
                Name="Mixed Admin",
                Phone_Number=None,
            ),
            User(
                email="MixedUser@Example.com",
                hashed_password=mixed_user_hash,
                is_admin=False,
                Name="Mixed User",
                Phone_Number="5550001",
            ),
        ]
    )
    await seed_db.commit()

    admin_result = await seed_admin(
        seed_db,
        email="  mixedadmin@EXAMPLE.com ",
        password="new-password",
    )
    user_result = await seed_admin(
        seed_db,
        email="MIXEDUSER@example.com",
        password="new-password",
    )
    created_result = await seed_admin(
        seed_db,
        email="  NewAdmin@Example.COM ",
        password="created-secret",
    )

    assert admin_result.created is False
    assert admin_result.reason == "admin_exists"
    assert admin_result.existing_email == "MixedAdmin@Example.com"

    assert user_result.created is False
    assert user_result.reason == "email_exists"
    assert user_result.existing_email == "MixedUser@Example.com"

    assert created_result.created is True
    assert created_result.existing_email == "newadmin@example.com"
    created_user = (
        await seed_db.execute(select(User).where(User.email == "newadmin@example.com"))
    ).scalars().first()
    assert created_user is not None
    assert created_user.is_admin is True


@pytest.mark.asyncio
async def test_seed_admin_preserves_other_admins_and_regular_users(seed_db):
    other_admin_hash = hash_password("other-admin-pass")
    second_admin_hash = hash_password("second-admin-pass")
    regular_user_hash = hash_password("regular-user-pass")

    seed_db.add_all(
        [
            User(
                email="owner@example.com",
                hashed_password=other_admin_hash,
                is_admin=True,
                Name="Owner",
                Phone_Number="1111111111",
            ),
            User(
                email="coadmin@example.com",
                hashed_password=second_admin_hash,
                is_admin=True,
                Name="Co-Admin",
                Phone_Number="2222222222",
            ),
            User(
                email="customer@example.com",
                hashed_password=regular_user_hash,
                is_admin=False,
                Name="Customer",
                Phone_Number="3333333333",
            ),
        ]
    )
    await seed_db.commit()

    first = await seed_admin(seed_db, email="admin@example.com", password="admin123")
    second = await seed_admin(seed_db, email="admin@example.com", password="reset-attempt")
    assert first.created is True
    assert second.created is False

    users = (await seed_db.execute(select(User).order_by(User.id))).scalars().all()
    by_email = {user.email: user for user in users}

    assert len(users) == 4
    assert by_email["owner@example.com"].is_admin is True
    assert by_email["owner@example.com"].hashed_password == other_admin_hash
    assert by_email["owner@example.com"].Name == "Owner"
    assert by_email["coadmin@example.com"].is_admin is True
    assert by_email["coadmin@example.com"].hashed_password == second_admin_hash
    assert by_email["customer@example.com"].is_admin is False
    assert by_email["customer@example.com"].hashed_password == regular_user_hash
    assert by_email["admin@example.com"].is_admin is True
    assert verify_password("admin123", by_email["admin@example.com"].hashed_password)


@pytest.mark.asyncio
async def test_seed_admin_concurrent_attempts_do_not_create_duplicates(tmp_path):
    db_file = tmp_path / "concurrent_seed.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    # Seed another admin beforehand to confirm concurrent seeding still allows multiple admins.
    async with session_factory() as setup_db:
        setup_db.add(
            User(
                email="owner@example.com",
                hashed_password=hash_password("owner-pass"),
                is_admin=True,
                Name="Owner",
                Phone_Number=None,
            )
        )
        await setup_db.commit()

    async def attempt_seed(password: str):
        async with session_factory() as db:
            return await seed_admin(db, email="admin@example.com", password=password)

    results = await asyncio.gather(
        *(attempt_seed(f"admin123-{idx}") for idx in range(5))
    )

    assert sum(1 for item in results if item.created) == 1
    assert sum(1 for item in results if not item.created and item.reason == "admin_exists") == 4

    async with session_factory() as verify_db:
        configured_rows = (
            await verify_db.execute(
                select(User).where(func.lower(User.email) == "admin@example.com")
            )
        ).scalars().all()
        all_admins = (
            await verify_db.execute(select(User).where(User.is_admin.is_(True)))
        ).scalars().all()

    assert len(configured_rows) == 1
    assert len(all_admins) == 2

    await engine.dispose()


@pytest.mark.asyncio
async def test_acquire_admin_seed_lock_uses_postgresql_advisory_lock():
    executed = []

    class FakePostgresSession:
        def get_bind(self):
            return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

        async def execute(self, statement, params=None):
            executed.append((str(statement), params))

    await acquire_admin_seed_lock(FakePostgresSession())

    assert len(executed) == 1
    sql, params = executed[0]
    assert "pg_advisory_xact_lock" in sql
    assert params == {"lock_name": seed_module.ADMIN_LOCK_NAME}


@pytest.mark.asyncio
async def test_run_reports_existing_admin_password_preserved(tmp_path, monkeypatch, capsys):
    db_file = tmp_path / "run_existing.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    async with session_factory() as setup_db:
        setup_db.add(
            User(
                email="admin@example.com",
                hashed_password=hash_password("real-prod-secret"),
                is_admin=True,
                Name="Prod Admin",
                Phone_Number=None,
            )
        )
        await setup_db.commit()

    monkeypatch.setattr(seed_module, "AsyncSessionLocal", session_factory)
    monkeypatch.setattr(seed_module, "engine", engine)
    monkeypatch.setenv("ADMIN_SEED_EMAIL", "admin@example.com")
    monkeypatch.setenv("ADMIN_SEED_PASSWORD", "admin123")

    exit_code = await seed_module.run()
    output = capsys.readouterr().out

    assert exit_code == 0
    assert "already exists" in output.lower()
    assert "preserved" in output.lower()
    assert "no reset" in output.lower()
    assert "real-prod-secret" not in output
    assert "admin123" not in output

    async with session_factory() as verify_db:
        admin = (
            await verify_db.execute(select(User).where(User.email == "admin@example.com"))
        ).scalars().first()
        assert admin is not None
        assert verify_password("real-prod-secret", admin.hashed_password)
        assert not verify_password("admin123", admin.hashed_password)


@pytest.mark.asyncio
async def test_run_returns_conflict_for_matching_non_admin(tmp_path, monkeypatch, capsys):
    db_file = tmp_path / "run_conflict.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    async with session_factory() as setup_db:
        setup_db.add(
            User(
                email="admin@example.com",
                hashed_password=hash_password("user-secret"),
                is_admin=False,
                Name="Existing Customer",
                Phone_Number="9876543210",
            )
        )
        await setup_db.commit()

    monkeypatch.setattr(seed_module, "AsyncSessionLocal", session_factory)
    monkeypatch.setattr(seed_module, "engine", engine)
    monkeypatch.setenv("ADMIN_SEED_EMAIL", "admin@example.com")
    monkeypatch.setenv("ADMIN_SEED_PASSWORD", "admin123")

    exit_code = await seed_module.run()
    output = capsys.readouterr().out

    assert exit_code == 1
    assert "non-admin" in output.lower()
    assert "admin123" not in output

    async with session_factory() as verify_db:
        user = (
            await verify_db.execute(select(User).where(User.email == "admin@example.com"))
        ).scalars().first()
        assert user is not None
        assert user.is_admin is False


def test_seed_configuration_requires_password(monkeypatch):
    monkeypatch.delenv("ADMIN_SEED_PASSWORD", raising=False)
    with pytest.raises(ValueError, match="ADMIN_SEED_PASSWORD"):
        read_configuration()


def test_seed_configuration_validates_email(monkeypatch):
    monkeypatch.setenv("ADMIN_SEED_EMAIL", "not-an-email")
    monkeypatch.setenv("ADMIN_SEED_PASSWORD", "test-password")
    with pytest.raises(ValueError, match="valid email"):
        read_configuration()


def test_seed_configuration_normalizes_email(monkeypatch):
    monkeypatch.setenv("ADMIN_SEED_EMAIL", "  Admin@Example.COM ")
    monkeypatch.setenv("ADMIN_SEED_PASSWORD", "test-password")
    email, password = read_configuration()
    assert email == "admin@example.com"
    assert password == "test-password"
