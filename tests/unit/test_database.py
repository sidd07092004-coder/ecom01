import pytest

from src.database import check_database_connection, engine


@pytest.mark.asyncio
async def test_database_connection_check_succeeds():
    try:
        await check_database_connection()
    finally:
        await engine.dispose()
