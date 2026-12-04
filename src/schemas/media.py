"""Pydantic schemas for category, product image, category image, and public endpoints."""

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field


class PublicImageResponse(BaseModel):
    """Publicly safe image metadata and URL (never exposes storage keys or paths)."""

    id: int
    image_url: str
    original_filename: str
    content_type: str
    size_bytes: int
    is_primary: bool
    sort_order: int
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ProductImageResponse(PublicImageResponse):
    """Admin metadata response for an uploaded product image."""

    product_id: int
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class CategoryImageResponse(PublicImageResponse):
    """Admin metadata response for an uploaded category image."""

    category_id: int
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class AdminCategoryResponse(BaseModel):
    """Admin category summary so administrators can discover category IDs."""

    id: int
    name: str
    slug: str
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class PublicCategorySummary(BaseModel):
    """Category details embedded within a public product response."""

    id: int
    name: str
    slug: str

    model_config = ConfigDict(from_attributes=True)


class PublicProductSummary(BaseModel):
    """Publicly safe product summary included under category listings (no stock exposed)."""

    id: int
    name: str
    description: Optional[str] = None
    price: float
    category_id: Optional[int] = None
    category: Optional[str] = None
    image: Optional[str] = None
    primary_image_url: Optional[str] = None
    is_featured: bool = False
    created_at: Optional[datetime] = None


class PublicProductResponse(BaseModel):
    """Publicly safe product detail response including images and category details (no stock)."""

    id: int
    name: str
    description: Optional[str] = None
    price: float
    category_id: Optional[int] = None
    category: Optional[str] = None
    category_name: Optional[str] = None
    category_details: Optional[PublicCategorySummary] = None
    image: Optional[str] = None
    primary_image_url: Optional[str] = None
    images: List[PublicImageResponse] = Field(default_factory=list)
    is_featured: bool = False
    created_at: Optional[datetime] = None


class PublicCategoryResponse(BaseModel):
    """Publicly safe category response with primary image, all images, and associated products."""

    id: int
    name: str
    slug: str
    primary_image_url: Optional[str] = None
    images: List[PublicImageResponse] = Field(default_factory=list)
    products: List[PublicProductSummary] = Field(default_factory=list)
    created_at: Optional[datetime] = None
