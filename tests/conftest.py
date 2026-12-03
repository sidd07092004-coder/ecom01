# tests/conftest.py
"""
Pytest configuration and shared fixtures for unit tests.
Uses SQLite in-memory database to stub the real PostgreSQL database.
"""

import pytest
import os
from unittest.mock import patch, MagicMock

# Set test environment variables before importing app modules
os.environ["JWT_SECRET_KEY"] = "test-secret-key-for-testing-only"
os.environ["JWT_ALGORITHM"] = "HS256"
os.environ["ACCESS_TOKEN_EXPIRE_MINUTES"] = "30"
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///:memory:"


@pytest.fixture
def mock_env_vars():
    """Fixture to provide mock environment variables."""
    return {
        "JWT_SECRET_KEY": "test-secret-key-for-testing-only",
        "JWT_ALGORITHM": "HS256",
        "ACCESS_TOKEN_EXPIRE_MINUTES": "30",
    }


@pytest.fixture
def sample_user_data():
    """Fixture providing sample user data for tests."""
    return {
        "email": "test@example.com",
        "password": "testpassword123",
        "Name": "Test User",
        "Phone_Number": "1234567890",
        "Address": "123 Test St",
        "City": "Test City",
        "State": "TS",
        "Zip": "12345",
    }


@pytest.fixture
def sample_item_data():
    """Fixture providing sample item data for tests."""
    return {
        "name": "Test Product",
        "description": "A test product description",
        "price": 99.99,
        "category": "Electronics",
        "stock": 100,
        "is_featured": False,
        "image": "https://example.com/image.jpg",
    }


@pytest.fixture
def sample_cart_item_data():
    """Fixture providing sample cart item data for tests."""
    return {
        "item_id": 1,
        "quantity": 2,
    }


@pytest.fixture
def mock_db_session():
    """Create a mock database session for unit tests."""
    mock_session = MagicMock()
    mock_session.execute = MagicMock()
    mock_session.commit = MagicMock()
    mock_session.refresh = MagicMock()
    mock_session.add = MagicMock()
    mock_session.delete = MagicMock()
    return mock_session
