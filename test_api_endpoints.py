# test_api_endpoints.py

import pytest
import httpx
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete
from src.database import get_db, Base, engine, AsyncSessionLocal
from src.main import app
from src.models.user import User
from src.models.item import Item
from src.models.cart import CartItem
from src.models.order import Order, OrderItem
from src.auth.hashing import hash_password
from src.schemas.user import Token

# A helper function for testing to get a new db session
async def get_db_for_test():
    async with AsyncSessionLocal() as session:
        yield session

# --- Fixtures for Test Environment Setup ---

@pytest.fixture(scope="module")
async def test_db():
    """Fixture to set up a clean database for all tests in the module."""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    
    # We yield a session for the module-scoped fixtures to use
    async with AsyncSessionLocal() as session:
        yield session
    
    # Drop all tables after the module tests are complete
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)

@pytest.fixture(scope="function")
async def admin_client(test_db: AsyncSession):
    """Provides a client authenticated as an administrator."""
    # Ensure a clean slate for users at the beginning of the function scope
    await test_db.execute(delete(User))
    await test_db.commit()

    hashed_password = hash_password("adminpass")
    admin_user = User(email="admin@example.com", hashed_password=hashed_password, is_admin=True)
    test_db.add(admin_user)
    await test_db.commit()
    await test_db.refresh(admin_user)

    # Use a regular httpx client to perform the login and get the token
    async with httpx.AsyncClient(app=app, base_url="http://test") as client:
        response = await client.post("/auth/login", data={"username": "admin@example.com", "password": "adminpass"})
        token = response.json().get("access_token")
        
        # Override the database dependency to use our test session
        app.dependency_overrides[get_db] = get_db_for_test
        
        # Yield a new client with the auth token for subsequent tests
        yield httpx.AsyncClient(app=app, base_url="http://test", headers={"Authorization": f"Bearer {token}"})
        app.dependency_overrides.pop(get_db)

@pytest.fixture(scope="function")
async def user_client(test_db: AsyncSession):
    """Provides a client authenticated as a regular user."""
    # Ensure a clean slate for users at the beginning of the function scope
    # (The admin_client fixture already cleans up, but we'll do it here for isolation)
    await test_db.execute(delete(User))
    await test_db.commit()

    hashed_password = hash_password("userpass")
    test_user = User(email="user@example.com", hashed_password=hashed_password, is_admin=False)
    test_db.add(test_user)
    await test_db.commit()
    await test_db.refresh(test_user)

    # Use a regular httpx client to perform the login and get the token
    async with httpx.AsyncClient(app=app, base_url="http://test") as client:
        response = await client.post("/auth/login", data={"username": "user@example.com", "password": "userpass"})
        token = response.json().get("access_token")

        # Override the database dependency to use our test session
        app.dependency_overrides[get_db] = get_db_for_test
        
        # Yield a new client with the auth token for subsequent tests
        yield httpx.AsyncClient(app=app, base_url="http://test", headers={"Authorization": f"Bearer {token}"})
        app.dependency_overrides.pop(get_db)

@pytest.fixture(scope="function")
async def test_item(test_db: AsyncSession):
    """Creates a test item for a single test."""
    # Ensure a clean slate for items for each test
    await test_db.execute(delete(Item))
    
    new_item = Item(name="Test Item", description="A test item.", price=10.0, category="electronics", image="test.png")
    test_db.add(new_item)
    await test_db.commit()
    await test_db.refresh(new_item)
    return new_item

@pytest.fixture(scope="function")
async def cleanup(test_db: AsyncSession):
    """Cleans up cart items and orders after a test to ensure isolation."""
    await test_db.execute(delete(CartItem))
    await test_db.execute(delete(OrderItem))
    await test_db.execute(delete(Order))
    await test_db.commit()

# --- Tests for Auth Endpoints ---

@pytest.mark.asyncio
async def test_signup_success(user_client: httpx.AsyncClient, cleanup: None, test_db: AsyncSession):
    response = await user_client.post("/auth/signup", json={"email": "newuser@test.com", "password": "newpass"})
    assert response.status_code == 201
    assert "User created successfully" in response.json()["message"]

@pytest.mark.asyncio
async def test_signup_existing_email(user_client: httpx.AsyncClient, cleanup: None):
    response = await user_client.post("/auth/signup", json={"email": "user@example.com", "password": "pass"})
    assert response.status_code == 409
    assert response.json()["detail"] == "Email already registered"

@pytest.mark.asyncio
async def test_login_success(user_client: httpx.AsyncClient, cleanup: None, test_item: Item):
    response = await user_client.post("/auth/login", data={"username": "user@example.com", "password": "userpass"})
    assert response.status_code == 200
    token_data = response.json()
    assert "access_token" in token_data
    assert token_data["token_type"] == "bearer"
    assert token_data["email"] == "user@example.com"
    assert token_data["is_admin"] is False

@pytest.mark.asyncio
async def test_login_incorrect_password(user_client: httpx.AsyncClient, cleanup: None, test_item: Item):
    response = await user_client.post("/auth/login", data={"username": "user@example.com", "password": "wrongpassword"})
    assert response.status_code == 400
    assert response.json()["detail"] == "Incorrect email or password"

# --- Tests for Admin Endpoints ---

@pytest.mark.asyncio
async def test_get_all_users_as_admin(admin_client: httpx.AsyncClient, cleanup: None, test_item: Item):
    response = await admin_client.get("/admin/users")
    assert response.status_code == 200
    users = response.json()
    assert len(users) >= 2 # Should have at least admin and user
    user_data = users[0]
    assert "id" in user_data
    assert "email" in user_data
    assert "is_admin" in user_data
    assert "created_at" in user_data

@pytest.mark.asyncio
async def test_get_all_users_as_non_admin(user_client: httpx.AsyncClient, cleanup: None, test_item: Item):
    response = await user_client.get("/admin/users")
    assert response.status_code == 403
    assert response.json()["detail"] == "You do not have permission to access this resource"

@pytest.mark.asyncio
async def test_update_user_admin_status_as_admin(admin_client: httpx.AsyncClient, cleanup: None, test_db: AsyncSession, test_item: Item):
    hashed_password = hash_password("testpass")
    test_user = User(email="toupdate@example.com", hashed_password=hashed_password, is_admin=False)
    test_db.add(test_user)
    await test_db.commit()
    await test_db.refresh(test_user)

    response = await admin_client.patch(f"/admin/users/{test_user.id}/admin_status", json={"is_admin": True})
    assert response.status_code == 200
    assert response.json()["is_admin"] is True

    updated_user_query = select(User).where(User.id == test_user.id)
    updated_user_result = await test_db.execute(updated_user_query)
    updated_user = updated_user_result.scalars().first()
    assert updated_user.is_admin is True

@pytest.mark.asyncio
async def test_update_user_admin_status_as_non_admin(user_client: httpx.AsyncClient, cleanup: None, test_db: AsyncSession, test_item: Item):
    hashed_password = hash_password("testpass")
    test_user = User(email="toupdate2@example.com", hashed_password=hashed_password, is_admin=False)
    test_db.add(test_user)
    await test_db.commit()
    await test_db.refresh(test_user)
    
    response = await user_client.patch(f"/admin/users/{test_user.id}/admin_status", json={"is_admin": True})
    assert response.status_code == 403
    assert response.json()["detail"] == "You do not have permission to access this resource"

@pytest.mark.asyncio
async def test_delete_user_as_admin(admin_client: httpx.AsyncClient, cleanup: None, test_db: AsyncSession, test_item: Item):
    hashed_password = hash_password("todeletepass")
    user_to_delete = User(email="todelete@example.com", hashed_password=hashed_password, is_admin=False)
    test_db.add(user_to_delete)
    await test_db.commit()
    await test_db.refresh(user_to_delete)
    
    response = await admin_client.delete(f"/admin/users/{user_to_delete.id}")
    assert response.status_code == 204
    
    deleted_user_query = select(User).where(User.id == user_to_delete.id)
    deleted_user_result = await test_db.execute(deleted_user_query)
    deleted_user = deleted_user_result.scalars().first()
    assert deleted_user is None

