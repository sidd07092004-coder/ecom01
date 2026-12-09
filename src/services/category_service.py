"""Service helpers for case-insensitive Category resolution, slug generation, and synchronization."""

from __future__ import annotations

import re
from typing import Optional

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.category import Category


def normalize_slug(value: str) -> str:
    """Convert raw text into a lowercase URL-safe slug without leading/trailing hyphens."""
    return re.sub(r"[^a-z0-9]+", "-", value.strip().lower()).strip("-")


def slugify_category_name(name: str, default_slug: str = "category") -> str:
    """Convert a category name into a URL-safe slug with a safe fallback for non-alphanumeric names."""
    cleaned = normalize_slug(name)
    if cleaned:
        return cleaned
    fallback = normalize_slug(default_slug)
    return fallback or "category"


async def category_name_exists(
    db: AsyncSession,
    name: str,
    *,
    exclude_category_id: Optional[int] = None,
) -> bool:
    """Return True if another category already uses the given trimmed name (case-insensitive)."""
    stmt = select(Category.id).where(func.lower(Category.name) == name.strip().lower())
    if exclude_category_id is not None:
        stmt = stmt.where(Category.id != exclude_category_id)
    return (await db.execute(stmt)).scalars().first() is not None


async def is_category_slug_taken(
    db: AsyncSession,
    slug: str,
    *,
    exclude_category_id: Optional[int] = None,
) -> bool:
    """Return True if another category already uses the given slug (case-insensitive)."""
    stmt = select(Category.id).where(func.lower(Category.slug) == slug.lower())
    if exclude_category_id is not None:
        stmt = stmt.where(Category.id != exclude_category_id)
    return (await db.execute(stmt)).scalars().first() is not None


async def _find_unique_slug(
    db: AsyncSession,
    base_slug: str,
    *,
    exclude_category_id: Optional[int] = None,
) -> str:
    """Find an unused slug by appending -2, -3, ... when collisions exist."""
    normalized_base = normalize_slug(base_slug) or "category"
    candidate = normalized_base
    suffix = 2
    while await is_category_slug_taken(
        db,
        candidate,
        exclude_category_id=exclude_category_id,
    ):
        candidate = f"{normalized_base}-{suffix}"
        suffix += 1
    return candidate


async def generate_unique_category_slug(
    db: AsyncSession,
    name: str,
    *,
    exclude_category_id: Optional[int] = None,
    default_slug: str = "category",
) -> str:
    """Generate a unique lowercase URL-safe slug for a category name."""
    base_slug = slugify_category_name(name, default_slug=default_slug)
    return await _find_unique_slug(
        db,
        base_slug,
        exclude_category_id=exclude_category_id,
    )


async def resolve_category_slug_for_create(
    db: AsyncSession,
    *,
    name: str,
    custom_slug: Optional[str],
) -> tuple[str, bool]:
    """
    Resolve final slug for category creation and return (slug, is_manual_slug).
    Explicit custom slugs must be unique (HTTP 409 if taken); omitted slugs auto-resolve collisions.
    """
    if custom_slug is not None:
        normalized = normalize_slug(custom_slug)
        if not normalized:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Category slug must contain alphanumeric characters.",
            )
        if await is_category_slug_taken(db, normalized):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Category slug '{normalized}' is already in use.",
            )
        return normalized, True

    return await generate_unique_category_slug(db, name), False


async def resolve_category_slug_for_update(
    db: AsyncSession,
    *,
    category_id: int,
    name_updated: bool,
    new_name: Optional[str],
    slug_supplied: bool,
    supplied_slug: Optional[str],
) -> tuple[Optional[str], bool]:
    """
    Resolve target slug for partial category updates and return (resolved_slug, is_manual_slug).
    Returns (None, False) when neither name nor slug is changed.
    """
    if slug_supplied:
        assert supplied_slug is not None
        normalized = normalize_slug(supplied_slug)
        if not normalized:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Category slug must contain alphanumeric characters.",
            )
        if await is_category_slug_taken(
            db,
            normalized,
            exclude_category_id=category_id,
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Category slug '{normalized}' is already in use.",
            )
        return normalized, True

    if name_updated and new_name is not None:
        return (
            await generate_unique_category_slug(
                db,
                new_name,
                exclude_category_id=category_id,
            ),
            False,
        )

    return None, False


async def resolve_or_create_category(
    db: AsyncSession,
    raw_name: Optional[str],
) -> Optional[Category]:
    """Find an existing Category by trimmed case-insensitive name, or create one."""
    if raw_name is None:
        return None

    trimmed = raw_name.strip()
    if not trimmed:
        return None

    normalized = trimmed.lower()
    existing = (
        await db.execute(
            select(Category)
            .where(func.lower(Category.name) == normalized)
            .order_by(Category.id.asc())
        )
    ).scalars().first()
    if existing is not None:
        return existing

    for attempt in range(3):
        slug = await generate_unique_category_slug(db, trimmed)
        category = Category(name=trimmed, slug=slug)
        try:
            async with db.begin_nested():
                db.add(category)
                await db.flush()
            return category
        except IntegrityError:
            existing_after_race = (
                await db.execute(
                    select(Category)
                    .where(func.lower(Category.name) == normalized)
                    .order_by(Category.id.asc())
                )
            ).scalars().first()
            if existing_after_race is not None:
                return existing_after_race
            if attempt == 2:
                raise
