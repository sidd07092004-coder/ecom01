# tests/unit/test_models.py
"""
Unit tests for SQLAlchemy models.
Tests model instantiation and attribute behavior.
Note: Models must all be imported together to resolve relationships.
"""

import pytest
from datetime import datetime

# Import all models together to resolve relationships
from src.models.user import User
from src.models.item import Item
from src.models.cart import CartItem
from src.models.order import Order, OrderItem


class TestUserModel:
    """Tests for the User SQLAlchemy model."""

    def test_user_model_creation(self):
        """Test User model can be instantiated."""
        user = User(
            email="test@example.com",
            hashed_password="hashedpassword123",
            Name="Test User",
            Phone_Number="1234567890",
            is_admin=False,
        )
        assert user.email == "test@example.com"
        assert user.Name == "Test User"
        assert user.is_admin is False

    def test_user_model_default_is_admin(self):
        """Test User model defaults is_admin to False (via SQLAlchemy default or None before flush)."""
        user = User(
            email="test@example.com",
            hashed_password="hashedpassword123",
            Name="Test User",
            Phone_Number="1234567890",
        )
        assert user.is_admin in (False, None)

    def test_user_model_admin_user(self):
        """Test User model can be created as admin."""
        admin = User(
            email="admin@example.com",
            hashed_password="hashedpassword123",
            Name="Admin User",
            Phone_Number="0987654321",
            is_admin=True,
        )
        assert admin.is_admin is True

    def test_user_model_optional_address_fields(self):
        """Test User model allows optional address fields."""
        user = User(
            email="test@example.com",
            hashed_password="hashedpassword123",
            Name="Test User",
            Phone_Number="1234567890",
            Address="123 Test St",
            City="Test City",
            State="TS",
            Zip="12345",
        )
        assert user.Address == "123 Test St"
        assert user.City == "Test City"


class TestItemModel:
    """Tests for the Item SQLAlchemy model."""

    def test_item_model_creation(self, sample_item_data):
        """Test Item model can be instantiated."""
        item = Item(**sample_item_data)
        assert item.name == sample_item_data["name"]
        assert item.price == sample_item_data["price"]
        assert item.stock == sample_item_data["stock"]

    def test_item_model_default_is_featured(self):
        """Test Item model defaults is_featured to False (or None before flush)."""
        item = Item(name="Test Item", price=10.00, category="Test", stock=10)
        assert item.is_featured in (False, None)

    def test_item_model_featured_item(self):
        """Test Item model can be created as featured."""
        item = Item(
            name="Featured Item",
            price=99.99,
            category="Featured",
            stock=50,
            is_featured=True,
        )
        assert item.is_featured is True

    def test_item_model_optional_fields(self):
        """Test Item model allows optional description and image."""
        item = Item(name="Minimal Item", price=5.00, category="Basic", stock=100)
        assert item.description is None
        assert item.image is None


class TestCartItemModel:
    """Tests for the CartItem SQLAlchemy model."""

    def test_cart_item_model_creation(self):
        """Test CartItem model can be instantiated."""
        cart_item = CartItem(user_id=1, item_id=1, quantity=2)
        assert cart_item.user_id == 1
        assert cart_item.item_id == 1
        assert cart_item.quantity == 2

    def test_cart_item_model_quantity_update(self):
        """Test CartItem quantity can be updated."""
        cart_item = CartItem(user_id=1, item_id=1, quantity=1)
        cart_item.quantity = 5
        assert cart_item.quantity == 5


class TestOrderModel:
    """Tests for the Order SQLAlchemy model."""

    def test_order_model_creation(self):
        """Test Order model can be instantiated."""
        order = Order(user_id=1, total_price=199.99, status="pending")
        assert order.user_id == 1
        assert order.total_price == 199.99
        assert order.status == "pending"

    def test_order_model_default_status(self):
        """Test Order model defaults status to pending (or None before flush)."""
        order = Order(user_id=1, total_price=50.00)
        assert order.status in ("pending", None)


class TestOrderItemModel:
    """Tests for the OrderItem SQLAlchemy model."""

    def test_order_item_model_creation(self):
        """Test OrderItem model can be instantiated."""
        order_item = OrderItem(
            order_id=1, item_id=1, quantity=2, price_at_time_of_purchase=49.99
        )
        assert order_item.order_id == 1
        assert order_item.item_id == 1
        assert order_item.quantity == 2
        assert order_item.price_at_time_of_purchase == 49.99
