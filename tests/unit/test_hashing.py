# tests/unit/test_hashing.py
"""
Unit tests for password hashing functions.
Tests the hash_password and verify_password functions in isolation.
"""

import pytest
from src.auth.hashing import hash_password, verify_password


class TestHashPassword:
    """Tests for the hash_password function."""

    def test_hash_password_returns_string(self):
        """Test that hash_password returns a string."""
        password = "testpassword123"
        hashed = hash_password(password)
        assert isinstance(hashed, str)

    def test_hash_password_not_equal_to_plain_password(self):
        """Test that the hashed password is different from the plain password."""
        password = "testpassword123"
        hashed = hash_password(password)
        assert hashed != password

    def test_hash_password_produces_different_hashes_for_same_password(self):
        """Test that hashing the same password twice produces different hashes (due to salting)."""
        password = "testpassword123"
        hash1 = hash_password(password)
        hash2 = hash_password(password)
        # Hashes should be different due to unique salts
        assert hash1 != hash2

    def test_hash_password_with_empty_string(self):
        """Test that hash_password handles empty strings."""
        password = ""
        hashed = hash_password(password)
        assert isinstance(hashed, str)
        assert len(hashed) > 0

    def test_hash_password_with_special_characters(self):
        """Test that hash_password handles special characters."""
        password = "p@$$w0rd!#$%^&*()"
        hashed = hash_password(password)
        assert isinstance(hashed, str)

    def test_hash_password_with_unicode_characters(self):
        """Test that hash_password handles unicode characters."""
        password = "пароль密码كلمة السر"
        hashed = hash_password(password)
        assert isinstance(hashed, str)


class TestVerifyPassword:
    """Tests for the verify_password function."""

    def test_verify_password_returns_true_for_correct_password(self):
        """Test that verify_password returns True for a matching password."""
        password = "testpassword123"
        hashed = hash_password(password)
        assert verify_password(password, hashed) is True

    def test_verify_password_returns_false_for_incorrect_password(self):
        """Test that verify_password returns False for a non-matching password."""
        password = "testpassword123"
        wrong_password = "wrongpassword456"
        hashed = hash_password(password)
        assert verify_password(wrong_password, hashed) is False

    def test_verify_password_with_empty_password(self):
        """Test that verify_password handles empty password correctly."""
        password = ""
        hashed = hash_password(password)
        assert verify_password(password, hashed) is True
        assert verify_password("notempty", hashed) is False

    def test_verify_password_with_special_characters(self):
        """Test that verify_password handles special characters."""
        password = "p@$$w0rd!#$%^&*()"
        hashed = hash_password(password)
        assert verify_password(password, hashed) is True

    def test_verify_password_case_sensitive(self):
        """Test that password verification is case-sensitive."""
        password = "TestPassword123"
        hashed = hash_password(password)
        assert verify_password(password, hashed) is True
        assert verify_password("testpassword123", hashed) is False
        assert verify_password("TESTPASSWORD123", hashed) is False
