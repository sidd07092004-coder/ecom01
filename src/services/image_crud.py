"""Reusable transactional CRUD helpers for ProductImage and CategoryImage records."""

from __future__ import annotations

import logging
from typing import Literal, Optional, Type, TypeVar

from fastapi import HTTPException, UploadFile, status
from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from .image_validation import validate_uploaded_image
from .media_storage import delete_storage_file, save_image_bytes

logger = logging.getLogger(__name__)

ImageModelT = TypeVar("ImageModelT")


def _validate_sort_order(sort_order: Optional[int]) -> Optional[int]:
    if sort_order is not None and sort_order < 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="sort_order must be greater than or equal to 0",
        )
    return sort_order


async def list_image_records(
    db: AsyncSession,
    *,
    model_cls: Type[ImageModelT],
    fk_col,
    parent_id: int,
) -> list[ImageModelT]:
    """List images for a parent ordered with primary first, then sort_order and id."""
    result = await db.execute(
        select(model_cls)
        .where(fk_col == parent_id)
        .order_by(model_cls.is_primary.desc(), model_cls.sort_order.asc(), model_cls.id.asc())
    )
    return list(result.scalars().all())


async def upload_image_record(
    db: AsyncSession,
    *,
    model_cls: Type[ImageModelT],
    fk_col,
    parent_fk_name: str,
    parent_id: int,
    subdir: Literal["products", "categories"],
    file: UploadFile,
    is_primary: Optional[bool] = None,
    sort_order: Optional[int] = None,
) -> ImageModelT:
    """Validate, store atomically on disk, and persist a product or category image."""
    _validate_sort_order(sort_order)
    validated = await validate_uploaded_image(file)

    existing_primary = (
        await db.execute(
            select(model_cls.id).where(fk_col == parent_id, model_cls.is_primary.is_(True))
        )
    ).scalar_one_or_none()
    effective_primary = True if existing_primary is None else bool(is_primary)

    storage_key = save_image_bytes(subdir, validated.content, validated.extension)
    try:
        if effective_primary and existing_primary is not None:
            await db.execute(
                update(model_cls)
                .where(fk_col == parent_id, model_cls.is_primary.is_(True))
                .values(is_primary=False)
            )
            await db.flush()

        record = model_cls(
            **{parent_fk_name: parent_id},
            storage_key=storage_key,
            original_filename=validated.original_filename,
            content_type=validated.content_type,
            size_bytes=validated.size_bytes,
            is_primary=effective_primary,
            sort_order=sort_order if sort_order is not None else 0,
        )
        db.add(record)
        await db.commit()
        await db.refresh(record)
        return record
    except SQLAlchemyError as exc:
        await db.rollback()
        delete_storage_file(storage_key)
        logger.exception("Failed saving %s image metadata for parent_id=%s", subdir, parent_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to save image metadata.",
        ) from exc


async def replace_image_record(
    db: AsyncSession,
    *,
    model_cls: Type[ImageModelT],
    fk_col,
    parent_id: int,
    image_id: int,
    subdir: Literal["products", "categories"],
    file: Optional[UploadFile] = None,
    is_primary: Optional[bool] = None,
    sort_order: Optional[int] = None,
) -> ImageModelT:
    """Replace file bytes and/or update metadata safely while preserving the old file on failure."""
    _validate_sort_order(sort_order)

    record = (
        await db.execute(
            select(model_cls).where(model_cls.id == image_id, fk_col == parent_id)
        )
    ).scalars().first()
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Image not found",
        )

    if file is None and is_primary is None and sort_order is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide a replacement image file, is_primary, or sort_order.",
        )

    old_storage_key = record.storage_key
    new_storage_key: Optional[str] = None
    validated = None

    if file is not None:
        validated = await validate_uploaded_image(file)
        new_storage_key = save_image_bytes(subdir, validated.content, validated.extension)

    try:
        if is_primary is True and not record.is_primary:
            await db.execute(
                update(model_cls)
                .where(
                    fk_col == parent_id,
                    model_cls.id != image_id,
                    model_cls.is_primary.is_(True),
                )
                .values(is_primary=False)
            )
            await db.flush()
            record.is_primary = True
        elif is_primary is False and record.is_primary:
            record.is_primary = False
            await db.flush()
            replacement_primary = (
                await db.execute(
                    select(model_cls)
                    .where(fk_col == parent_id, model_cls.id != image_id)
                    .order_by(model_cls.sort_order.asc(), model_cls.id.asc())
                    .limit(1)
                )
            ).scalars().first()
            if replacement_primary is not None:
                replacement_primary.is_primary = True

        if sort_order is not None:
            record.sort_order = sort_order

        if new_storage_key is not None and validated is not None:
            record.storage_key = new_storage_key
            record.original_filename = validated.original_filename
            record.content_type = validated.content_type
            record.size_bytes = validated.size_bytes

        await db.commit()
        await db.refresh(record)
    except SQLAlchemyError as exc:
        await db.rollback()
        if new_storage_key is not None:
            delete_storage_file(new_storage_key)
        logger.exception("Failed updating %s image_id=%s", subdir, image_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update image metadata.",
        ) from exc

    if new_storage_key is not None and new_storage_key != old_storage_key:
        delete_storage_file(old_storage_key)

    return record


async def delete_image_record(
    db: AsyncSession,
    *,
    model_cls: Type[ImageModelT],
    fk_col,
    parent_id: int,
    image_id: int,
) -> None:
    """Delete an image record, promote a fallback primary if needed, then remove physical file."""
    record = (
        await db.execute(
            select(model_cls).where(model_cls.id == image_id, fk_col == parent_id)
        )
    ).scalars().first()
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Image not found",
        )

    old_storage_key = record.storage_key
    was_primary = bool(record.is_primary)

    try:
        await db.delete(record)
        await db.flush()

        if was_primary:
            next_image = (
                await db.execute(
                    select(model_cls)
                    .where(fk_col == parent_id)
                    .order_by(model_cls.sort_order.asc(), model_cls.id.asc())
                    .limit(1)
                )
            ).scalars().first()
            if next_image is not None:
                next_image.is_primary = True

        await db.commit()
    except SQLAlchemyError as exc:
        await db.rollback()
        logger.exception("Failed deleting image_id=%s", image_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to delete image record.",
        ) from exc

    delete_storage_file(old_storage_key)
