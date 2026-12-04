"""Idempotently seed the initial Jugnu Arts administrator."""

import asyncio
import os
from dataclasses import dataclass

from dotenv import load_dotenv
from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

load_dotenv()

from src import models  # noqa: E402,F401
from src.auth.hashing import hash_password, verify_password  # noqa: E402
from src.database import AsyncSessionLocal, engine  # noqa: E402
from src.models import User  # noqa: E402


DEFAULT_ADMIN_EMAIL = "admin@example.com"
DEFAULT_ADMIN_NAME = "Administrator"
ADMIN_LOCK_NAME = "jugnuarts-initial-admin-seed"


@dataclass(frozen=True)
class SeedResult:
    created: bool
    existing_email: str | None = None
    reason: str = "admin_exists"
    user_id: int | None = None


async def acquire_initial_admin_lock(db: AsyncSession) -> None:
    """Serialize concurrent seed executions with PostgreSQL transaction locks."""
    bind = db.get_bind()
    if bind.dialect.name == "postgresql":
        await db.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:lock_name)::bigint)"),
            {"lock_name": ADMIN_LOCK_NAME},
        )


async def seed_admin(db: AsyncSession, *, email: str, password: str) -> SeedResult:
    async with db.begin():
        await acquire_initial_admin_lock(db)

        normalized_email = email.lower()
        email_result = await db.execute(
            select(User).where(text("LOWER(users.email) = LOWER(:email)")),
            {"email": normalized_email},
        )
        email_user = email_result.scalars().first()

        if email_user is not None:
            if not email_user.is_admin:
                return SeedResult(
                    created=False,
                    existing_email=email_user.email,
                    reason="email_exists",
                )
            return SeedResult(
                created=False,
                existing_email=email_user.email,
                reason="admin_exists",
                user_id=email_user.id,
            )

        admin_result = await db.execute(
            select(User)
            .where(User.is_admin.is_(True))
            .order_by(User.id)
            .limit(1)
        )
        existing_admin = admin_result.scalars().first()
        if existing_admin is not None:
            return SeedResult(
                created=False,
                existing_email=existing_admin.email,
                reason="admin_exists",
                user_id=existing_admin.id,
            )

        admin = User(
            email=email,
            hashed_password=hash_password(password),
            is_admin=True,
            Name=os.getenv("ADMIN_SEED_NAME", DEFAULT_ADMIN_NAME).strip()
            or DEFAULT_ADMIN_NAME,
            Phone_Number=None,
        )
        db.add(admin)

        try:
            await db.flush()
        except IntegrityError:
            raise

        return SeedResult(
            created=True,
            existing_email=email,
            reason="created",
            user_id=admin.id,
        )


def read_configuration() -> tuple[str, str]:
    raw_email = os.getenv("ADMIN_SEED_EMAIL", DEFAULT_ADMIN_EMAIL).strip()
    password = os.getenv("ADMIN_SEED_PASSWORD", "")

    try:
        email = str(TypeAdapter(EmailStr).validate_python(raw_email)).lower()
    except ValidationError as exc:
        raise ValueError("ADMIN_SEED_EMAIL must be a valid email address.") from exc

    if not password or not password.strip():
        raise ValueError("ADMIN_SEED_PASSWORD environment variable is required.")

    return email, password


async def verify_existing_password(db: AsyncSession, *, email: str, password: str) -> bool:
    result = await db.execute(
        select(User).where(text("LOWER(users.email) = LOWER(:email)")),
        {"email": email},
    )
    user = result.scalars().first()
    return bool(
        user
        and user.is_admin
        and verify_password(password, user.hashed_password)
    )


async def run() -> int:
    email, password = read_configuration()

    try:
        async with AsyncSessionLocal() as db:
            seeded = await seed_admin(db, email=email, password=password)

            if seeded.reason == "email_exists":
                print(
                    "Configured admin email belongs to a non-admin account. "
                    "No account was changed or promoted."
                )
                return 1

            if seeded.reason == "admin_exists":
                print("An admin account already exists. No account was changed.")
                print(f"Existing admin email: {seeded.existing_email}")
                return 0

            if seeded.created:
                print("Initial admin account created.")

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
