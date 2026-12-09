"""Database row-locking helpers for serializing concurrent cart and checkout operations."""

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.user import User


async def lock_user_for_update(db: AsyncSession, user_id: int) -> None:
    """
    Acquire a row-level FOR UPDATE lock on the user's record within the active transaction.
    On PostgreSQL, this serializes concurrent cart modifications and checkout for the same user.
    """
    locked_id = (
        await db.execute(
            select(User.id).where(User.id == user_id).with_for_update()
        )
    ).scalar_one_or_none()
    if locked_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )
