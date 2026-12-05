# src/routers/items.py

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..database import get_db
from ..dependencies import get_admin_user
from ..models.attribute import ProductAttributeValue
from ..models.category import Category
from ..models.item import Item
from ..models.user import User
from ..schemas.item import ItemCreate, ItemInDBAdmin, ItemInDBPublic, ItemUpdate
from ..services.attribute_service import (
    build_item_admin_response,
    build_item_public_response,
    product_attribute_load_options,
)
from ..services.category_service import resolve_or_create_category
from ..services.media_storage import delete_storage_file

router = APIRouter(prefix="/items", tags=["Items"])


async def _sync_item_category_fields(
    db: AsyncSession,
    *,
    has_category_name: bool,
    raw_category: Optional[str],
    has_category_id: bool,
    category_id: Optional[int],
) -> tuple[Optional[str], Optional[int]]:
    """Resolve and validate synchronized `(category_name, category_id)` values."""
    cleaned_name = raw_category.strip() if isinstance(raw_category, str) else None
    name_is_nonempty = bool(cleaned_name)

    # Both name and ID provided -> validate consistency
    if has_category_name and has_category_id:
        if category_id is None and not name_is_nonempty:
            return None, None
        if category_id is None or not name_is_nonempty:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Provided category name and category_id are inconsistent.",
            )
        category_obj = (
            await db.execute(select(Category).where(Category.id == category_id))
        ).scalars().first()
        if category_obj is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Category not found",
            )
        if category_obj.name.strip().lower() != cleaned_name.lower():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Provided category name and category_id refer to different categories.",
            )
        return category_obj.name, category_obj.id

    # Only category_id provided
    if has_category_id:
        if category_id is None:
            return None, None
        category_obj = (
            await db.execute(select(Category).where(Category.id == category_id))
        ).scalars().first()
        if category_obj is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Category not found",
            )
        return category_obj.name, category_obj.id

    # Only category name provided
    if has_category_name:
        if not name_is_nonempty:
            return None, None
        category_obj = await resolve_or_create_category(db, cleaned_name)
        if category_obj is None:
            return None, None
        return category_obj.name, category_obj.id

    return None, None


