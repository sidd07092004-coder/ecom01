# src/routers/admin.py

import logging
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..database import get_db
from ..dependencies import get_admin_user
from ..models.category import Category
from ..models.category_image import CategoryImage
from ..models.item import Item
from ..models.order import Order, OrderItem
from ..models.product_image import ProductImage
from ..models.user import User
from ..schemas.item import ItemInDBAdmin
from ..schemas.media import (
    AdminCategoryDetailResponse,
    AdminCategoryResponse,
    CategoryCreate,
    CategoryImageResponse,
    CategoryUpdate,
    ProductImageResponse,
)
from ..schemas.order import OrderInDB
from ..schemas.user import UserInDB, UserUpdateAdmin
from ..services.attribute_service import (
    apply_product_search_filter,
    build_item_admin_response,
    product_relation_load_options,
)
from ..services.category_service import (
    category_name_exists,
    resolve_category_slug_for_create,
    resolve_category_slug_for_update,
)
from ..services.image_crud import (
    delete_image_record,
    list_image_records,
    replace_image_record,
    upload_image_record,
)
from ..services.media_storage import delete_storage_file

router = APIRouter(prefix="/admin", tags=["Admin"])
logger = logging.getLogger(__name__)


async def _ensure_product_exists(db: AsyncSession, product_id: int) -> None:
    exists = (
        await db.execute(select(Item.id).where(Item.id == product_id))
    ).scalar_one_or_none()
    if exists is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found",
        )


async def _ensure_category_exists(db: AsyncSession, category_id: int) -> None:
    exists = (
        await db.execute(select(Category.id).where(Category.id == category_id))
    ).scalar_one_or_none()
    if exists is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Category not found",
        )


@router.get(
    "/users",
    response_model=List[UserInDB],
    summary="List all users (admin only)",
    responses={
        401: {"description": "Authentication credentials were missing, invalid, or revoked"},
        403: {"description": "Admin privileges required"},
        500: {"description": "Internal database error while retrieving users"},
    },
)
async def get_all_users(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """
    Retrieves a list of all users safely without exposing sensitive credentials.
    Only accessible by admins.
    """
    try:
        users_query = select(User).order_by(User.id.asc())
        result = await db.execute(users_query)
        return result.scalars().all()
    except SQLAlchemyError as exc:
        logger.exception("Database error retrieving users list")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve users.",
        ) from exc


@router.put(
    "/users/{user_id}/admin",
    response_model=UserInDB,
    summary="Update a user's admin status (admin only)",
    responses={
        401: {"description": "Authentication credentials were missing, invalid, or revoked"},
        403: {"description": "Admin privileges required"},
        404: {"description": "User not found"},
        500: {"description": "Internal database error while updating user admin status"},
    },
)
async def update_user_admin_status(
    user_id: int,
    update_data: UserUpdateAdmin,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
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
            detail="User not found",
        )

    try:
        user.is_admin = update_data.is_admin
        await db.commit()
        await db.refresh(user)
        return user
    except SQLAlchemyError as exc:
        await db.rollback()
        logger.exception("Database error updating admin status for user_id=%s", user_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update user admin status.",
        ) from exc


@router.delete("/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(
    user_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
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
            detail="User not found",
        )

    await db.delete(user)
    await db.commit()
    return {"message": "User deleted successfully"}