@pytest.mark.asyncio
async def test_delete_user_as_non_admin(user_client: httpx.AsyncClient, cleanup: None, test_db: AsyncSession, test_item: Item):
    hashed_password = hash_password("todeletepass2")
    user_to_delete = User(email="todelete2@example.com", hashed_password=hashed_password, is_admin=False)
    test_db.add(user_to_delete)
    await test_db.commit()
    await test_db.refresh(user_to_delete)
    
    response = await user_client.delete(f"/admin/users/{user_to_delete.id}")
    assert response.status_code == 403
    assert response.json()["detail"] == "You do not have permission to access this resource"

# --- Tests for Items Endpoints ---

@pytest.mark.asyncio
async def test_create_item_as_admin(admin_client: httpx.AsyncClient, cleanup: None, test_item: Item):
    item_data = {"name": "New Admin Item", "description": "Desc.", "price": 1.0, "category": "test"}
    response = await admin_client.post("/items/", json=item_data)
    assert response.status_code == 201
    assert response.json()["name"] == "New Admin Item"
    item_response = response.json()
    assert "id" in item_response
    assert "created_at" in item_response

@pytest.mark.asyncio
async def test_create_item_as_non_admin(user_client: httpx.AsyncClient, cleanup: None, test_item: Item):
    item_data = {"name": "New User Item", "description": "Desc.", "price": 1.0, "category": "test"}
    response = await user_client.post("/items/", json=item_data)
    assert response.status_code == 403
    assert response.json()["detail"] == "You do not have permission to access this resource"

@pytest.mark.asyncio
async def test_get_all_products(user_client: httpx.AsyncClient, cleanup: None, test_item: Item):
    response = await user_client.get("/items/products")
    assert response.status_code == 200
    products = response.json()
    assert len(products) == 1
    assert products[0]["name"] == "Test Item"
    assert "id" in products[0]
    assert "created_at" in products[0]

@pytest.mark.asyncio
async def test_get_single_product(user_client: httpx.AsyncClient, cleanup: None, test_item: Item):
    response = await user_client.get(f"/items/{test_item.id}")
    assert response.status_code == 200
    product = response.json()
    assert product["name"] == "Test Item"
    assert "id" in product
    assert "created_at" in product

@pytest.mark.asyncio
async def test_update_item_as_admin(admin_client: httpx.AsyncClient, cleanup: None, test_item: Item):
    update_data = {"name": "Updated Item", "price": 99.99}
    response = await admin_client.patch(f"/items/{test_item.id}", json=update_data)
    assert response.status_code == 200
    updated_item = response.json()
    assert updated_item["name"] == "Updated Item"
    assert updated_item["price"] == 99.99

@pytest.mark.asyncio
async def test_update_item_as_non_admin(user_client: httpx.AsyncClient, cleanup: None, test_item: Item):
    update_data = {"name": "Updated Item", "price": 99.99}
    response = await user_client.patch(f"/items/{test_item.id}", json=update_data)
    assert response.status_code == 403
    assert response.json()["detail"] == "You do not have permission to access this resource"

@pytest.mark.asyncio
async def test_delete_item_as_admin(admin_client: httpx.AsyncClient, cleanup: None, test_item: Item, test_db: AsyncSession):
    response = await admin_client.delete(f"/items/{test_item.id}")
    assert response.status_code == 204
    
    deleted_item_query = select(Item).where(Item.id == test_item.id)
    deleted_item_result = await test_db.execute(deleted_item_query)
    deleted_item = deleted_item_result.scalars().first()
    assert deleted_item is None

@pytest.mark.asyncio
async def test_delete_item_as_non_admin(user_client: httpx.AsyncClient, cleanup: None, test_item: Item):
    response = await user_client.delete(f"/items/{test_item.id}")
    assert response.status_code == 403
    assert response.json()["detail"] == "You do not have permission to access this resource"

# --- Tests for Cart Endpoints ---

@pytest.mark.asyncio
async def test_add_item_to_cart(user_client: httpx.AsyncClient, cleanup: None, test_item: Item):
    response = await user_client.post("/cart/", json={"item_id": test_item.id, "quantity": 2})
    assert response.status_code == 201
    cart_item = response.json()
    assert cart_item["item"]["id"] == test_item.id
    assert cart_item["quantity"] == 2
    assert "name" in cart_item["item"]
    assert "price" in cart_item["item"]
    assert "category" in cart_item["item"]

