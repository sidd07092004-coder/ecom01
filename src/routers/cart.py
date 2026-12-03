# src/routers/cart.py

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update, delete
from sqlalchemy.orm import selectinload
from typing import List
from ..database import get_db
from ..models.cart import CartItem
from ..models.item import Item
from ..models.user import User
from ..schemas.cart import CartItemCreate, CartItemUpdate, CartItemInDB
from ..dependencies import get_current_user

router = APIRouter(prefix="/cart", tags=["Cart"])

@router.get("/", response_model=List[CartItemInDB])
async def get_cart(
    current_user: User = Depends(get_current_user), 
    db: AsyncSession = Depends(get_db)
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
    #for cart_item in cart_items:
    # Access the related item's name and price through the relationship
    # print(f"Item: {cart_item.item.name}, Price: ${cart_item.item.price}, Quantity: {cart_item.quantity}")
    flattened_cart = [
        CartItemInDB(
            id=item.id,
            item_id=item.item_id,
            quantity=item.quantity,
            name=item.item.name,
            category=item.item.category,
            price=item.item.price,
            image=item.item.image
        )
        for item in valid_cart_items
    ]
    return flattened_cart

@router.post("/", response_model=CartItemInDB, status_code=status.HTTP_201_CREATED)
async def add_item_to_cart(
    item: CartItemCreate, 
    current_user: User = Depends(get_current_user), 
    db: AsyncSession = Depends(get_db)
):
    """
    Adds a new item to the user's cart or updates the quantity if it already exists.
    Includes a check to ensure enough stock is available.
    """
    # Check if the item exists
    item_query = select(Item).where(Item.id == item.item_id)
    result = await db.execute(item_query)
    db_item = result.scalars().first()
    if not db_item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Item not found"
        )

    # Check if the item is already in the cart
    cart_item_query = select(CartItem).where(
        (CartItem.user_id == current_user.id) & (CartItem.item_id == item.item_id)
    ).options(selectinload(CartItem.item))
    result = await db.execute(cart_item_query)
    existing_cart_item = result.scalars().first()
    
    # Calculate the new total quantity
    new_quantity = item.quantity
    if existing_cart_item:
        new_quantity += existing_cart_item.quantity
    
    # Check if there is enough stock for the total quantity
    if new_quantity > db_item.stock:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Insufficient stock for '{db_item.name}'. Only {db_item.stock} available."
        )

    if existing_cart_item:
        # Update the quantity
        existing_cart_item.quantity = new_quantity
        await db.commit()
        await db.refresh(existing_cart_item, attribute_names=["item"])
        return CartItemInDB(
            id=existing_cart_item.id,
            item_id=existing_cart_item.item_id,
            quantity=existing_cart_item.quantity,
            name=existing_cart_item.item.name,
            category=existing_cart_item.item.category,
            price=existing_cart_item.item.price,
            image=existing_cart_item.item.image
        )
    else:
        # Add a new item to the cart
        new_cart_item = CartItem(
            user_id=current_user.id,
            item_id=item.item_id,
            quantity=item.quantity
        )
        db.add(new_cart_item)
        await db.commit()
        await db.refresh(new_cart_item, attribute_names=["item"])
        return CartItemInDB(
            id=new_cart_item.id,
            item_id=new_cart_item.item_id,
            quantity=new_cart_item.quantity,
            name=new_cart_item.item.name,
            category=new_cart_item.item.category,
            price=new_cart_item.item.price,
            image=new_cart_item.item.image
        )

@router.put("/{item_id}", response_model=CartItemInDB)
async def update_cart_item(
    item_id: int, 
    update_data: CartItemUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """
    Updates the quantity of a specific item in the user's cart.
    Includes a check to ensure enough stock is available for the new quantity.
    """
    cart_item_query = select(CartItem).where(
        (CartItem.user_id == current_user.id) & (CartItem.item_id == item_id)
    ).options(selectinload(CartItem.item))
    result = await db.execute(cart_item_query)
    cart_item = result.scalars().first()

    if not cart_item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Item not found in cart"
        )

    # Check if there is enough stock for the requested new quantity
    if update_data.quantity > cart_item.item.stock:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Insufficient stock for '{cart_item.item.name}'. Only {cart_item.item.stock} available."
        )

    # Update the quantity
    cart_item.quantity = update_data.quantity
    await db.commit()
    await db.refresh(cart_item)
    return cart_item

@router.delete("/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_item_from_cart(
    item_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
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
            detail="Item not found in cart"
        )
        
    await db.commit()
