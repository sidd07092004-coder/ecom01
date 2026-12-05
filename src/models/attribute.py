"""SQLAlchemy models for dynamic product attributes, predefined values, and product mappings."""

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func, true

from ..database import Base


class AttributeMaster(Base):
    """Reusable attribute definition (DROPDOWN, TEXTBOX, or DISPLAY_ONLY)."""

    __tablename__ = "attribute_master"

    id = Column(Integer, primary_key=True, index=True)
    attribute_name = Column(String, nullable=False, index=True)
    type = Column(String, nullable=False)
    is_active = Column(Boolean, nullable=False, default=True, server_default=true(), index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    __table_args__ = (
        CheckConstraint(
            "type IN ('DROPDOWN', 'TEXTBOX', 'DISPLAY_ONLY')",
            name="ck_attribute_master_type",
        ),
        Index("uq_attribute_master_name_lower", func.lower(attribute_name), unique=True),
    )

    values = relationship(
        "AttributeMasterValue",
        back_populates="attribute",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="asc(AttributeMasterValue.id)",
    )
    product_mappings = relationship(
        "ProductAttributeValue",
        back_populates="attribute",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class AttributeMasterValue(Base):
    """Predefined value option belonging to an attribute_master record."""

    __tablename__ = "attribute_master_values"

    id = Column(Integer, primary_key=True, index=True)
    attribute_master_id = Column(
        Integer,
        ForeignKey("attribute_master.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    value = Column(String, nullable=False)
    is_active = Column(Boolean, nullable=False, default=True, server_default=true(), index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    __table_args__ = (
        UniqueConstraint(
            "id",
            "attribute_master_id",
            name="uq_attribute_master_values_id_attr",
        ),
        Index(
            "uq_attribute_master_values_attr_value_lower",
            attribute_master_id,
            func.lower(value),
            unique=True,
        ),
    )

    attribute = relationship("AttributeMaster", back_populates="values")
    product_mappings = relationship(
        "ProductAttributeValue",
        back_populates="attribute_value",
        foreign_keys="ProductAttributeValue.value_id",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class ProductAttributeValue(Base):
    """Mapping connecting an Item (product) to an AttributeMaster and optional AttributeMasterValue."""

    __tablename__ = "product_attribute_values"

    id = Column(Integer, primary_key=True, index=True)
    product_id = Column(
        Integer,
        ForeignKey("items.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    attribute_master_id = Column(
        Integer,
        ForeignKey("attribute_master.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    value_id = Column(
        Integer,
        ForeignKey("attribute_master_values.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["value_id", "attribute_master_id"],
            ["attribute_master_values.id", "attribute_master_values.attribute_master_id"],
            name="fk_pav_value_belongs_to_attr",
            ondelete="CASCADE",
        ),
        Index(
            "uq_pav_product_attr_value",
            product_id,
            attribute_master_id,
            value_id,
            unique=True,
            sqlite_where=value_id.is_not(None),
            postgresql_where=value_id.is_not(None),
        ),
        Index(
            "uq_pav_product_attr_null_value",
            product_id,
            attribute_master_id,
            unique=True,
            sqlite_where=value_id.is_(None),
            postgresql_where=value_id.is_(None),
        ),
    )

    product = relationship("Item", back_populates="attribute_mappings")
    attribute = relationship("AttributeMaster", back_populates="product_mappings")
    attribute_value = relationship(
        "AttributeMasterValue",
        back_populates="product_mappings",
        foreign_keys=[value_id],
    )
