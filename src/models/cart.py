# src/models/cart.py

from sqlalchemy import Column, Integer, ForeignKey, DateTime, String, Float, JSON
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func, text
from ..database import Base

class CartItem(Base):
    """
    SQLAlchemy model for a persistent cart item.
    """
    __tablename__ = "cart_items"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    item_id = Column(Integer, ForeignKey("items.id"))
    quantity = Column(Integer, default=1)
    selected_attributes = Column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
        default=list,
        server_default=text("'[]'"),
    )
    created_at = Column(DateTime, server_default=func.now())

    # Relationships
    user = relationship("User", back_populates="cart_items")
    #item = relationship("Item", foreign_keys=[item_id])
    item = relationship("Item")

