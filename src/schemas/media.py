"""Pydantic schemas for category, product image, category image, and public endpoints."""

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .attribute import PublicProductAttributeResponse
from ..services.category_service import normalize_slug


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


def _validate_and_normalize_optional_slug(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    trimmed = value.strip()
    if not trimmed:
        raise ValueError("Category slug must not be empty when provided.")
    normalized = normalize_slug(trimmed)
    if not normalized:
        raise ValueError("Category slug must contain alphanumeric characters.")
    return normalized


class CategoryCreate(BaseModel):
    """Admin payload for creating a product category."""

    name: str = Field(
        ...,
        description="Category display name (trimmed; unique case-insensitively)",
        examples=["Home Decor"],
    )
    slug: Optional[str] = Field(
        default=None,
        description="Optional URL-safe slug. Omit to automatically generate a unique slug from name.",
        examples=["my-custom-category"],
    )

    model_config = ConfigDict(
        json_schema_extra={
            "example": {"name": "Home Decor"}
        }
    )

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
        return _validate_and_normalize_optional_slug(value)


class CategoryUpdate(BaseModel):
    """
    Admin payload for partially updating an existing category.
    Updating name without slug automatically regenerates the slug from the new name.
    """

    name: Optional[str] = Field(
        default=None,
        description="Updated category name. Automatically regenerates slug unless slug is also provided.",
        examples=["Indian Wall Decor"],
    )
    slug: Optional[str] = Field(
        default=None,
        description="Optional explicit URL-safe slug (normalized). Overrides auto-generation or updates slug alone.",
        examples=["wall-art-special"],
    )

    model_config = ConfigDict(
        json_schema_extra={
            "example": {"name": "Indian Wall Decor"}
        }
    )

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
        return _validate_and_normalize_optional_slug(value)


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
    category_name: Optional[str] = None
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
