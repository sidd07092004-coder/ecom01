# src/routers/admin.py

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update, delete, func
from sqlalchemy.orm import selectinload
from typing import List , Optional
from ..database import get_db
from ..models.user import User
from ..models.item import Item
from ..schemas.item import ItemInDBPublic, ItemCreate, ItemUpdate, ItemInDBAdmin
from ..schemas.user import UserInDB, UserUpdateAdmin
from ..models.order import Order, OrderItem
from ..schemas.order import OrderInDB
from ..dependencies import get_admin_user

router = APIRouter(prefix="/admin", tags=["Admin"])

@router.get("/users", response_model=List[UserInDB])
async def get_all_users(
    db: AsyncSession = Depends(get_db), 
    current_user: User = Depends(get_admin_user)
):
    """
    Retrieves a list of all users. Only accessible by admins.
    """
    users_query = select(User)
    result = await db.execute(users_query)
    users = result.scalars().all()
    return users

@router.put("/users/{user_id}/admin", response_model=UserInDB)
async def update_user_admin_status(
    user_id: int, 
    update_data: UserUpdateAdmin, 
    db: AsyncSession = Depends(get_db), 
    current_user: User = Depends(get_admin_user)
):
    """
    Updates a user's admin status. Only accessible by admins.
    """
    user_query = select(User).where(User.id == user_id)
    result = await db.execute(user_query)
    user = result.scalars().first()
    
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )

    user.is_admin = update_data.is_admin
    await db.commit()
    await db.refresh(user)
    return user

@router.delete("/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(
    user_id: int, 
    db: AsyncSession = Depends(get_db), 
    current_user: User = Depends(get_admin_user)
):
    """
    Deletes a user from the database. Only accessible by admins.
    """
    user_query = select(User).where(User.id == user_id)
    result = await db.execute(user_query)
    user = result.scalars().first()
    
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )
    
    await db.delete(user)
    await db.commit()
    return {"message": "User deleted successfully"}

@router.get("/products/search", response_model=List[ItemInDBAdmin])
async def search_admin_products(q: Optional[str] = None, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_admin_user)):
    """
    Performs a case-insensitive search for items based on name, description, or category.
    Includes stock information and is only accessible by admins.
    """
    query = select(Item)
    if q:
        search_term = f"%{q.lower()}%"
        query = query.where(
            func.lower(Item.name).like(search_term) |
            func.lower(Item.description).like(search_term) |
            func.lower(Item.category).like(search_term)
        )
    
    result = await db.execute(query)
    items = result.scalars().all()
    return items

@router.get("/orders/search", response_model=List[OrderInDB])
async def search_admin_orders(q: Optional[str] = None, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_admin_user)):
    """
    Performs a case-insensitive search on orders by product name or email.
    Only accessible by admins.
    """
    query = select(Order).options(
        selectinload(Order.user),
        selectinload(Order.items).selectinload(OrderItem.item)
    )

    if q:
        search_term = f"%{q.lower()}%"
        query = query.join(Order.user).where(
            func.lower(User.email).like(search_term)
        )
        
        # Check if the search term also matches an item name
        # We need to perform the search across the joined tables
        item_query = select(Order).options(
            selectinload(Order.user),
            selectinload(Order.items).selectinload(OrderItem.item)
        ).join(Order.items).join(Item).where(
            func.lower(Item.name).like(search_term)
        )
        
        item_results = await db.execute(item_query)
        item_orders = item_results.scalars().unique().all()

        user_results = await db.execute(query)
        user_orders = user_results.scalars().unique().all()
        
        # Combine and deduplicate the results
        combined_orders = {order.id: order for order in user_orders}
        combined_orders.update({order.id: order for order in item_orders})
        
        return list(combined_orders.values())
        
    result = await db.execute(query)
    orders = result.scalars().unique().all()
    return orders