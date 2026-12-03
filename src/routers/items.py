# src/routers/items.py

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from typing import List, Optional
from ..database import get_db
from ..models.item import Item
from ..schemas.item import ItemInDBPublic, ItemCreate, ItemUpdate, ItemInDBAdmin
from ..dependencies import get_current_user, get_admin_user
from ..models.user import User

router = APIRouter(prefix="/items", tags=["Items"])

@router.post("/", response_model=ItemInDBPublic, status_code=status.HTTP_201_CREATED)
async def create_item(
    item: ItemCreate, 
    db: AsyncSession = Depends(get_db), 
    current_user: User = Depends(get_admin_user)
):
    """
    Creates a new item. Only accessible by admins.
    """
    new_item = Item(**item.model_dump())
    db.add(new_item)
    await db.commit()
    await db.refresh(new_item)
    return new_item

@router.get("/products/search", response_model=List[ItemInDBPublic])
async def search_products(q: Optional[str] = None, db: AsyncSession = Depends(get_db)):
    """
    Performs a case-insensitive search for items based on name, description, or category.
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

@router.get("/admin_stock", response_model=List[ItemInDBAdmin])
async def get_all_items_with_stock(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_admin_user)):
    """
    Retrieves all items with their stock levels. Only accessible by admins.
    """
    query = select(Item)
    result = await db.execute(query)
    items = result.scalars().all()
    return items
@router.get("/homepage/latest", response_model=List[ItemInDBPublic])
async def get_latest_items(db: AsyncSession = Depends(get_db)):
    """
    Retrieves the 8 most recently created items for the homepage.
    """
    query = select(Item).order_by(Item.created_at.desc()).limit(8)
    result = await db.execute(query)
    items = result.scalars().all()
    return items

@router.get("/homepage/featured", response_model=List[ItemInDBPublic])
async def get_featured_items(db: AsyncSession = Depends(get_db)):
    """
    Retrieves up to 4 featured items for the homepage.
    """
    query = select(Item).where(Item.is_featured == True).limit(4)
    result = await db.execute(query)
    items = result.scalars().all()
    return items

@router.get("/products", response_model=List[ItemInDBPublic])
async def get_all_products(db: AsyncSession = Depends(get_db)):
    """
    Retrieves all products from the database.
    """
    query = select(Item)
    result = await db.execute(query)
    items = result.scalars().all()
    return items

@router.get("/products/categories", response_model=List[str])
async def get_all_categories(db: AsyncSession = Depends(get_db)):
    """
    Retrieves a list of all unique item categories.
    """
    query = select(Item.category).distinct()
    result = await db.execute(query)
    categories = result.scalars().all()
    return categories

@router.get("/products/{category}", response_model=List[ItemInDBPublic])
async def get_products_by_category(category: str, db: AsyncSession = Depends(get_db)):
    """
    Retrieves items by category.
    """
    query = select(Item).where(Item.category == category)
    result = await db.execute(query)
    items = result.scalars().all()
    return items

@router.get("/{item_id}", response_model=ItemInDBPublic)
async def get_product_by_id(item_id: int, db: AsyncSession = Depends(get_db)):
    """
    Retrieves a single product by its ID.
    """
    query = select(Item).where(Item.id == item_id)
    result = await db.execute(query)
    item = result.scalars().first()
    return item



@router.put("/{item_id}", response_model=ItemInDBPublic)
async def update_item(
    item_id: int, 
    item: ItemUpdate, 
    db: AsyncSession = Depends(get_db), 
    current_user: User = Depends(get_admin_user)
):
    """
    Updates an existing item by ID. Only accessible by admins.
    """
    query = select(Item).where(Item.id == item_id)
    result = await db.execute(query)
    db_item = result.scalars().first()
    if not db_item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Item not found"
        )
    
    update_data = item.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(db_item, key, value)
    
    await db.commit()
    await db.refresh(db_item)
    return db_item

@router.delete("/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_item(
    item_id: int, 
    db: AsyncSession = Depends(get_db), 
    current_user: User = Depends(get_admin_user)
):
    """
    Deletes an item by ID. Only accessible by admins.
    """
    query = select(Item).where(Item.id == item_id)
    result = await db.execute(query)
    item = result.scalars().first()
    if not item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Item not found"
        )
    
    await db.delete(item)
    await db.commit()
    return {"message": "Item deleted successfully"}