@router.get("/products/search", response_model=List[ItemInDBAdmin])
async def search_admin_products(
    q: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """
    Performs a case-insensitive search for items based on name, description,
    or related Category name/slug.
    Includes stock information and active/inactive attribute mappings, and is only accessible by admins.
    """
    query = select(Item).options(*product_relation_load_options())
    query = apply_product_search_filter(query, q).order_by(Item.id.asc())

    result = await db.execute(query)
    return [build_item_admin_response(item) for item in result.scalars().all()]


@router.get("/orders/search", response_model=List[OrderInDB])
async def search_admin_orders(
    q: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """
    Performs a case-insensitive search on orders by product name or email.
    Only accessible by admins.
    """
    query = select(Order).options(
        selectinload(Order.user),
        selectinload(Order.items).selectinload(OrderItem.item),
    )

    if q:
        search_term = f"%{q.lower()}%"
        query = query.join(Order.user).where(
            func.lower(User.email).like(search_term)
        )

        item_query = (
            select(Order)
            .options(
                selectinload(Order.user),
                selectinload(Order.items).selectinload(OrderItem.item),
            )
            .join(Order.items)
            .join(Item)
            .where(func.lower(Item.name).like(search_term))
        )

        item_results = await db.execute(item_query)
        item_orders = item_results.scalars().unique().all()

        user_results = await db.execute(query)
        user_orders = user_results.scalars().unique().all()

        combined_orders = {order.id: order for order in user_orders}
        combined_orders.update({order.id: order for order in item_orders})

        return list(combined_orders.values())

    result = await db.execute(query)
    return result.scalars().unique().all()


def _resolve_category_primary_url(category: Category) -> Optional[str]:
    images = list(category.images or [])
    primary = next((img for img in images if img.is_primary), None)
    if primary is not None:
        return primary.image_url
    if images:
        return images[0].image_url
    return None


def _build_admin_category_response(
    category: Category,
    product_count: int,
) -> AdminCategoryResponse:
    return AdminCategoryResponse(
        id=category.id,
        name=category.name,
        slug=category.slug,
        product_count=product_count,
        primary_image_url=_resolve_category_primary_url(category),
        created_at=category.created_at,
        updated_at=category.updated_at,
    )


@router.post(
    "/categories",
    response_model=AdminCategoryResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a product category with optional custom or automatic slug",
    responses={
        401: {"description": "Authentication credentials were missing, invalid, or revoked"},
        403: {"description": "Admin privileges required"},
        409: {"description": "Category name or explicitly supplied slug already exists"},
        422: {"description": "Validation error (e.g. empty name or non-alphanumeric slug)"},
    },
)
async def create_admin_category(
    payload: CategoryCreate = Body(
        ...,
        openapi_examples={
            "auto_slug": {
                "summary": "Create category with automatic slug",
                "value": {"name": "Home Decor"},
            },
            "custom_slug": {
                "summary": "Create category with custom slug",
                "value": {"name": "Home Decor", "slug": "my-custom-category"},
            },
        },
    ),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """
    Create a new product category with case-insensitive name uniqueness.
    - When `slug` is omitted, automatically generates a unique URL-safe slug from `name` (appending `-2`, `-3`, ... on collisions).
    - When `slug` is explicitly provided, normalizes it and returns HTTP 409 if already in use.
    """
    for attempt in range(3):
        if await category_name_exists(db, payload.name):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Category '{payload.name}' already exists.",
            )

        final_slug, is_manual_slug = await resolve_category_slug_for_create(
            db,
            name=payload.name,
            custom_slug=payload.slug,
        )

        category = Category(name=payload.name, slug=final_slug)
        try:
            db.add(category)
            await db.commit()
            await db.refresh(
                category,
                attribute_names=["id", "images", "created_at", "updated_at"],
            )
            return _build_admin_category_response(category, product_count=0)
        except IntegrityError as exc:
            await db.rollback()
            if await category_name_exists(db, payload.name):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Category '{payload.name}' already exists.",
                ) from exc
            if is_manual_slug or attempt == 2:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Category name or slug already exists.",
                ) from exc


