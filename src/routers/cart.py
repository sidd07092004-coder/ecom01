# src/routers/cart.py

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import selectinload
from typing import List
from ..database import get_db
from ..models.cart import CartItem
from ..models.item import Item
from ..models.user import User
from ..schemas.cart import CartItemCreate, CartItemUpdate, CartItemInDB
from ..dependencies import get_current_user

router = APIRouter(prefix="/cart", tags=["Cart"])


def _build_cart_item_response(cart_item: CartItem) -> CartItemInDB:
    """Serialize a CartItem with its related Item into CartItemInDB."""
    if cart_item.item is None or cart_item.item_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Related product not found",
        )
    return CartItemInDB(
        id=cart_item.id,
        item_id=cart_item.item_id,
        quantity=cart_item.quantity,
        name=cart_item.item.name,
        category=cart_item.item.category,
        price=cart_item.item.price,
        image=cart_item.item.image,
    )


@router.get("/", response_model=List[CartItemInDB])
async def get_cart(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Retrieves the current user's persistent cart.
    """
    query = select(CartItem).where(CartItem.user_id == current_user.id).options(selectinload(CartItem.item))
    result = await db.execute(query)
    cart_items = result.scalars().all()
    valid_cart_items = [
        item for item in cart_items
        if item.item is not None and item.item_id is not None
    ]
    return [_build_cart_item_response(item) for item in valid_cart_items]


@router.post("/", response_model=CartItemInDB, status_code=status.HTTP_201_CREATED)
async def add_item_to_cart(
    item: CartItemCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Adds a new item to the user's cart or updates the quantity if it already exists.
    Includes a check to ensure enough stock is available.
    """
    item_query = select(Item).where(Item.id == item.item_id)
    result = await db.execute(item_query)
    db_item = result.scalars().first()
    if not db_item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Item not found",
        )

    cart_item_query = select(CartItem).where(
        (CartItem.user_id == current_user.id) & (CartItem.item_id == item.item_id)
    ).options(selectinload(CartItem.item))
    result = await db.execute(cart_item_query)
    existing_cart_item = result.scalars().first()

    new_quantity = item.quantity
    if existing_cart_item:
        new_quantity += existing_cart_item.quantity

    if new_quantity > db_item.stock:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Insufficient stock for '{db_item.name}'. Only {db_item.stock} available.",
        )

    if existing_cart_item:
        existing_cart_item.quantity = new_quantity
        await db.commit()
        await db.refresh(existing_cart_item, attribute_names=["id", "item_id", "quantity", "item"])
        return _build_cart_item_response(existing_cart_item)

    new_cart_item = CartItem(
        user_id=current_user.id,
        item_id=item.item_id,
        quantity=item.quantity,
    )
    db.add(new_cart_item)
    await db.commit()
    await db.refresh(new_cart_item, attribute_names=["id", "item_id", "quantity", "item"])
    return _build_cart_item_response(new_cart_item)


@router.put("/{item_id}", response_model=CartItemInDB)
async def update_cart_item(
    item_id: int,
    update_data: CartItemUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Updates the quantity of a specific item in the user's cart.
    Includes a check to ensure enough stock is available for the new quantity.
    """
    if update_data.quantity <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Quantity must be greater than zero",
        )

    cart_item_query = select(CartItem).where(
        (CartItem.user_id == current_user.id) & (CartItem.item_id == item_id)
    ).options(selectinload(CartItem.item))
    result = await db.execute(cart_item_query)
    cart_item = result.scalars().first()

    if not cart_item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Item not found in cart",
        )

    if cart_item.item is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Related product not found",
        )

    if update_data.quantity > cart_item.item.stock:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Insufficient stock for '{cart_item.item.name}'. Only {cart_item.item.stock} available.",
        )

    cart_item.quantity = update_data.quantity
    try:
        await db.commit()
        await db.refresh(cart_item, attribute_names=["id", "item_id", "quantity", "item"])
    except SQLAlchemyError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update cart item",
        ) from exc

    return _build_cart_item_response(cart_item)


@router.delete("/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_item_from_cart(
    item_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Removes a specific item from the user's cart.
    """
    delete_query = delete(CartItem).where(
        (CartItem.user_id == current_user.id) & (CartItem.item_id == item_id)
    )
    result = await db.execute(delete_query)

    if result.rowcount == 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Item not found in cart",
        )

    await db.commit()
