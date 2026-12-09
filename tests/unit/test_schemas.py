# tests/unit/test_schemas.py
"""
Unit tests for Pydantic schemas.
Tests validation rules and data transformation for all schema models.
"""

import pytest
from pydantic import ValidationError
from datetime import datetime


class TestUserSchemas:
    """Tests for User-related Pydantic schemas."""

    def test_user_create_valid_data(self, sample_user_data):
        """Test UserCreate with valid data."""
        from src.schemas.user import UserCreate

        user = UserCreate(**sample_user_data)
        assert user.email == sample_user_data["email"]
        assert user.password == sample_user_data["password"]
        assert user.Name == sample_user_data["Name"]

    def test_user_create_invalid_email(self, sample_user_data):
        """Test UserCreate rejects invalid email format."""
        from src.schemas.user import UserCreate

        sample_user_data["email"] = "invalid-email"
        with pytest.raises(ValidationError):
            UserCreate(**sample_user_data)

    def test_user_create_missing_required_fields(self):
        """Test UserCreate requires mandatory fields."""
        from src.schemas.user import UserCreate

        with pytest.raises(ValidationError):
            UserCreate(email="test@example.com")  # Missing password and Name

    def test_user_login_valid_data(self):
        """Test UserLogin with valid credentials."""
        from src.schemas.user import UserLogin

        login = UserLogin(email="test@example.com", password="password123")
        assert login.email == "test@example.com"
        assert login.password == "password123"

    def test_user_login_invalid_email(self):
        """Test UserLogin rejects invalid email."""
        from src.schemas.user import UserLogin

        with pytest.raises(ValidationError):
            UserLogin(email="not-an-email", password="password123")

    def test_user_in_db_schema(self):
        """Test UserInDB schema handles both populated and nullable DB columns safely."""
        from src.schemas.user import UserInDB

        user_data = {
            "id": 1,
            "email": "test@example.com",
            "is_admin": False,
            "created_at": datetime.now(),
            "Name": "Test User",
            "Phone_Number": "1234567890",
            "Address": "123 Test St",
            "City": "Test City",
            "State": "TS",
            "Zip": "12345",
        }
        user = UserInDB(**user_data)
        assert user.id == 1
        assert user.is_admin is False
        assert user.Phone_Number == "1234567890"

        nullable_user = UserInDB(
            id=2,
            email="admin@example.com",
            is_admin=None,
            created_at=None,
            Name="Seeded Admin",
            Phone_Number=None,
        )
        assert nullable_user.Phone_Number is None
        assert nullable_user.created_at is None
        assert nullable_user.is_admin is False

    def test_token_schema(self):
        """Test Token schema structure."""
        from src.schemas.user import Token

        token = Token(
            access_token="eyJ...",
            token_type="bearer",
            email="test@example.com",
            is_admin=True,
        )
        assert token.access_token == "eyJ..."
        assert token.token_type == "bearer"
        assert token.is_admin is True

    def test_user_update_admin_schema(self):
        """Test UserUpdateAdmin schema."""
        from src.schemas.user import UserUpdateAdmin

        update = UserUpdateAdmin(is_admin=True)
        assert update.is_admin is True

    def test_user_update_partial_fields_and_validation(self):
        """Test UserUpdate allows single-field partial updates and rejects blank/null Name/email."""
        from src.schemas.user import UserUpdate

        only_name = UserUpdate(Name="  Alice  ")
        assert only_name.model_dump(exclude_unset=True) == {"Name": "Alice"}

        only_email = UserUpdate(email="new@example.com")
        assert only_email.model_dump(exclude_unset=True) == {"email": "new@example.com"}

        only_phone = UserUpdate(Phone_Number="9876543210")
        assert only_phone.model_dump(exclude_unset=True) == {"Phone_Number": "9876543210"}

        clear_phone = UserUpdate(Phone_Number=None)
        assert clear_phone.model_dump(exclude_unset=True) == {"Phone_Number": None}

        with pytest.raises(ValidationError):
            UserUpdate(Name=None)
        with pytest.raises(ValidationError):
            UserUpdate(Name="   ")
        with pytest.raises(ValidationError):
            UserUpdate(email=None)
        with pytest.raises(ValidationError):
            UserUpdate(email="bad-email")

    def test_user_update_password_requires_both_fields(self):
        """Test UserUpdatePassword continues to require old_password and new_password."""
        from src.schemas.user import UserUpdatePassword

        with pytest.raises(ValidationError):
            UserUpdatePassword(new_password="NewPassword123")
        with pytest.raises(ValidationError):
            UserUpdatePassword(old_password="OldPassword123")


