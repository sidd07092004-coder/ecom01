"""Idempotently seed a configured Jugnu Arts administrator."""

import asyncio
import os
from dataclasses import dataclass

from dotenv import load_dotenv
from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

load_dotenv()

from src import models  # noqa: E402,F401
from src.auth.hashing import hash_password, verify_password  # noqa: E402
from src.database import AsyncSessionLocal, engine  # noqa: E402
from src.models import User  # noqa: E402


DEFAULT_ADMIN_EMAIL = "admin@example.com"
DEFAULT_ADMIN_NAME = "Administrator"
ADMIN_LOCK_NAME = "jugnuarts-admin-seed"


@dataclass(frozen=True)
class SeedResult:
    created: bool
    existing_email: str | None = None
    reason: str = "admin_exists"
    user_id: int | None = None


def normalize_email(email: str) -> str:
    """Normalize an email address for case-insensitive matching and storage."""
    normalized = email.strip().lower()
    if not normalized:
        raise ValueError("Admin email must not be empty.")
    return normalized


async def acquire_admin_seed_lock(db: AsyncSession) -> None:
    """Serialize concurrent seed executions with PostgreSQL transaction locks."""
    bind = db.get_bind()
    if bind.dialect.name == "postgresql":
        await db.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:lock_name)::bigint)"),
            {"lock_name": ADMIN_LOCK_NAME},
        )


# Backward-compatible alias for any callers importing the previous helper name.
acquire_initial_admin_lock = acquire_admin_seed_lock


async def _lookup_user_by_email(db: AsyncSession, normalized_email: str) -> User | None:
    """Find an existing user by case-insensitive email comparison."""
    result = await db.execute(
        select(User)
        .where(func.lower(User.email) == normalized_email)
        .order_by(User.id)
    )
    matches = result.scalars().all()
    if not matches:
        return None
    for user in matches:
        if user.is_admin:
            return user
    return matches[0]


def _existing_user_result(user: User) -> SeedResult:
    if not user.is_admin:
        return SeedResult(
            created=False,
            existing_email=user.email,
            reason="email_exists",
            user_id=user.id,
        )
    return SeedResult(
        created=False,
        existing_email=user.email,
        reason="admin_exists",
        user_id=user.id,
    )


async def seed_admin(
    db: AsyncSession,
    *,
    email: str,
    password: str,
    name: str | None = None,
) -> SeedResult:
    """Idempotently create the configured admin account regardless of other admins."""
    normalized_email = normalize_email(email)
    if not password or not password.strip():
        raise ValueError("Admin password must not be empty.")

    resolved_name = (
        (name if name is not None else os.getenv("ADMIN_SEED_NAME", DEFAULT_ADMIN_NAME)).strip()
        or DEFAULT_ADMIN_NAME
    )

    try:
        async with db.begin():
            await acquire_admin_seed_lock(db)

            existing_user = await _lookup_user_by_email(db, normalized_email)
            if existing_user is not None:
                return _existing_user_result(existing_user)

            admin = User(
                email=normalized_email,
                hashed_password=hash_password(password),
                is_admin=True,
                Name=resolved_name,
                Phone_Number=None,
            )
            db.add(admin)
            await db.flush()

            return SeedResult(
                created=True,
                existing_email=admin.email,
                reason="created",
                user_id=admin.id,
            )
    except IntegrityError:
        async with db.begin():
            existing_user = await _lookup_user_by_email(db, normalized_email)
            if existing_user is not None:
                return _existing_user_result(existing_user)
        raise


def read_configuration() -> tuple[str, str]:
    raw_email = os.getenv("ADMIN_SEED_EMAIL", DEFAULT_ADMIN_EMAIL).strip()
    password = os.getenv("ADMIN_SEED_PASSWORD", "")

    try:
        email = normalize_email(str(TypeAdapter(EmailStr).validate_python(raw_email)))
    except ValidationError as exc:
        raise ValueError("ADMIN_SEED_EMAIL must be a valid email address.") from exc

    if not password or not password.strip():
        raise ValueError("ADMIN_SEED_PASSWORD environment variable is required.")

    return email, password


async def verify_existing_password(db: AsyncSession, *, email: str, password: str) -> bool:
    normalized_email = normalize_email(email)
    user = await _lookup_user_by_email(db, normalized_email)
    if not user or not user.is_admin or not user.hashed_password:
        return False
    try:
        return bool(verify_password(password, user.hashed_password))
    except (ValueError, TypeError):
        return False


async def run() -> int:
    email, password = read_configuration()

    try:
        async with AsyncSessionLocal() as db:
            seeded = await seed_admin(db, email=email, password=password)

            if seeded.reason == "email_exists":
                print(
                    f"Configured admin email '{seeded.existing_email}' belongs to a non-admin account. "
                    "No account was changed or promoted."
                )
                return 1

            if seeded.reason == "admin_exists":
                matches_configured_password = await verify_existing_password(
                    db,
                    email=email,
                    password=password,
                )
                if matches_configured_password:
                    print(
                        "Configured admin account already exists. "
                        "Existing account and password were preserved."
                    )
                else:
                    print(
                        "Configured admin account already exists; existing password differs from "
                        "the configured seed password and was preserved (no reset performed)."
                    )
                print(f"Existing admin email: {seeded.existing_email}")
                return 0

            if seeded.created:
                print(f"Admin account created: {seeded.existing_email}")

                verified = await verify_existing_password(
                    db,
                    email=email,
                    password=password,
                )
                if not verified:
                    raise RuntimeError("Created admin password verification failed.")

                print("Admin password hash verification passed.")
        return 0
    except (IntegrityError, SQLAlchemyError) as exc:
        print(
            "Admin seeding failed due to a database or transaction error. "
            "Migrations and database availability must be checked."
        )
        raise SystemExit(1) from exc
    finally:
        await engine.dispose()


def main() -> None:
    try:
        raise SystemExit(asyncio.run(run()))
    except ValueError as exc:
        print(f"Admin seeding failed: {exc}")
        raise SystemExit(1) from None
    except SQLAlchemyError:
        raise


if __name__ == "__main__":
    main()
