"""SQLAlchemy model for uploaded category image metadata."""

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from ..database import Base
from ..services.media_storage import build_public_image_url


class CategoryImage(Base):
    """Stores metadata and storage keys for uploaded category images."""

    __tablename__ = "category_images"

    id = Column(Integer, primary_key=True, index=True)
    category_id = Column(
        Integer,
        ForeignKey("categories.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    storage_key = Column(String, nullable=False, unique=True)
    original_filename = Column(String, nullable=False)
    content_type = Column(String, nullable=False)
    size_bytes = Column(Integer, nullable=False)
    is_primary = Column(Boolean, nullable=False, default=False)
    sort_order = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    __table_args__ = (
        Index(
            "uq_category_images_one_primary",
            category_id,
            unique=True,
            sqlite_where=is_primary.is_(True),
            postgresql_where=is_primary.is_(True),
        ),
    )

    category = relationship("Category", back_populates="images")

    @property
    def image_url(self) -> str:
        """Public URL for this stored category image."""
        return build_public_image_url(self.storage_key)
