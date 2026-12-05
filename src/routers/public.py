"""Public read-only product and category image APIs (no authentication required)."""

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..database import get_db
from ..models.attribute import ProductAttributeValue
from ..models.category import Category
from ..models.category_image import CategoryImage
from ..models.item import Item
from ..models.product_image import ProductImage
from ..schemas.media import (
    PublicCategoryResponse,
    PublicCategorySummary,
    PublicImageResponse,
    PublicProductResponse,
    PublicProductSummary,
)
from ..services.attribute_service import (
    build_public_product_attributes,
    product_attribute_load_options,
)

router = APIRouter(prefix="/public", tags=["Public"])


def _resolve_primary_url(images: list, fallback_url: Optional[str] = None) -> Optional[str]:
    primary = next((img for img in images if img.is_primary), None)
    if primary is not None:
        return primary.image_url
    if images:
        return images[0].image_url
    return fallback_url


def _build_public_product_response(item: Item) -> PublicProductResponse:
    images = list(item.images or [])
    category_obj = item.category_rel
    category_name = category_obj.name if category_obj is not None else item.category
    category_details = (
        PublicCategorySummary.model_validate(category_obj)
        if category_obj is not None
        else None
    )
    return PublicProductResponse(
        id=item.id,
        name=item.name,
        description=item.description,
        price=item.price,
        category_id=item.category_id,
        category=item.category if item.category is not None else category_name,
        category_name=category_name,
        category_details=category_details,
        image=item.image,
        primary_image_url=_resolve_primary_url(images, fallback_url=item.image),
        images=[PublicImageResponse.model_validate(img) for img in images],
        attributes=build_public_product_attributes(item),
        is_featured=bool(item.is_featured),
        created_at=item.created_at,
    )


def _build_public_category_response(category: Category) -> PublicCategoryResponse:
    images = list(category.images or [])
    products = sorted(list(category.products or []), key=lambda item: item.id)
    product_summaries = [
        PublicProductSummary(
            id=item.id,
            name=item.name,
            description=item.description,
            price=item.price,
            category_id=item.category_id,
            category=item.category if item.category is not None else category.name,
            image=item.image,
            primary_image_url=_resolve_primary_url(list(item.images or []), fallback_url=item.image),
            is_featured=bool(item.is_featured),
            attributes=build_public_product_attributes(item),
            created_at=item.created_at,
        )
        for item in products
    ]
    return PublicCategoryResponse(
        id=category.id,
        name=category.name,
        slug=category.slug,
        primary_image_url=_resolve_primary_url(images),
        images=[PublicImageResponse.model_validate(img) for img in images],
        products=product_summaries,
        created_at=category.created_at,
    )


@router.get("/products", response_model=List[PublicProductResponse])
async def list_public_products(db: AsyncSession = Depends(get_db)):
    """
    List all products with their category details, active dynamic attributes, and uploaded images (no stock exposed).
    """
    result = await db.execute(
        select(Item)
        .options(
            selectinload(Item.images),
            selectinload(Item.category_rel),
            *product_attribute_load_options(),
        )
        .order_by(Item.id.asc())
    )
    items = result.scalars().all()
    return [_build_public_product_response(item) for item in items]


@router.get("/products/{product_id}", response_model=PublicProductResponse)
async def get_public_product(product_id: int, db: AsyncSession = Depends(get_db)):
    """
    Retrieve one public product with its category details, active dynamic attributes, and uploaded images (no stock exposed).
    """
    result = await db.execute(
        select(Item)
        .options(
            selectinload(Item.images),
            selectinload(Item.category_rel),
            *product_attribute_load_options(),
        )
        .where(Item.id == product_id)
    )
    item = result.scalars().first()
    if item is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found",
        )
    return _build_public_product_response(item)


@router.get("/products/{product_id}/images", response_model=List[PublicImageResponse])
async def get_public_product_images(product_id: int, db: AsyncSession = Depends(get_db)):
    """
    Retrieve public image URLs and metadata for a product, ordered primary-first.
    """
    exists = (
        await db.execute(select(Item.id).where(Item.id == product_id))
    ).scalar_one_or_none()
    if exists is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found",
        )

    result = await db.execute(
        select(ProductImage)
        .where(ProductImage.product_id == product_id)
        .order_by(
            ProductImage.is_primary.desc(),
            ProductImage.sort_order.asc(),
            ProductImage.id.asc(),
        )
    )
    return result.scalars().all()


@router.get("/categories", response_model=List[PublicCategoryResponse])
async def list_public_categories(db: AsyncSession = Depends(get_db)):
    """
    List all categories with their primary image, all images, and associated products.
    """
    result = await db.execute(
        select(Category)
        .options(
            selectinload(Category.images),
            selectinload(Category.products).selectinload(Item.images),
            selectinload(Category.products)
            .selectinload(Item.attribute_mappings)
            .selectinload(ProductAttributeValue.attribute),
            selectinload(Category.products)
            .selectinload(Item.attribute_mappings)
            .selectinload(ProductAttributeValue.attribute_value),
        )
        .order_by(Category.name.asc(), Category.id.asc())
    )
    categories = result.scalars().all()
    return [_build_public_category_response(cat) for cat in categories]


@router.get("/categories/{category_id}", response_model=PublicCategoryResponse)
async def get_public_category(category_id: int, db: AsyncSession = Depends(get_db)):
    """
    Retrieve a single category with its images and associated products.
    """
    result = await db.execute(
        select(Category)
        .options(
            selectinload(Category.images),
            selectinload(Category.products).selectinload(Item.images),
            selectinload(Category.products)
            .selectinload(Item.attribute_mappings)
            .selectinload(ProductAttributeValue.attribute),
            selectinload(Category.products)
            .selectinload(Item.attribute_mappings)
            .selectinload(ProductAttributeValue.attribute_value),
        )
        .where(Category.id == category_id)
    )
    category = result.scalars().first()
    if category is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Category not found",
        )
    return _build_public_category_response(category)


@router.get("/categories/{category_id}/images", response_model=List[PublicImageResponse])
async def get_public_category_images(category_id: int, db: AsyncSession = Depends(get_db)):
    """
    Retrieve public image URLs and metadata for a category, ordered primary-first.
    """
    exists = (
        await db.execute(select(Category.id).where(Category.id == category_id))
    ).scalar_one_or_none()
    if exists is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Category not found",
        )

    result = await db.execute(
        select(CategoryImage)
        .where(CategoryImage.category_id == category_id)
        .order_by(
            CategoryImage.is_primary.desc(),
            CategoryImage.sort_order.asc(),
            CategoryImage.id.asc(),
        )
    )
    return result.scalars().all()
