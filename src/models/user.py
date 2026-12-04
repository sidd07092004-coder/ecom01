# src/models/user.py

from sqlalchemy import Column, Integer, String, Boolean, DateTime, Index
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from ..database import Base

class User(Base):
    """
    SQLAlchemy model for a user in the database.
    """
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String, index=True)
    hashed_password = Column(String)
    is_admin = Column(Boolean, default=False)
    created_at = Column(DateTime, server_default=func.now())
    Phone_Number = Column(String, nullable=True, unique=True)
    Address = Column(String, nullable=True)
    City = Column(String, nullable=True)
    State = Column(String, nullable=True)
    Zip = Column(String, nullable=True)
    Name = Column(String, nullable=False)

    __table_args__ = (
        Index("uq_users_email_lower", func.lower(email), unique=True),
    )

    # Relationships
    orders = relationship("Order", back_populates="user")
    cart_items = relationship("CartItem", back_populates="user")
    revoked_tokens = relationship(
        "RevokedToken",
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
