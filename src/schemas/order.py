# src/schemas/order.py

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .attribute import SelectedAttributeSnapshot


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
    Pydantic schema for a detailed order item, including the item name and selected attributes snapshot.
    """
    order_id: int
    item_id: int
    item_name: Optional[str]
    quantity: int
    price_at_time_of_purchase: float
    selected_attributes: List[SelectedAttributeSnapshot] = Field(default_factory=list)

    model_config = ConfigDict(from_attributes=True)

    @field_validator("selected_attributes", mode="before")
    @classmethod
    def _coerce_null_selected_attributes(cls, value):
        return [] if value is None else value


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

    model_config = ConfigDict(from_attributes=True)