@router.get("/categories", response_model=List[AdminCategoryResponse])
async def list_admin_categories(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """
    Lists all categories with product counts and primary category image URLs.
    """
    count_subq = (
        select(Item.category_id, func.count(Item.id).label("product_count"))
        .where(Item.category_id.is_not(None))
        .group_by(Item.category_id)
        .subquery()
    )
    stmt = (
        select(
            Category,
            func.coalesce(count_subq.c.product_count, 0).label("product_count"),
        )
        .outerjoin(count_subq, Category.id == count_subq.c.category_id)
        .options(selectinload(Category.images))
        .order_by(Category.name.asc(), Category.id.asc())
    )
    rows = (await db.execute(stmt)).all()
    return [
        _build_admin_category_response(category, int(product_count or 0))
        for category, product_count in rows
    ]


@router.get("/categories/{category_id}", response_model=AdminCategoryDetailResponse)
async def get_admin_category(
    category_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """
    Retrieve full category details, image metadata, and associated product count.
    """
    category = (
        await db.execute(
            select(Category)
            .options(selectinload(Category.images))
            .where(Category.id == category_id)
        )
    ).scalars().first()
    if category is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Category not found",
        )

    product_count = int(
        (
            await db.execute(
                select(func.count(Item.id)).where(Item.category_id == category_id)
            )
        ).scalar_one()
        or 0
    )
    images = list(category.images or [])
    return AdminCategoryDetailResponse(
        id=category.id,
        name=category.name,
        slug=category.slug,
        product_count=product_count,
        primary_image_url=_resolve_category_primary_url(category),
        images=[CategoryImageResponse.model_validate(img) for img in images],
        created_at=category.created_at,
        updated_at=category.updated_at,
    )


@router.patch(
    "/categories/{category_id}",
    response_model=AdminCategoryResponse,
    summary="Update category name and/or slug with automatic slug regeneration",
    responses={
        400: {"description": "Empty update payload or explicit null name/slug"},
        401: {"description": "Authentication credentials were missing, invalid, or revoked"},
        403: {"description": "Admin privileges required"},
        404: {"description": "Category not found"},
        409: {"description": "Duplicate category name or explicitly supplied slug"},
        422: {"description": "Validation error (e.g. empty name or non-alphanumeric slug)"},
    },
)
async def update_admin_category(
    category_id: int,
    payload: CategoryUpdate = Body(
        ...,
        openapi_examples={
            "update_name_auto_slug": {
                "summary": "Update category name with automatic slug regeneration",
                "value": {"name": "Indian Wall Decor"},
            },
            "update_name_custom_slug": {
                "summary": "Update category with custom slug",
                "value": {"name": "Indian Wall Decor", "slug": "wall-art-special"},
            },
            "update_slug_only": {
                "summary": "Update only slug without changing name",
                "value": {"slug": "premium-wall-art"},
            },
        },
    ),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """
    Partially update a category name and/or slug:
    - Updating `name` without `slug` automatically regenerates a unique slug from the new name.
    - Providing both `name` and `slug` uses the normalized explicit `slug`.
    - Providing only `slug` updates the slug while preserving the existing category name.
    - Explicit `null` for `name` or `slug` is rejected with HTTP 400.
    Renaming transactionally synchronizes all linked products' legacy `category` strings
    while preserving their `category_id` link.
    """
    category = (
        await db.execute(
            select(Category)
            .options(selectinload(Category.images))
            .where(Category.id == category_id)
        )
    ).scalars().first()
    if category is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Category not found",
        )

    update_data = payload.model_dump(exclude_unset=True)
    if not update_data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No fields provided to update.",
        )

    if "name" in update_data and update_data["name"] is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Category name must not be null.",
        )
    if "slug" in update_data and update_data["slug"] is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Category slug must not be null.",
        )

    name_updated = "name" in update_data
    slug_supplied = "slug" in update_data
    new_name = update_data.get("name")
    supplied_slug = update_data.get("slug")

    for attempt in range(3):
        if attempt > 0:
            category = (
                await db.execute(
                    select(Category)
                    .options(selectinload(Category.images))
                    .where(Category.id == category_id)
                )
            ).scalars().first()
            if category is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Category not found",
                )

        if name_updated and new_name is not None:
            if await category_name_exists(db, new_name, exclude_category_id=category_id):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Category '{new_name}' already exists.",
                )

        resolved_slug, is_manual_slug = await resolve_category_slug_for_update(
            db,
            category_id=category_id,
            name_updated=name_updated,
            new_name=new_name,
            slug_supplied=slug_supplied,
            supplied_slug=supplied_slug,
        )

        try:
            if name_updated and new_name is not None:
                category.name = new_name
                await db.execute(
                    update(Item)
                    .where(Item.category_id == category_id)
                    .values(category=new_name)
                )
            if resolved_slug is not None:
                category.slug = resolved_slug

            category.updated_at = datetime.now(timezone.utc)
            await db.commit()
            await db.refresh(category, attribute_names=["images", "updated_at"])
            break
        except IntegrityError as exc:
            await db.rollback()
            if (
                name_updated
                and new_name is not None
                and await category_name_exists(db, new_name, exclude_category_id=category_id)
            ):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Category '{new_name}' already exists.",
                ) from exc
            if is_manual_slug or attempt == 2:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Category name or slug already exists.",
                ) from exc

    product_count = int(
        (
            await db.execute(
                select(func.count(Item.id)).where(Item.category_id == category_id)
            )
        ).scalar_one()
        or 0
    )
    return _build_admin_category_response(category, product_count=product_count)


@router.delete("/categories/{category_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_admin_category(
    category_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """
    Safely delete an unused category and its uploaded category images.
    Returns HTTP 409 if any products are still assigned to this category.
    """
    category = (
        await db.execute(
            select(Category)
            .options(selectinload(Category.images))
            .where(Category.id == category_id)
        )
    ).scalars().first()
    if category is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Category not found",
        )

    linked_products = int(
        (
            await db.execute(
                select(func.count(Item.id)).where(Item.category_id == category_id)
            )
        ).scalar_one()
        or 0
    )
    if linked_products > 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Cannot delete category while {linked_products} product(s) are assigned to it. "
                "Please reassign those products to another category first."
            ),
        )

    storage_keys = [img.storage_key for img in category.images]
    await db.delete(category)
    await db.commit()

    for key in storage_keys:
        delete_storage_file(key)


