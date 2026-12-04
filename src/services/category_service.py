"""Service helpers for case-insensitive Category resolution and synchronization."""

from __future__ import annotations

import re
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.category import Category


def slugify_category_name(name: str) -> str:
    """Convert a category name into a URL-safe slug."""
    cleaned = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    return cleaned or "category"


async def _find_unique_slug(db: AsyncSession, base_slug: str) -> str:
    candidate = base_slug
    suffix = 2
    while True:
        exists = (
            await db.execute(select(Category.id).where(Category.slug == candidate))
        ).scalar_one_or_none()
        if exists is None:
            return candidate
        candidate = f"{base_slug}-{suffix}"
        suffix += 1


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

    slug = await _find_unique_slug(db, slugify_category_name(trimmed))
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
        raise
