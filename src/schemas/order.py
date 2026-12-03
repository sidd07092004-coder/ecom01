# src/schemas/order.py

from pydantic import BaseModel
from datetime import datetime
from typing import List, Optional

class OrderItemBase(BaseModel):
    """
    Base Pydantic schema for an item within an order.
    """
    item_id: int
    quantity: int
    item_name: Optional[str]
    price_at_time_of_purchase: float

class OrderItemOut(BaseModel):
    """
    Pydantic schema for a detailed order item, including the item name.
    """
    order_id: int
    item_id: int
    item_name: Optional[str]
    quantity: int
    price_at_time_of_purchase: float

    class Config:
        from_attributes = True

class OrderInDB(BaseModel):
    """
    Pydantic schema for an order as it appears in the database.
    """
    id: int
    user_id: int
    total_price: float
    #item_name: str
    status: str
    created_at: datetime
    items: List[OrderItemOut] = []

    class Config:
        from_attributes = True
