# src/models/item.py
from sqlalchemy.orm import relationship
from sqlalchemy import Column, Integer, String, Float, Boolean, DateTime, ForeignKey
from sqlalchemy.sql import func
from ..database import Base


class Item(Base):
    """
    SQLAlchemy model for an item/product in the database.
    """
    __tablename__ = "items"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, index=True)
    description = Column(String)
    price = Column(Float)
    stock = Column(Integer, default=0)
    category = Column(String)
    category_id = Column(
        Integer,
        ForeignKey("categories.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    image = Column(String, nullable=True)
    is_featured = Column(Boolean, default=False)
    created_at = Column(DateTime, server_default=func.now())

    cart_items = relationship("CartItem", back_populates="item")
    category_rel = relationship("Category", back_populates="products")
    images = relationship(
        "ProductImage",
        back_populates="product",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="desc(ProductImage.is_primary), asc(ProductImage.sort_order), asc(ProductImage.id)",
    )
    attribute_mappings = relationship(
        "ProductAttributeValue",
        back_populates="product",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="asc(ProductAttributeValue.id)",
    )
