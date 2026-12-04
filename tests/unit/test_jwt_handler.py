# tests/unit/test_jwt_handler.py
"""
Unit tests for JWT token handling functions.
Tests the create_access_token and decode_access_token functions with mocked environment.
"""

import pytest
import os
from unittest.mock import patch
from datetime import datetime, timezone, timedelta
from jose import JWTError


# Mock environment variables before importing the module
@pytest.fixture(autouse=True)
def setup_jwt_env():
    """Set up JWT environment variables for all tests in this module."""
    with patch.dict(
        os.environ,
        {
            "JWT_SECRET_KEY": "test-secret-key-for-testing",
            "JWT_ALGORITHM": "HS256",
            "ACCESS_TOKEN_EXPIRE_MINUTES": "30",
        },
    ):
        yield


class TestCreateAccessToken:
    """Tests for the create_access_token function."""

    def test_create_access_token_returns_string(self):
        """Test that create_access_token returns a string token."""
        # Import inside test to use mocked env
        from src.auth.jwt_handler import create_access_token

        data = {"email": "test@example.com", "is_admin": False}
        token = create_access_token(data)
        assert isinstance(token, str)
        assert len(token) > 0

    def test_create_access_token_contains_expected_data(self):
        """Test that the token contains the expected payload data."""
        from src.auth.jwt_handler import create_access_token, decode_access_token

        data = {"email": "test@example.com", "is_admin": True}
        token = create_access_token(data)
        decoded = decode_access_token(token)

        assert decoded["email"] == "test@example.com"
        assert decoded["is_admin"] is True

    def test_create_access_token_includes_expiration(self):
        """Test that the token includes an expiration claim."""
        from src.auth.jwt_handler import create_access_token, decode_access_token

        data = {"email": "test@example.com"}
        token = create_access_token(data)
        decoded = decode_access_token(token)

        assert "exp" in decoded

    def test_create_access_token_does_not_modify_original_data(self):
        """Test that the original data dictionary is not modified."""
        from src.auth.jwt_handler import create_access_token

        data = {"email": "test@example.com", "is_admin": False}
        original_data = data.copy()
        create_access_token(data)

        assert data == original_data

    def test_create_access_token_with_empty_data(self):
        """Test that create_access_token handles empty data."""
        from src.auth.jwt_handler import create_access_token

        data = {}
        token = create_access_token(data)
        assert isinstance(token, str)

    def test_create_access_token_with_additional_claims(self):
        """Test that create_access_token handles additional custom claims."""
        from src.auth.jwt_handler import create_access_token, decode_access_token

        data = {
            "email": "test@example.com",
            "is_admin": False,
            "user_id": 123,
            "custom_claim": "custom_value",
        }
        token = create_access_token(data)
        decoded = decode_access_token(token)

        assert decoded["user_id"] == 123
        assert decoded["custom_claim"] == "custom_value"

    def test_create_access_token_includes_unique_jti(self):
        """Test that each created access token has a distinct jti claim."""
        from src.auth.jwt_handler import create_access_token, decode_access_token

        data = {"email": "test@example.com", "is_admin": False}
        token_one = create_access_token(data)
        token_two = create_access_token(data)

        decoded_one = decode_access_token(token_one)
        decoded_two = decode_access_token(token_two)

        assert isinstance(decoded_one.get("jti"), str) and decoded_one["jti"]
        assert isinstance(decoded_two.get("jti"), str) and decoded_two["jti"]
        assert decoded_one["jti"] != decoded_two["jti"]


class TestDecodeAccessToken:
    """Tests for the decode_access_token function."""

    def test_decode_access_token_returns_dict(self):
        """Test that decode_access_token returns a dictionary."""
        from src.auth.jwt_handler import create_access_token, decode_access_token

        data = {"email": "test@example.com"}
        token = create_access_token(data)
        decoded = decode_access_token(token)

        assert isinstance(decoded, dict)

    def test_decode_access_token_invalid_token_raises_error(self):
        """Test that decoding an invalid token raises JWTError."""
        from src.auth.jwt_handler import decode_access_token

        invalid_token = "invalid.token.string"
        with pytest.raises(JWTError):
            decode_access_token(invalid_token)

    def test_decode_access_token_tampered_token_raises_error(self):
        """Test that decoding a tampered token raises JWTError."""
        from src.auth.jwt_handler import create_access_token, decode_access_token

        data = {"email": "test@example.com"}
        token = create_access_token(data)
        # Tamper with the token
        tampered_token = token[:-5] + "XXXXX"

        with pytest.raises(JWTError):
            decode_access_token(tampered_token)

    def test_decode_access_token_empty_string_raises_error(self):
        """Test that decoding an empty string raises JWTError."""
        from src.auth.jwt_handler import decode_access_token

        with pytest.raises(JWTError):
            decode_access_token("")

    def test_decode_access_token_preserves_data_types(self):
        """Test that decode preserves the data types of the original payload."""
        from src.auth.jwt_handler import create_access_token, decode_access_token

        data = {
            "email": "test@example.com",
            "is_admin": True,
            "count": 42,
        }
        token = create_access_token(data)
        decoded = decode_access_token(token)

        assert isinstance(decoded["email"], str)
        assert isinstance(decoded["is_admin"], bool)
        assert isinstance(decoded["count"], int)