@router.post("/", response_model=ItemInDBPublic, status_code=status.HTTP_201_CREATED)
async def create_item(
    item: ItemCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """
    Creates a new item and synchronizes its Category relationship. Only accessible by admins.
    """
    payload = item.model_dump()
    raw_category = payload.pop("category", None)
    category_id = payload.pop("category_id", None)

    synced_name, synced_id = await _sync_item_category_fields(
        db,
        has_category_name="category" in item.model_fields_set and raw_category is not None,
        raw_category=raw_category,
        has_category_id="category_id" in item.model_fields_set and category_id is not None,
        category_id=category_id,
    )

    new_item = Item(**payload, category=synced_name, category_id=synced_id)
    db.add(new_item)
    await db.commit()
    created_item = (
        await db.execute(
            select(Item)
            .options(selectinload(Item.images), *product_attribute_load_options())
            .where(Item.id == new_item.id)
        )
    ).scalars().first()
    return build_item_public_response(created_item)


@router.get("/products/search", response_model=List[ItemInDBPublic])
async def search_products(q: Optional[str] = None, db: AsyncSession = Depends(get_db)):
    """
    Performs a case-insensitive search for items based on name, description, or category.
    """
    query = select(Item).options(selectinload(Item.images), *product_attribute_load_options())
    if q:
        search_term = f"%{q.lower()}%"
        query = query.where(
            func.lower(Item.name).like(search_term)
            | func.lower(Item.description).like(search_term)
            | func.lower(Item.category).like(search_term)
        )

    result = await db.execute(query)
    return [build_item_public_response(item) for item in result.scalars().all()]


@router.get("/admin_stock", response_model=List[ItemInDBAdmin])
async def get_all_items_with_stock(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """
    Retrieves all items with their stock levels and active/inactive attribute mappings. Only accessible by admins.
    """
    query = select(Item).options(selectinload(Item.images), *product_attribute_load_options())
    result = await db.execute(query)
    return [build_item_admin_response(item) for item in result.scalars().all()]


@router.get("/homepage/latest", response_model=List[ItemInDBPublic])
async def get_latest_items(db: AsyncSession = Depends(get_db)):
    """
    Retrieves the 8 most recently created items for the homepage.
    """
    query = (
        select(Item)
        .options(selectinload(Item.images), *product_attribute_load_options())
        .order_by(Item.created_at.desc())
        .limit(8)
    )
    result = await db.execute(query)
    return [build_item_public_response(item) for item in result.scalars().all()]


@router.get("/homepage/featured", response_model=List[ItemInDBPublic])
async def get_featured_items(db: AsyncSession = Depends(get_db)):
    """
    Retrieves up to 4 featured items for the homepage.
    """
    query = (
        select(Item)
        .options(selectinload(Item.images), *product_attribute_load_options())
        .where(Item.is_featured == True)
        .limit(4)
    )
    result = await db.execute(query)
    return [build_item_public_response(item) for item in result.scalars().all()]


@router.get("/products", response_model=List[ItemInDBPublic])
async def get_all_products(db: AsyncSession = Depends(get_db)):
    """
    Retrieves all products from the database.
    """
    query = select(Item).options(selectinload(Item.images), *product_attribute_load_options())
    result = await db.execute(query)
    return [build_item_public_response(item) for item in result.scalars().all()]


@router.get("/products/categories", response_model=List[str])
async def get_all_categories(db: AsyncSession = Depends(get_db)):
    """
    Retrieves a list of all unique item categories.
    """
    query = select(Item.category).where(Item.category.is_not(None)).distinct()
    result = await db.execute(query)
    return result.scalars().all()


@router.get("/products/{category}", response_model=List[ItemInDBPublic])
async def get_products_by_category(category: str, db: AsyncSession = Depends(get_db)):
    """
    Retrieves items by category.
    """
    query = (
        select(Item)
        .options(selectinload(Item.images), *product_attribute_load_options())
        .where(Item.category == category)
    )
    result = await db.execute(query)
    return [build_item_public_response(item) for item in result.scalars().all()]


@router.get("/{item_id}", response_model=ItemInDBPublic)
async def get_product_by_id(item_id: int, db: AsyncSession = Depends(get_db)):
    """
    Retrieves a single product by its ID.
    """
    query = (
        select(Item)
        .options(selectinload(Item.images), *product_attribute_load_options())
        .where(Item.id == item_id)
    )
    result = await db.execute(query)
    item = result.scalars().first()
    if not item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Item not found",
        )
    return build_item_public_response(item)


@router.put("/{item_id}", response_model=ItemInDBPublic)
async def update_item(
    item_id: int,
    item: ItemUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """
    Updates an existing item by ID and synchronizes its Category relationship. Only accessible by admins.
    """
    query = (
        select(Item)
        .options(selectinload(Item.images), *product_attribute_load_options())
        .where(Item.id == item_id)
    )
    result = await db.execute(query)
    db_item = result.scalars().first()
    if not db_item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Item not found",
        )

    update_data = item.model_dump(exclude_unset=True)
    has_category_name = "category" in update_data
    raw_category = update_data.pop("category", None)
    has_category_id = "category_id" in update_data
    explicit_category_id = update_data.pop("category_id", None)

    for key, value in update_data.items():
        setattr(db_item, key, value)

    if has_category_name or has_category_id:
        synced_name, synced_id = await _sync_item_category_fields(
            db,
            has_category_name=has_category_name,
            raw_category=raw_category,
            has_category_id=has_category_id,
            category_id=explicit_category_id,
        )
        db_item.category = synced_name
        db_item.category_id = synced_id

    await db.commit()
    updated_item = (
        await db.execute(
            select(Item)
            .options(selectinload(Item.images), *product_attribute_load_options())
            .where(Item.id == item_id)
        )
    ).scalars().first()
    return build_item_public_response(updated_item)


@router.delete("/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_item(
    item_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """
    Deletes an item by ID and cleans up its stored product image files. Only accessible by admins.
    """
    query = select(Item).options(selectinload(Item.images)).where(Item.id == item_id)
    result = await db.execute(query)
    item = result.scalars().first()
    if not item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Item not found",
        )

    storage_keys = [img.storage_key for img in item.images]
    if db.get_bind().dialect.name == "sqlite":
        await db.execute(
            delete(ProductAttributeValue).where(ProductAttributeValue.product_id == item_id)
        )
    await db.delete(item)
    await db.commit()

    for key in storage_keys:
        delete_storage_file(key)
