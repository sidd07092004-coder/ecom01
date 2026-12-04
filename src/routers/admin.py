# src/routers/admin.py

from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy import func, select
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
    AdminCategoryResponse,
    CategoryImageResponse,
    ProductImageResponse,
)
from ..schemas.order import OrderInDB
from ..schemas.user import UserInDB, UserUpdateAdmin
from ..services.image_crud import (
    delete_image_record,
    list_image_records,
    replace_image_record,
    upload_image_record,
)

router = APIRouter(prefix="/admin", tags=["Admin"])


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


@router.get("/users", response_model=List[UserInDB])
async def get_all_users(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """
    Retrieves a list of all users. Only accessible by admins.
    """
    users_query = select(User)
    result = await db.execute(users_query)
    return result.scalars().all()


@router.put("/users/{user_id}/admin", response_model=UserInDB)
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

    user.is_admin = update_data.is_admin
    await db.commit()
    await db.refresh(user)
    return user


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
    Performs a case-insensitive search for items based on name, description, or category.
    Includes stock information and is only accessible by admins.
    """
    query = select(Item).options(selectinload(Item.images))
    if q:
        search_term = f"%{q.lower()}%"
        query = query.where(
            func.lower(Item.name).like(search_term)
            | func.lower(Item.description).like(search_term)
            | func.lower(Item.category).like(search_term)
        )

    result = await db.execute(query)
    return result.scalars().all()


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


@router.get("/categories", response_model=List[AdminCategoryResponse])
async def list_admin_categories(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """
    Lists all categories with IDs and names so administrators can manage category images.
    """
    result = await db.execute(select(Category).order_by(Category.name.asc(), Category.id.asc()))
    return result.scalars().all()


@router.post(
    "/products/{product_id}/images",
    response_model=ProductImageResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_product_image(
    product_id: int,
    file: UploadFile = File(...),
    is_primary: Optional[bool] = Form(None),
    sort_order: Optional[int] = Form(None),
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
    file: Optional[UploadFile] = File(None),
    is_primary: Optional[bool] = Form(None),
    sort_order: Optional[int] = Form(None),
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
    file: UploadFile = File(...),
    is_primary: Optional[bool] = Form(None),
    sort_order: Optional[int] = Form(None),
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
    file: Optional[UploadFile] = File(None),
    is_primary: Optional[bool] = Form(None),
    sort_order: Optional[int] = Form(None),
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