@pytest.mark.asyncio
async def test_get_cart_items(user_client: httpx.AsyncClient, cleanup: None, test_item: Item):
    await user_client.post("/cart/", json={"item_id": test_item.id, "quantity": 2})
    response = await user_client.get("/cart/")
    assert response.status_code == 200
    cart = response.json()
    assert len(cart["items"]) == 1
    assert cart["items"][0]["item"]["id"] == test_item.id
    assert cart["items"][0]["quantity"] == 2

@pytest.mark.asyncio
async def test_update_cart_item_quantity(user_client: httpx.AsyncClient, cleanup: None, test_item: Item):
    await user_client.post("/cart/", json={"item_id": test_item.id, "quantity": 2})
    response = await user_client.patch(f"/cart/{test_item.id}", json={"quantity": 5})
    assert response.status_code == 200
    updated_cart_item = response.json()
    assert updated_cart_item["quantity"] == 5

@pytest.mark.asyncio
async def test_remove_item_from_cart(user_client: httpx.AsyncClient, cleanup: None, test_item: Item):
    await user_client.post("/cart/", json={"item_id": test_item.id, "quantity": 1})
    response = await user_client.delete(f"/cart/{test_item.id}")
    assert response.status_code == 204
    
# --- Tests for Orders Endpoints ---

@pytest.mark.asyncio
async def test_place_order_from_cart(user_client: httpx.AsyncClient, cleanup: None, test_item: Item):
    await user_client.post("/cart/", json={"item_id": test_item.id, "quantity": 2})
    response = await user_client.post("/orders/")
    assert response.status_code == 201
    order = response.json()
    assert order["total_price"] == 20.0
    assert len(order["items"]) == 1
    order_item = order["items"][0]
    assert "item_id" in order_item
    assert "quantity" in order_item
    assert "price_at_time_of_purchase" in order_item
    
@pytest.mark.asyncio
async def test_get_my_orders(user_client: httpx.AsyncClient, cleanup: None, test_item: Item):
    await user_client.post("/cart/", json={"item_id": test_item.id, "quantity": 3})
    response = await user_client.post("/orders/")
    order_id = response.json()["id"]

    response = await user_client.get("/orders/")
    assert response.status_code == 200
    orders = response.json()
    assert len(orders) == 1
    assert orders[0]["total_price"] == 30.0
    order_data = orders[0]
    assert "id" in order_data
    assert "user_id" in order_data
    assert "status" in order_data
    assert "created_at" in order_data
    assert len(order_data["items"]) > 0

@pytest.mark.asyncio
async def test_get_single_order(user_client: httpx.AsyncClient, cleanup: None, test_item: Item):
    await user_client.post("/cart/", json={"item_id": test_item.id, "quantity": 2})
    response = await user_client.post("/orders/")
    order_id = response.json()["id"]

    response = await user_client.get(f"/orders/{order_id}")
    assert response.status_code == 200
    order_data = response.json()
    assert order_data["id"] == order_id
    assert order_data["total_price"] == 20.0
    assert len(order_data["items"]) == 1

@pytest.mark.asyncio
async def test_get_all_orders_as_admin(admin_client: httpx.AsyncClient, cleanup: None, user_client: httpx.AsyncClient, test_item: Item):
    # Place an order as a regular user
    await user_client.post("/cart/", json={"item_id": test_item.id, "quantity": 1})
    await user_client.post("/orders/")
    
    # Check that the admin can see it
    response = await admin_client.get("/admin/orders")
    assert response.status_code == 200
    orders = response.json()
    assert len(orders) > 0
    assert orders[0]["total_price"] == 10.0

@pytest.mark.asyncio
async def test_get_all_orders_as_non_admin(user_client: httpx.AsyncClient, cleanup: None):
    response = await user_client.get("/admin/orders")
    assert response.status_code == 403
    assert response.json()["detail"] == "You do not have permission to access this resource"