@router.post(
    "/products/{product_id}/images",
    response_model=ProductImageResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_product_image(
    product_id: int,
    file: UploadFile = File(
        ...,
        description="Product image file (JPEG, PNG, WEBP)",
    ),
    is_primary: Optional[bool] = Form(
        default=None,
        description="Optional flag to mark this uploaded image as primary",
    ),
    sort_order: Optional[int] = Form(
        default=None,
        description="Optional non-negative display sort order",
    ),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """
    Upload a raster image (JPEG, PNG, WEBP) for an existing product.
    """
    await _ensure_product_exists(db, product_id)
    return await upload_image_record(
        db,
        model_cls=ProductImage,
        fk_col=ProductImage.product_id,
        parent_fk_name="product_id",
        parent_id=product_id,
        subdir="products",
        file=file,
        is_primary=is_primary,
        sort_order=sort_order,
    )


@router.get(
    "/products/{product_id}/images",
    response_model=List[ProductImageResponse],
)
async def get_product_images(
    product_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """
    List all uploaded images for a product, ordered primary-first then sort_order.
    """
    await _ensure_product_exists(db, product_id)
    return await list_image_records(
        db,
        model_cls=ProductImage,
        fk_col=ProductImage.product_id,
        parent_id=product_id,
    )


@router.put(
    "/products/{product_id}/images/{image_id}",
    response_model=ProductImageResponse,
)
async def replace_product_image(
    product_id: int,
    image_id: int,
    file: Optional[UploadFile] = File(
        default=None,
        description="Optional replacement image file (JPEG, PNG, WEBP)",
    ),
    is_primary: Optional[bool] = Form(
        default=None,
        description="Optional flag to mark or unmark this image as primary",
    ),
    sort_order: Optional[int] = Form(
        default=None,
        description="Optional non-negative display sort order",
    ),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """
    Replace a product image file and/or update its primary status or sort order.
    """
    await _ensure_product_exists(db, product_id)
    return await replace_image_record(
        db,
        model_cls=ProductImage,
        fk_col=ProductImage.product_id,
        parent_id=product_id,
        image_id=image_id,
        subdir="products",
        file=file,
        is_primary=is_primary,
        sort_order=sort_order,
    )


@router.delete(
    "/products/{product_id}/images/{image_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_product_image(
    product_id: int,
    image_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """
    Delete a product image record and its persistent file; promotes a fallback primary if needed.
    """
    await _ensure_product_exists(db, product_id)
    await delete_image_record(
        db,
        model_cls=ProductImage,
        fk_col=ProductImage.product_id,
        parent_id=product_id,
        image_id=image_id,
    )


@router.post(
    "/categories/{category_id}/images",
    response_model=CategoryImageResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_category_image(
    category_id: int,
    file: UploadFile = File(
        ...,
        description="Category image file (JPEG, PNG, WEBP)",
    ),
    is_primary: Optional[bool] = Form(
        default=None,
        description="Optional flag to mark this uploaded image as primary",
    ),
    sort_order: Optional[int] = Form(
        default=None,
        description="Optional non-negative display sort order",
    ),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """
    Upload a raster image (JPEG, PNG, WEBP) for an existing category.
    """
    await _ensure_category_exists(db, category_id)
    return await upload_image_record(
        db,
        model_cls=CategoryImage,
        fk_col=CategoryImage.category_id,
        parent_fk_name="category_id",
        parent_id=category_id,
        subdir="categories",
        file=file,
        is_primary=is_primary,
        sort_order=sort_order,
    )


@router.get(
    "/categories/{category_id}/images",
    response_model=List[CategoryImageResponse],
)
async def get_category_images(
    category_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """
    List all uploaded images for a category, ordered primary-first then sort_order.
    """
    await _ensure_category_exists(db, category_id)
    return await list_image_records(
        db,
        model_cls=CategoryImage,
        fk_col=CategoryImage.category_id,
        parent_id=category_id,
    )


@router.put(
    "/categories/{category_id}/images/{image_id}",
    response_model=CategoryImageResponse,
)
async def replace_category_image(
    category_id: int,
    image_id: int,
    file: Optional[UploadFile] = File(
        default=None,
        description="Optional replacement image file (JPEG, PNG, WEBP)",
    ),
    is_primary: Optional[bool] = Form(
        default=None,
        description="Optional flag to mark or unmark this image as primary",
    ),
    sort_order: Optional[int] = Form(
        default=None,
        description="Optional non-negative display sort order",
    ),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """
    Replace a category image file and/or update its primary status or sort order.
    """
    await _ensure_category_exists(db, category_id)
    return await replace_image_record(
        db,
        model_cls=CategoryImage,
        fk_col=CategoryImage.category_id,
        parent_id=category_id,
        image_id=image_id,
        subdir="categories",
        file=file,
        is_primary=is_primary,
        sort_order=sort_order,
    )


@router.delete(
    "/categories/{category_id}/images/{image_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_category_image(
    category_id: int,
    image_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """
    Delete a category image record and its persistent file; promotes a fallback primary if needed.
    """
    await _ensure_category_exists(db, category_id)
    await delete_image_record(
        db,
        model_cls=CategoryImage,
        fk_col=CategoryImage.category_id,
        parent_id=category_id,
        image_id=image_id,
    )
