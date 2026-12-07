# src/routers/items.py

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy import func

from ..database import get_db
from ..dependencies import get_admin_user
from ..models.attribute import ProductAttributeValue
from ..models.category import Category
from ..models.item import Item
from ..models.user import User
from ..schemas.item import ItemCreate, ItemInDBAdmin, ItemInDBPublic, ItemUpdate
from ..services.attribute_service import (
    apply_product_search_filter,
    build_item_admin_response,
    build_item_public_response,
    product_relation_load_options,
)
from ..services.media_storage import delete_storage_file

router = APIRouter(prefix="/items", tags=["Items"])


async def _get_existing_category_or_404(db: AsyncSession, category_id: int) -> Category:
    """Fetch an existing Category by ID or raise HTTP 404."""
    category_obj = (
        await db.execute(select(Category).where(Category.id == category_id))
    ).scalars().first()
    if category_obj is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Category not found",
        )
    return category_obj


@router.post(
    "/",
    response_model=ItemInDBPublic,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new product linked to an existing Category ID",
    responses={
        401: {"description": "Authentication credentials were missing, invalid, or revoked"},
        403: {"description": "Admin privileges required"},
        404: {"description": "Referenced category_id does not exist"},
        422: {"description": "Validation error (missing category_id or forbidden fields such as category/image)"},
    },
)
async def create_item(
    item: ItemCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """
    Create a new product using an existing `category_id`.
    Images must be uploaded afterward via `POST /admin/products/{product_id}/images`.
    """
    category_obj = await _get_existing_category_or_404(db, item.category_id)
    new_item = Item(**item.model_dump(), category=category_obj.name)
    db.add(new_item)
    await db.commit()
    created_item = (
        await db.execute(
            select(Item)
            .options(*product_relation_load_options())
            .execution_options(populate_existing=True)
            .where(Item.id == new_item.id)
        )
    ).scalars().first()
    return build_item_public_response(created_item)


@router.get("/products/search", response_model=List[ItemInDBPublic])
async def search_products(q: Optional[str] = None, db: AsyncSession = Depends(get_db)):
    """
    Performs a case-insensitive search across product name, description,
    and related Category name or slug.
    """
    query = select(Item).options(*product_relation_load_options())
    query = apply_product_search_filter(query, q).order_by(Item.id.asc())

    result = await db.execute(query)
    return [build_item_public_response(item) for item in result.scalars().all()]


@router.get("/admin_stock", response_model=List[ItemInDBAdmin])
async def get_all_items_with_stock(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """
    Retrieves all items with their stock levels, category details, images, and attribute mappings.
    Only accessible by admins.
    """
    query = (
        select(Item)
        .options(*product_relation_load_options())
        .order_by(Item.id.asc())
    )
    result = await db.execute(query)
    return [build_item_admin_response(item) for item in result.scalars().all()]


@router.get("/homepage/latest", response_model=List[ItemInDBPublic])
async def get_latest_items(db: AsyncSession = Depends(get_db)):
    """
    Retrieves the 8 most recently created items for the homepage.
    """
    query = (
        select(Item)
        .options(*product_relation_load_options())
        .order_by(Item.created_at.desc(), Item.id.desc())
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
        .options(*product_relation_load_options())
        .where(Item.is_featured == True)
        .order_by(Item.id.asc())
        .limit(4)
    )
    result = await db.execute(query)
    return [build_item_public_response(item) for item in result.scalars().all()]


@router.get("/products", response_model=List[ItemInDBPublic])
async def get_all_products(db: AsyncSession = Depends(get_db)):
    """
    Retrieves all products from the database with authoritative Category and image metadata.
    """
    query = (
        select(Item)
        .options(*product_relation_load_options())
        .order_by(Item.id.asc())
    )
    result = await db.execute(query)
    return [build_item_public_response(item) for item in result.scalars().all()]


@router.get("/products/categories", response_model=List[str])
async def get_all_categories(db: AsyncSession = Depends(get_db)):
    """
    Retrieves all category names from the `categories` table.
    """
    query = select(Category.name).order_by(Category.name.asc(), Category.id.asc())
    result = await db.execute(query)
    return list(result.scalars().all())


@router.get("/products/{category}", response_model=List[ItemInDBPublic])
async def get_products_by_category(category: str, db: AsyncSession = Depends(get_db)):
    """
    Retrieves products matching a Category name or slug (case-insensitive) via `Category`.
    """
    lowered = category.strip().lower()
    if not lowered:
        return []
    query = (
        select(Item)
        .join(Item.category_rel)
        .options(*product_relation_load_options())
        .where(
            (func.lower(Category.name) == lowered)
            | (func.lower(Category.slug) == lowered)
        )
        .order_by(Item.id.asc())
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
        .options(*product_relation_load_options())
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


@router.put(
    "/{item_id}",
    response_model=ItemInDBPublic,
    summary="Partially update product fields and/or category_id",
    responses={
        401: {"description": "Authentication credentials were missing, invalid, or revoked"},
        403: {"description": "Admin privileges required"},
        404: {"description": "Product or referenced category_id not found"},
        422: {"description": "Validation error (forbidden fields such as category/image or null scalars)"},
    },
)
async def update_item(
    item_id: int,
    item: ItemUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """
    Partially updates an existing product by ID. Only accessible by admins.
    When `category_id` is supplied, validates the referenced Category exists (or clears when explicit null).
    """
    query = (
        select(Item)
        .options(*product_relation_load_options())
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
    has_category_id = "category_id" in update_data
    target_category_id = update_data.pop("category_id", None)

    for key, value in update_data.items():
        setattr(db_item, key, value)

    if has_category_id:
        if target_category_id is None:
            db_item.category_id = None
            db_item.category = None
        else:
            category_obj = await _get_existing_category_or_404(db, target_category_id)
            db_item.category_id = category_obj.id
            db_item.category = category_obj.name

    await db.commit()
    updated_item = (
        await db.execute(
            select(Item)
            .options(*product_relation_load_options())
            .execution_options(populate_existing=True)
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
