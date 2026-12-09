# src/schemas/item.py

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .attribute import ProductAttributeMappingResponse, PublicProductAttributeResponse
from .media import PublicCategorySummary, PublicImageResponse


class ItemCreate(BaseModel):
    """
    Pydantic schema for creating a new product.
    Requires an existing `category_id`; images are uploaded separately via
    `POST /admin/products/{product_id}/images`.
    """

    name: str = Field(..., description="Product name", examples=["Decorative Wall Hanging"])
    description: Optional[str] = Field(
        default=None,
        description="Optional product description",
        examples=["Handcrafted decorative wall hanging"],
    )
    price: float = Field(..., description="Product unit price", examples=[1500])
    is_featured: bool = Field(
        default=False,
        description="Whether the product is featured on the homepage",
        examples=[False],
    )
    stock: int = Field(..., description="Available inventory quantity", examples=[20])
    category_id: int = Field(
        ...,
        description="Existing Category ID from category management",
        examples=[1],
    )

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {
                "name": "Decorative Wall Hanging",
                "description": "Handcrafted decorative wall hanging",
                "price": 1500,
                "is_featured": False,
                "stock": 20,
                "category_id": 1,
            }
        },
    )


class ItemUpdate(BaseModel):
    """
    Pydantic schema for partially updating an existing product.
    Rejects legacy `category` and `image` fields; use `category_id` and dedicated image APIs.
    """

    name: Optional[str] = Field(default=None, description="Updated product name")
    description: Optional[str] = Field(default=None, description="Updated product description")
    price: Optional[float] = Field(default=None, description="Updated unit price")
    is_featured: Optional[bool] = Field(default=None, description="Updated featured status")
    stock: Optional[int] = Field(default=None, description="Updated stock quantity")
    category_id: Optional[int] = Field(
        default=None,
        description="Updated existing Category ID (send null to unassign category)",
    )

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {
                "category_id": 2,
                "price": 1800,
            }
        },
    )

    @field_validator("name", "price", "stock", "is_featured")
    @classmethod
    def _reject_explicit_null_required_scalars(cls, value, info):
        if value is None:
            raise ValueError(f"{info.field_name} must not be null.")
        return value


class ItemInDBPublic(BaseModel):
    """
    Pydantic schema for an item/product as returned by public and legacy item APIs.
    Exposes category data sourced from `Category` and read-only image gallery metadata.
    """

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
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="after")
    def _populate_primary_image_and_aliases(self) -> "ItemInDBPublic":
        if self.images:
            primary = next((img for img in self.images if img.is_primary), None)
            effective_url = (
                primary.image_url if primary is not None else self.images[0].image_url
            )
            self.primary_image_url = effective_url
            self.image = effective_url
        elif self.primary_image_url is None:
            self.primary_image_url = self.image

        if self.category_name is None and self.category_details is not None:
            self.category_name = self.category_details.name
        if self.category is None and self.category_name is not None:
            self.category = self.category_name
        return self


class ItemInDBAdmin(ItemInDBPublic):
    """
    Pydantic schema for an item as it appears in the database for admin view.
    Includes the stock field and full active/inactive attribute mappings.
    """

    stock: int
    attribute_mappings: List[ProductAttributeMappingResponse] = Field(default_factory=list)

    model_config = ConfigDict(from_attributes=True)


class ItemInCartResponse(BaseModel):
    name: str
    category: Optional[str] = None
    category_id: Optional[int] = None
    category_name: Optional[str] = None
    price: float
    image: Optional[str] = None
    primary_image_url: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)
