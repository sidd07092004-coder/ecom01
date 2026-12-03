# src/schemas/cart.py

from pydantic import BaseModel
from datetime import datetime
#from .item import ItemInDB
from typing import List, Optional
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
    pass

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
    category: str
    price: float
    image: Optional[str] = None
    #user_id: int
    #created_at: datetime
    
    # This is the key change: a nested Pydantic model for the related item.
    #item: ItemInCartResponse

    class Config:
        from_attributes = True

class CartInDB(BaseModel):
    """
    Pydantic schema for a full cart view, including a list of items.
    """
    items: List[CartItemInDB]
