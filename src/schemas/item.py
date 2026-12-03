# src/schemas/item.py

from pydantic import BaseModel
from typing import Optional
from datetime import datetime

class ItemBase(BaseModel):
    """
    Base Pydantic schema for an item.
    """
    name: str
    image: Optional[str] = None
    description: Optional[str] = None
    price: float
    category: str
    is_featured: bool = False

class ItemCreate(ItemBase):
    """
    Pydantic schema for creating a new item.
    """
    stock: int

class ItemUpdate(ItemBase):
    """
    Pydantic schema for updating an existing item.
    """
    name: Optional[str] = None
    description: Optional[str] = None
    image: Optional[str] = None
    price: Optional[float] = None
    category: Optional[str] = None
    is_featured: Optional[bool] = None
    stock: Optional[int] = None

class ItemInDBPublic(ItemBase):
    """
    Pydantic schema for an item as it appears in the database.
    """
    id: int
    created_at: datetime

    class Config:
        from_attributes = True

class ItemInDBAdmin(ItemInDBPublic):
    """
    Pydantic schema for an item as it appears in the database for admin view.
    Includes the stock field.
    """
    stock: int
    
    class Config:
        from_attributes = True
class ItemInCartResponse(BaseModel):
    name: str
    category: str
    price: float
    image: Optional[str] = None
    
    class Config:
        from_attributes = True

