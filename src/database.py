# src/database.py

import os
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from sqlalchemy.orm import DeclarativeBase
from dotenv import load_dotenv

# Load environment variables from the .env file
load_dotenv()

# Get the database URL from the environment, with a fallback
DATABASE_URL = os.getenv("DATABASE_URL")

if not DATABASE_URL:
    raise ValueError("DATABASE_URL environment variable is not set")


# Create the asynchronous engine for PostgreSQL
engine = create_async_engine(DATABASE_URL)

# Create a session maker to manage database sessions
AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    autoflush=False,
    autocommit=False,
    expire_on_commit=False,
)


class Base(DeclarativeBase):
    """
    Base class for SQLAlchemy models.
    """

    pass


async def get_db() -> AsyncSession:
    """
    Dependency to get a new database session.
    This session is automatically closed after the request is finished.
    """
    db = AsyncSessionLocal()
    try:
        yield db
    finally:
        await db.close()


async def check_database_connection():
    """Verify that the configured database accepts connections."""
    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))
