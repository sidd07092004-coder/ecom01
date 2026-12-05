# src/schemas/item.py

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .attribute import ProductAttributeMappingResponse, PublicProductAttributeResponse
from .media import PublicImageResponse


class ItemBase(BaseModel):
    """
    Base Pydantic schema for an item.
    """
    name: str
    image: Optional[str] = None
    description: Optional[str] = None
    price: float
    category: Optional[str] = None
    is_featured: bool = False


class ItemCreate(ItemBase):
    """
    Pydantic schema for creating a new item.
    Accepts `category`, `category_id`, or both (consistent).
    """
    category: Optional[str] = None
    stock: int
    category_id: Optional[int] = None

    @model_validator(mode="after")
    def _require_category_or_id(self) -> "ItemCreate":
        has_name = bool(self.category and self.category.strip())
        if not has_name and self.category_id is None:
            raise ValueError("Either category or category_id is required.")
        return self


class ItemUpdate(ItemBase):
    """
    Pydantic schema for updating an existing item.
    """
    name: Optional[str] = None
    description: Optional[str] = None
    image: Optional[str] = None
    price: Optional[float] = None
    category: Optional[str] = None
    category_id: Optional[int] = None
    is_featured: Optional[bool] = None
    stock: Optional[int] = None


class ItemInDBPublic(ItemBase):
    """
    Pydantic schema for an item as it appears in the database.
    """
    id: int
    created_at: datetime
    category_id: Optional[int] = None
    primary_image_url: Optional[str] = None
    images: List[PublicImageResponse] = Field(default_factory=list)
    attributes: List[PublicProductAttributeResponse] = Field(default_factory=list)

    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="after")
    def _populate_primary_image_url(self) -> "ItemInDBPublic":
        if self.primary_image_url is None:
            primary = next((img for img in self.images if img.is_primary), None)
            if primary is not None:
                self.primary_image_url = primary.image_url
            elif self.images:
                self.primary_image_url = self.images[0].image_url
            else:
                self.primary_image_url = self.image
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
    category: str
    price: float
    image: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)
