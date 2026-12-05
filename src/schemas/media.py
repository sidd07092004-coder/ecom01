"""Pydantic schemas for category, product image, category image, and public endpoints."""

import re
from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .attribute import PublicProductAttributeResponse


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


class CategoryCreate(BaseModel):
    """Admin payload for creating a product category."""

    name: str
    slug: Optional[str] = None

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("Category name must not be empty.")
        return trimmed

    @field_validator("slug")
    @classmethod
    def _validate_slug(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("Category slug must not be empty when provided.")
        normalized = re.sub(r"[^a-z0-9]+", "-", trimmed.lower()).strip("-")
        if not normalized:
            raise ValueError("Category slug must contain alphanumeric characters.")
        return normalized


class CategoryUpdate(BaseModel):
    """Admin payload for partially updating an existing category."""

    name: Optional[str] = None
    slug: Optional[str] = None

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("Category name must not be empty.")
        return trimmed

    @field_validator("slug")
    @classmethod
    def _validate_slug(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("Category slug must not be empty when provided.")
        normalized = re.sub(r"[^a-z0-9]+", "-", trimmed.lower()).strip("-")
        if not normalized:
            raise ValueError("Category slug must contain alphanumeric characters.")
        return normalized


class AdminCategoryResponse(BaseModel):
    """Admin category summary with product count and primary image URL."""

    id: int
    name: str
    slug: str
    product_count: int = 0
    primary_image_url: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class AdminCategoryDetailResponse(AdminCategoryResponse):
    """Admin category detail response including all category image records."""

    images: List[CategoryImageResponse] = Field(default_factory=list)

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
    attributes: List[PublicProductAttributeResponse] = Field(default_factory=list)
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
    attributes: List[PublicProductAttributeResponse] = Field(default_factory=list)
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
