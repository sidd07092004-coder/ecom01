# src/schemas/cart.py

from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .attribute import CartAttributeSelectionCreate, SelectedAttributeSnapshot
from .item import ItemInCartResponse


class CartItemBase(BaseModel):
    """
    Base Pydantic schema for a cart item.
    """
    item_id: int
    quantity: int


class CartItemCreate(CartItemBase):
    """
    Pydantic schema for adding a new item to the cart.
    """
    selected_attributes: Optional[List[CartAttributeSelectionCreate]] = Field(
        default=None,
        description="Optional customer-selected DROPDOWN options and TEXTBOX inputs",
    )


class CartItemUpdate(BaseModel):
    """
    Pydantic schema for updating a cart item's quantity.
    """
    quantity: int


class CartItemInDB(CartItemBase):
    """
    Pydantic schema for a cart item as it appears in the database.
    """
    id: int
    name: str
    category_id: Optional[int] = None
    category: Optional[str] = None
    category_name: Optional[str] = None
    price: float
    image: Optional[str] = None
    primary_image_url: Optional[str] = None
    selected_attributes: List[SelectedAttributeSnapshot] = Field(default_factory=list)

    model_config = ConfigDict(from_attributes=True)

    @field_validator("selected_attributes", mode="before")
    @classmethod
    def _coerce_null_selected_attributes(cls, value):
        return [] if value is None else value


class CartInDB(BaseModel):
    """
    Pydantic schema for a full cart view, including a list of items.
    """
    items: List[CartItemInDB]