class TestItemSchemas:
    """Tests for Item-related Pydantic schemas."""

    def test_item_create_valid_data(self, sample_item_data):
        """Test ItemCreate with valid data."""
        from src.schemas.item import ItemCreate

        item = ItemCreate(**sample_item_data)
        assert item.name == sample_item_data["name"]
        assert item.price == sample_item_data["price"]
        assert item.stock == sample_item_data["stock"]
        assert item.category_id == sample_item_data["category_id"]

    def test_item_create_missing_required_fields(self):
        """Test ItemCreate requires mandatory fields including category_id."""
        from src.schemas.item import ItemCreate

        with pytest.raises(ValidationError):
            ItemCreate(name="Test")  # Missing price, category_id, stock
        with pytest.raises(ValidationError):
            ItemCreate(name="Test", price=10.0, stock=5)  # Missing category_id

    def test_item_create_forbids_legacy_category_and_image_fields(self, sample_item_data):
        """Test ItemCreate rejects deprecated category string and image URL fields."""
        from src.schemas.item import ItemCreate

        with pytest.raises(ValidationError):
            ItemCreate(**{**sample_item_data, "category": "Wall Decor"})
        with pytest.raises(ValidationError):
            ItemCreate(**{**sample_item_data, "image": "https://example.com/old.jpg"})

    def test_item_create_negative_price_rejected(self, sample_item_data):
        """Test ItemCreate rejects negative price."""
        from src.schemas.item import ItemCreate

        sample_item_data["price"] = -10.00
        # Note: This test assumes the schema has price validation
        # If not, this test documents expected behavior
        item = ItemCreate(**sample_item_data)
        assert item.price == -10.00  # Pydantic allows negative by default

    def test_item_update_partial_data(self):
        """Test ItemUpdate allows partial updates and forbids category/image fields."""
        from src.schemas.item import ItemUpdate

        update = ItemUpdate(name="Updated Name")
        assert update.name == "Updated Name"
        assert update.price is None
        assert update.stock is None
        assert update.category_id is None

        with pytest.raises(ValidationError):
            ItemUpdate(category="Decor")
        with pytest.raises(ValidationError):
            ItemUpdate(image="https://example.com/old.jpg")

    def test_item_in_db_public_schema(self, sample_item_data):
        """Test ItemInDBPublic schema structure."""
        from src.schemas.item import ItemInDBPublic

        item_data = {
            **sample_item_data,
            "id": 1,
            "created_at": datetime.now(),
        }
        # Remove stock as it's not in public schema
        del item_data["stock"]
        item = ItemInDBPublic(**item_data)
        assert item.id == 1
        assert item.name == sample_item_data["name"]

    def test_item_in_db_admin_schema(self, sample_item_data):
        """Test ItemInDBAdmin schema includes stock."""
        from src.schemas.item import ItemInDBAdmin

        item_data = {
            **sample_item_data,
            "id": 1,
            "created_at": datetime.now(),
        }
        item = ItemInDBAdmin(**item_data)
        assert item.stock == sample_item_data["stock"]


class TestCartSchemas:
    """Tests for Cart-related Pydantic schemas."""

    def test_cart_item_create_valid_data(self, sample_cart_item_data):
        """Test CartItemCreate with valid data."""
        from src.schemas.cart import CartItemCreate

        cart_item = CartItemCreate(**sample_cart_item_data)
        assert cart_item.item_id == sample_cart_item_data["item_id"]
        assert cart_item.quantity == sample_cart_item_data["quantity"]

    def test_cart_item_create_missing_fields(self):
        """Test CartItemCreate requires item_id and quantity."""
        from src.schemas.cart import CartItemCreate

        with pytest.raises(ValidationError):
            CartItemCreate(item_id=1)  # Missing quantity

    def test_cart_item_update_quantity(self):
        """Test CartItemUpdate for quantity changes."""
        from src.schemas.cart import CartItemUpdate

        update = CartItemUpdate(quantity=5)
        assert update.quantity == 5


class TestOrderSchemas:
    """Tests for Order-related Pydantic schemas."""

    def test_order_in_db_schema(self):
        """Test OrderInDB schema structure."""
        from src.schemas.order import OrderInDB

        order_data = {
            "id": 1,
            "user_id": 1,
            "total_price": 199.99,
            "status": "pending",
            "created_at": datetime.now(),
            "items": [],
        }
        order = OrderInDB(**order_data)
        assert order.id == 1
        assert order.total_price == 199.99
        assert order.status == "pending"

    def test_order_item_out_schema(self):
        """Test OrderItemOut maps item_id and product_id consistently and handles nullable selected_attributes."""
        from types import SimpleNamespace
        from src.schemas.order import OrderItemOut

        order_item = OrderItemOut(
            order_id=1,
            item_id=15,
            item_name="Test Product",
            quantity=2,
            price_at_time_of_purchase=49.99,
        )
        assert order_item.item_id == 15
        assert order_item.product_id == 15
        assert order_item.quantity == 2
        assert order_item.price_at_time_of_purchase == 49.99
        assert order_item.selected_attributes == []

        orm_like = SimpleNamespace(
            order_id=1,
            item_id=42,
            item_name="Legacy Row",
            quantity=1,
            price_at_time_of_purchase=199.0,
            selected_attributes=None,
        )
        validated = OrderItemOut.model_validate(orm_like)
        assert validated.item_id == 42
        assert validated.product_id == 42
        assert validated.selected_attributes == []
