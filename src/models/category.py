"""SQLAlchemy model for product categories."""

from sqlalchemy import Column, DateTime, Index, Integer, String
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from ..database import Base


class Category(Base):
    """Normalized product category supporting multiple products and category images."""

    __tablename__ = "categories"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False, index=True)
    slug = Column(String, nullable=False, unique=True, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    __table_args__ = (
        Index("uq_categories_name_lower", func.lower(name), unique=True),
    )

    products = relationship("Item", back_populates="category_rel")
    images = relationship(
        "CategoryImage",
        back_populates="category",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="desc(CategoryImage.is_primary), asc(CategoryImage.sort_order), asc(CategoryImage.id)",
    )
