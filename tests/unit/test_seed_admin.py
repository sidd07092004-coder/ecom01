import os

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from scripts.seed_admin import read_configuration, seed_admin, verify_existing_password
from src.database import Base
from src.models import User
from src.auth.hashing import verify_password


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
async def test_seed_admin_creates_hashed_admin(seed_db):
    result = await seed_admin(
        seed_db,
        email="admin@example.com",
        password="admin123",
    )

    assert result.created is True
    await seed_db.commit()
    row = (await seed_db.execute(select(User))).scalars().first()
    assert row.is_admin is True
    assert row.Phone_Number is None
    assert row.hashed_password != "admin123"
    assert verify_password("admin123", row.hashed_password)


@pytest.mark.asyncio
async def test_seed_admin_is_idempotent_and_preserves_password(seed_db):
    await seed_admin(seed_db, email="admin@example.com", password="first-secret")
    row = (await seed_db.execute(select(User))).scalars().first()
    original_hash = row.hashed_password
    await seed_db.commit()

    result = await seed_admin(
        seed_db,
        email="ADMIN@example.com",
        password="different-secret",
    )

    assert result.created is False
    assert result.reason == "admin_exists"
    assert row.hashed_password == original_hash
    assert verify_password("first-secret", row.hashed_password)


@pytest.mark.asyncio
async def test_seed_admin_does_not_promote_matching_non_admin(seed_db):
    seed_db.add(User(
        email="admin@example.com",
        hashed_password="existing-hash",
        is_admin=False,
        Name="Regular User",
        Phone_Number="123",
    ))
    await seed_db.commit()

    result = await seed_admin(
        seed_db,
        email="admin@example.com",
        password="admin123",
    )

    assert result.created is False
    assert result.reason == "email_exists"
    row = (await seed_db.execute(select(User))).scalars().first()
    assert row.is_admin is False


def test_seed_configuration_requires_password(monkeypatch):
    monkeypatch.delenv("ADMIN_SEED_PASSWORD", raising=False)
    with pytest.raises(ValueError, match="ADMIN_SEED_PASSWORD"):
        read_configuration()


def test_seed_configuration_validates_email(monkeypatch):
    monkeypatch.setenv("ADMIN_SEED_EMAIL", "not-an-email")
    monkeypatch.setenv("ADMIN_SEED_PASSWORD", "test-password")
    with pytest.raises(ValueError, match="valid email"):
        read_configuration()
