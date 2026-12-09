"""Service layer for dynamic product attribute management, mapping validation, and cart selection snapshots."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

from fastapi import HTTPException, status
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..models.attribute import AttributeMaster, AttributeMasterValue, ProductAttributeValue
from ..models.category import Category
from ..models.item import Item
from ..schemas.attribute import (
    AttributeMasterCreate,
    AttributeMasterResponse,
    AttributeMasterUpdate,
    AttributeType,
    AttributeValueCreate,
    AttributeValueResponse,
    AttributeValueUpdate,
    CartAttributeSelectionCreate,
    ProductAttributeMappingCreate,
    ProductAttributeMappingResponse,
    ProductAttributeMappingUpdate,
    PublicProductAttributeResponse,
    PublicProductAttributeValueResponse,
)
from ..schemas.item import ItemInDBAdmin, ItemInDBPublic
from ..schemas.media import PublicCategorySummary, PublicImageResponse


def product_attribute_load_options() -> tuple:
    """SQLAlchemy selectinload options for loading a product's attribute mappings without N+1 queries."""
    return (
        selectinload(Item.attribute_mappings).selectinload(ProductAttributeValue.attribute),
        selectinload(Item.attribute_mappings).selectinload(ProductAttributeValue.attribute_value),
    )


def product_relation_load_options() -> tuple:
    """SQLAlchemy selectinload options for loading product images, category relationship, and attributes."""
    return (
        selectinload(Item.images),
        selectinload(Item.category_rel),
        *product_attribute_load_options(),
    )


def resolve_item_primary_image_url(item: Item) -> Optional[str]:
    """
    Resolve effective primary image URL from uploaded ProductImage records,
    falling back to legacy `Item.image` only when no uploaded ProductImage exists.
    """
    images = list(item.images or [])
    if images:
        primary = next((img for img in images if img.is_primary), None)
        return primary.image_url if primary is not None else images[0].image_url
    return item.image


def resolve_item_category_fields(
    item: Item,
) -> Tuple[Optional[int], Optional[str], Optional[PublicCategorySummary]]:
    """
    Resolve `(category_id, category_name, category_details)` strictly from `Item.category_rel`.
    Returns `(None, None, None)` when `category_id` is None rather than reading stale legacy `Item.category`.
    """
    if item.category_id is None or item.category_rel is None:
        return None, None, None
    category_obj = item.category_rel
    return (
        category_obj.id,
        category_obj.name,
        PublicCategorySummary.model_validate(category_obj),
    )


def apply_product_search_filter(query, q: Optional[str]):
    """Filter product queries by name, description, or related Category name/slug."""
    if not q or not q.strip():
        return query
    search_term = f"%{q.strip().lower()}%"
    return query.outerjoin(Item.category_rel).where(
        func.lower(func.coalesce(Item.name, "")).like(search_term)
        | func.lower(func.coalesce(Item.description, "")).like(search_term)
        | func.lower(func.coalesce(Category.name, "")).like(search_term)
        | func.lower(func.coalesce(Category.slug, "")).like(search_term)
    )


async def ensure_product_exists(db: AsyncSession, product_id: int) -> Item:
    """Verify that a product exists in `items`, raising 404 if not found."""
    product = (
        await db.execute(select(Item).where(Item.id == product_id))
    ).scalars().first()
    if product is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found",
        )
    return product


async def get_attribute_master(
    db: AsyncSession,
    attribute_id: int,
    *,
    with_values: bool = False,
) -> AttributeMaster:
    """Fetch an AttributeMaster by ID or raise 404."""
    stmt = select(AttributeMaster).where(AttributeMaster.id == attribute_id)
    if with_values:
        stmt = stmt.options(selectinload(AttributeMaster.values)).execution_options(
            populate_existing=True
        )
    attr = (await db.execute(stmt)).scalars().first()
    if attr is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Attribute not found",
        )
    return attr


async def get_attribute_value(db: AsyncSession, value_id: int) -> AttributeMasterValue:
    """Fetch an AttributeMasterValue by ID or raise 404."""
    val = (
        await db.execute(
            select(AttributeMasterValue).where(AttributeMasterValue.id == value_id)
        )
    ).scalars().first()
    if val is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Attribute value not found",
        )
    return val


async def get_mapping_with_relations(
    db: AsyncSession,
    mapping_id: int,
) -> ProductAttributeValue:
    """Fetch a ProductAttributeValue mapping with attribute and value relations or raise 404."""
    mapping = (
        await db.execute(
            select(ProductAttributeValue)
            .options(
                selectinload(ProductAttributeValue.attribute),
                selectinload(ProductAttributeValue.attribute_value),
            )
            .execution_options(populate_existing=True)
            .where(ProductAttributeValue.id == mapping_id)
        )
    ).scalars().first()
    if mapping is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product attribute mapping not found",
        )
    return mapping


async def create_attribute_master(
    db: AsyncSession,
    payload: AttributeMasterCreate,
) -> AttributeMaster:
    """Create a new attribute_master record with case-insensitive uniqueness."""
    existing = (
        await db.execute(
            select(AttributeMaster.id).where(
                func.lower(AttributeMaster.attribute_name) == payload.attribute_name.lower()
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Attribute '{payload.attribute_name}' already exists.",
        )

    attr = AttributeMaster(
        attribute_name=payload.attribute_name,
        type=payload.type.value,
        is_active=payload.is_active,
    )
    try:
        db.add(attr)
        await db.commit()
        await db.refresh(attr)
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Attribute '{payload.attribute_name}' already exists.",
        ) from exc
    except SQLAlchemyError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create attribute.",
        ) from exc
    return attr


async def list_attribute_masters(
    db: AsyncSession,
    *,
    is_active: Optional[bool] = None,
    attr_type: Optional[AttributeType] = None,
) -> List[AttributeMaster]:
    """List attribute_master records with optional active status and type filters."""
    stmt = select(AttributeMaster)
    if is_active is not None:
        stmt = stmt.where(AttributeMaster.is_active.is_(is_active))
    if attr_type is not None:
        stmt = stmt.where(AttributeMaster.type == attr_type.value)
    stmt = stmt.order_by(AttributeMaster.id.asc())
    return list((await db.execute(stmt)).scalars().all())


async def update_attribute_master(
    db: AsyncSession,
    attribute_id: int,
    payload: AttributeMasterUpdate,
) -> AttributeMaster:
    """Partially update an attribute_master, blocking unsafe type changes."""
    attr = await get_attribute_master(db, attribute_id)
    update_data = payload.model_dump(exclude_unset=True)
    if not update_data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No fields provided to update.",
        )

    for required_field in ("attribute_name", "type", "is_active"):
        if required_field in update_data and update_data[required_field] is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"{required_field} must not be null.",
            )

    if "attribute_name" in update_data:
        new_name = update_data["attribute_name"]
        conflict = (
            await db.execute(
                select(AttributeMaster.id).where(
                    func.lower(AttributeMaster.attribute_name) == new_name.lower(),
                    AttributeMaster.id != attribute_id,
                )
            )
        ).scalar_one_or_none()
        if conflict is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Attribute '{new_name}' already exists.",
            )

    if "type" in update_data:
        new_type = (
            update_data["type"].value
            if isinstance(update_data["type"], AttributeType)
            else str(update_data["type"])
        )
        if new_type != attr.type:
            await _validate_attribute_type_transition(
                db,
                attribute_id=attribute_id,
                current_type=attr.type,
                new_type=new_type,
            )

    try:
        if "attribute_name" in update_data:
            attr.attribute_name = update_data["attribute_name"]
        if "type" in update_data:
            raw_type = update_data["type"]
            attr.type = raw_type.value if isinstance(raw_type, AttributeType) else str(raw_type)
        if "is_active" in update_data:
            attr.is_active = bool(update_data["is_active"])
        attr.updated_at = datetime.now(timezone.utc)
        await db.commit()
        await db.refresh(attr)
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Attribute name already exists.",
        ) from exc
    except SQLAlchemyError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update attribute.",
        ) from exc

    return attr


async def _validate_attribute_type_transition(
    db: AsyncSession,
    *,
    attribute_id: int,
    current_type: str,
    new_type: str,
) -> None:
    """Prevent attribute type changes that would invalidate existing values or product mappings."""
    value_count = int(
        (
            await db.execute(
                select(func.count(AttributeMasterValue.id)).where(
                    AttributeMasterValue.attribute_master_id == attribute_id
                )
            )
        ).scalar_one()
        or 0
    )
    total_mapping_count = int(
        (
            await db.execute(
                select(func.count(ProductAttributeValue.id)).where(
                    ProductAttributeValue.attribute_master_id == attribute_id
                )
            )
        ).scalar_one()
        or 0
    )

    if new_type == AttributeType.TEXTBOX.value:
        if value_count > 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Cannot change attribute type from {current_type} to TEXTBOX while "
                    f"{value_count} predefined value(s) exist."
                ),
            )
        if total_mapping_count > 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Cannot change attribute type from {current_type} to TEXTBOX while "
                    f"{total_mapping_count} product mapping(s) exist."
                ),
            )

    if current_type == AttributeType.TEXTBOX.value and new_type in (
        AttributeType.DROPDOWN.value,
        AttributeType.DISPLAY_ONLY.value,
    ):
        null_mapping_count = int(
            (
                await db.execute(
                    select(func.count(ProductAttributeValue.id)).where(
                        ProductAttributeValue.attribute_master_id == attribute_id,
                        ProductAttributeValue.value_id.is_(None),
                    )
                )
            ).scalar_one()
            or 0
        )
        if null_mapping_count > 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Cannot change attribute type from TEXTBOX to {new_type} while "
                    f"{null_mapping_count} product mapping(s) with null value_id exist."
                ),
            )


async def delete_attribute_master(db: AsyncSession, attribute_id: int) -> None:
    """Hard delete an attribute and cascade delete its values and product mappings."""
    attr = await get_attribute_master(db, attribute_id)
    try:
        if db.get_bind().dialect.name == "sqlite":
            await db.execute(
                delete(ProductAttributeValue).where(
                    ProductAttributeValue.attribute_master_id == attribute_id
                )
            )
            await db.execute(
                delete(AttributeMasterValue).where(
                    AttributeMasterValue.attribute_master_id == attribute_id
                )
            )
        await db.delete(attr)
        await db.commit()
    except SQLAlchemyError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to delete attribute.",
        ) from exc


async def create_attribute_value(
    db: AsyncSession,
    attribute_id: int,
    payload: AttributeValueCreate,
) -> AttributeMasterValue:
    """Create a predefined value for an existing non-TEXTBOX attribute."""
    attr = await get_attribute_master(db, attribute_id)
    if attr.type == AttributeType.TEXTBOX.value:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Predefined values cannot be created for TEXTBOX attributes.",
        )

    existing = (
        await db.execute(
            select(AttributeMasterValue.id).where(
                AttributeMasterValue.attribute_master_id == attribute_id,
                func.lower(AttributeMasterValue.value) == payload.value.lower(),
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Value '{payload.value}' already exists for attribute '{attr.attribute_name}'.",
        )

    val = AttributeMasterValue(
        attribute_master_id=attribute_id,
        value=payload.value,
        is_active=payload.is_active,
    )
    try:
        db.add(val)
        await db.commit()
        await db.refresh(val)
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Value '{payload.value}' already exists for this attribute.",
        ) from exc
    except SQLAlchemyError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create attribute value.",
        ) from exc
    return val


async def list_attribute_values(
    db: AsyncSession,
    attribute_id: int,
    *,
    is_active: Optional[bool] = None,
) -> List[AttributeMasterValue]:
    """List values belonging to a specific attribute, optionally filtered by active status."""
    await get_attribute_master(db, attribute_id)
    stmt = select(AttributeMasterValue).where(
        AttributeMasterValue.attribute_master_id == attribute_id
    )
    if is_active is not None:
        stmt = stmt.where(AttributeMasterValue.is_active.is_(is_active))
    stmt = stmt.order_by(AttributeMasterValue.id.asc())
    return list((await db.execute(stmt)).scalars().all())


async def update_attribute_value(
    db: AsyncSession,
    value_id: int,
    payload: AttributeValueUpdate,
) -> AttributeMasterValue:
    """Update an attribute_master_values record's text value or active status."""
    val = await get_attribute_value(db, value_id)
    update_data = payload.model_dump(exclude_unset=True)
    if not update_data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No fields provided to update.",
        )

    for required_field in ("value", "is_active"):
        if required_field in update_data and update_data[required_field] is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"{required_field} must not be null.",
            )

    if "value" in update_data:
        new_value = update_data["value"]
        conflict = (
            await db.execute(
                select(AttributeMasterValue.id).where(
                    AttributeMasterValue.attribute_master_id == val.attribute_master_id,
                    func.lower(AttributeMasterValue.value) == new_value.lower(),
                    AttributeMasterValue.id != value_id,
                )
            )
        ).scalar_one_or_none()
        if conflict is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Value '{new_value}' already exists for this attribute.",
            )

    try:
        if "value" in update_data:
            val.value = update_data["value"]
        if "is_active" in update_data:
            val.is_active = bool(update_data["is_active"])
        val.updated_at = datetime.now(timezone.utc)
        await db.commit()
        await db.refresh(val)
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Value already exists for this attribute.",
        ) from exc
    except SQLAlchemyError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update attribute value.",
        ) from exc

    return val


async def delete_attribute_value(db: AsyncSession, value_id: int) -> None:
    """Hard delete an attribute value and cascade delete product mappings referring to it."""
    val = await get_attribute_value(db, value_id)
    try:
        if db.get_bind().dialect.name == "sqlite":
            await db.execute(
                delete(ProductAttributeValue).where(
                    ProductAttributeValue.value_id == value_id
                )
            )
        await db.delete(val)
        await db.commit()
    except SQLAlchemyError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to delete attribute value.",
        ) from exc


async def _validate_mapping_combination(
    db: AsyncSession,
    *,
    product_id: int,
    attribute_master_id: int,
    value_id: Optional[int],
    exclude_mapping_id: Optional[int] = None,
) -> Tuple[AttributeMaster, Optional[AttributeMasterValue]]:
    """Validate product, active attribute, value ownership, type/value combination, and uniqueness."""
    await ensure_product_exists(db, product_id)
    attr = await get_attribute_master(db, attribute_master_id)
    if not attr.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot map inactive attribute '{attr.attribute_name}' to a product.",
        )

    val_obj: Optional[AttributeMasterValue] = None
    if attr.type == AttributeType.TEXTBOX.value:
        if value_id is not None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="TEXTBOX attribute mappings must have value_id set to null.",
            )
        dup_stmt = select(ProductAttributeValue.id).where(
            ProductAttributeValue.product_id == product_id,
            ProductAttributeValue.attribute_master_id == attribute_master_id,
            ProductAttributeValue.value_id.is_(None),
        )
        if exclude_mapping_id is not None:
            dup_stmt = dup_stmt.where(ProductAttributeValue.id != exclude_mapping_id)
        if (await db.execute(dup_stmt)).scalar_one_or_none() is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"TEXTBOX attribute '{attr.attribute_name}' is already mapped to this product.",
            )
    else:
        if value_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"value_id is required for {attr.type} attribute mappings.",
            )
        val_obj = await get_attribute_value(db, value_id)
        if val_obj.attribute_master_id != attr.id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Attribute value {value_id} belongs to attribute "
                    f"{val_obj.attribute_master_id}, not attribute {attr.id}."
                ),
            )
        dup_stmt = select(ProductAttributeValue.id).where(
            ProductAttributeValue.product_id == product_id,
            ProductAttributeValue.attribute_master_id == attribute_master_id,
            ProductAttributeValue.value_id == value_id,
        )
        if exclude_mapping_id is not None:
            dup_stmt = dup_stmt.where(ProductAttributeValue.id != exclude_mapping_id)
        if (await db.execute(dup_stmt)).scalar_one_or_none() is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This attribute and value mapping already exists for the product.",
            )

    return attr, val_obj


async def create_product_attribute_mapping(
    db: AsyncSession,
    product_id: int,
    payload: ProductAttributeMappingCreate,
) -> ProductAttributeMappingResponse:
    """Create and return a validated product-attribute-value mapping."""
    await _validate_mapping_combination(
        db,
        product_id=product_id,
        attribute_master_id=payload.attribute_master_id,
        value_id=payload.value_id,
    )

    mapping = ProductAttributeValue(
        product_id=product_id,
        attribute_master_id=payload.attribute_master_id,
        value_id=payload.value_id,
    )
    try:
        db.add(mapping)
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Duplicate or invalid product attribute mapping.",
        ) from exc
    except SQLAlchemyError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create product attribute mapping.",
        ) from exc

    loaded = await get_mapping_with_relations(db, mapping.id)
    return build_mapping_response(loaded)


async def list_product_attribute_mappings(
    db: AsyncSession,
    product_id: int,
) -> List[ProductAttributeMappingResponse]:
    """List all attribute mappings (active and inactive) for an existing product."""
    await ensure_product_exists(db, product_id)
    rows = (
        await db.execute(
            select(ProductAttributeValue)
            .options(
                selectinload(ProductAttributeValue.attribute),
                selectinload(ProductAttributeValue.attribute_value),
            )
            .where(ProductAttributeValue.product_id == product_id)
            .order_by(ProductAttributeValue.id.asc())
        )
    ).scalars().all()
    return [build_mapping_response(row) for row in rows]


async def update_product_attribute_mapping(
    db: AsyncSession,
    mapping_id: int,
    payload: ProductAttributeMappingUpdate,
) -> ProductAttributeMappingResponse:
    """Update an existing product attribute mapping after full combination validation."""
    mapping = await get_mapping_with_relations(db, mapping_id)
    update_data = payload.model_dump(exclude_unset=True)
    if not update_data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No fields provided to update.",
        )

    if "attribute_master_id" in update_data and update_data["attribute_master_id"] is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="attribute_master_id must not be null.",
        )

    target_attr_id = (
        update_data["attribute_master_id"]
        if "attribute_master_id" in update_data
        else mapping.attribute_master_id
    )
    target_value_id = (
        update_data["value_id"]
        if "value_id" in update_data
        else mapping.value_id
    )

    await _validate_mapping_combination(
        db,
        product_id=mapping.product_id,
        attribute_master_id=target_attr_id,
        value_id=target_value_id,
        exclude_mapping_id=mapping.id,
    )

    try:
        mapping.attribute_master_id = target_attr_id
        mapping.value_id = target_value_id
        mapping.updated_at = datetime.now(timezone.utc)
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Duplicate or invalid product attribute mapping.",
        ) from exc
    except SQLAlchemyError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update product attribute mapping.",
        ) from exc

    loaded = await get_mapping_with_relations(db, mapping.id)
    return build_mapping_response(loaded)


async def delete_product_attribute_mapping(db: AsyncSession, mapping_id: int) -> None:
    """Delete a product attribute mapping by mapping ID."""
    mapping = await get_mapping_with_relations(db, mapping_id)
    try:
        await db.delete(mapping)
        await db.commit()
    except SQLAlchemyError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to delete product attribute mapping.",
        ) from exc


def build_mapping_response(mapping: ProductAttributeValue) -> ProductAttributeMappingResponse:
    """Serialize a ProductAttributeValue ORM object with full attribute and value details."""
    attr = mapping.attribute
    val = mapping.attribute_value
    return ProductAttributeMappingResponse(
        id=mapping.id,
        product_id=mapping.product_id,
        attribute_master_id=mapping.attribute_master_id,
        attribute_name=attr.attribute_name,
        type=AttributeType(attr.type),
        attribute_is_active=bool(attr.is_active),
        value_id=mapping.value_id,
        value=val.value if val is not None else None,
        value_is_active=bool(val.is_active) if val is not None else None,
        attribute=AttributeMasterResponse.model_validate(attr),
        attribute_value=AttributeValueResponse.model_validate(val) if val is not None else None,
        created_at=mapping.created_at,
        updated_at=mapping.updated_at,
    )


def build_public_product_attributes(item: Item) -> List[PublicProductAttributeResponse]:
    """Construct the grouped public attributes array containing only active attributes and active values."""
    mappings = sorted(list(item.attribute_mappings or []), key=lambda m: m.id)
    grouped: Dict[int, PublicProductAttributeResponse] = {}
    seen_values: Dict[int, set[int]] = {}

    for mapping in mappings:
        attr = mapping.attribute
        if attr is None or not attr.is_active:
            continue

        attr_type = AttributeType(attr.type)
        if attr_type == AttributeType.TEXTBOX:
            if mapping.value_id is not None:
                continue
            if attr.id not in grouped:
                grouped[attr.id] = PublicProductAttributeResponse(
                    attribute_id=attr.id,
                    attribute_name=attr.attribute_name,
                    type=attr_type,
                    values=[],
                )
            continue

        val = mapping.attribute_value
        if val is None or not val.is_active or val.attribute_master_id != attr.id:
            continue

        if attr.id not in grouped:
            grouped[attr.id] = PublicProductAttributeResponse(
                attribute_id=attr.id,
                attribute_name=attr.attribute_name,
                type=attr_type,
                values=[],
            )
            seen_values[attr.id] = set()

        if val.id not in seen_values[attr.id]:
            seen_values[attr.id].add(val.id)
            grouped[attr.id].values.append(
                PublicProductAttributeValueResponse(value_id=val.id, value=val.value)
            )

    result: List[PublicProductAttributeResponse] = []
    for attr_id in sorted(grouped.keys()):
        entry = grouped[attr_id]
        if entry.type != AttributeType.TEXTBOX and not entry.values:
            continue
        entry.values.sort(key=lambda v: v.value_id)
        result.append(entry)
    return result


def build_admin_product_attribute_mappings(item: Item) -> List[ProductAttributeMappingResponse]:
    """Return all active and inactive mappings for an admin product response."""
    mappings = sorted(list(item.attribute_mappings or []), key=lambda m: m.id)
    return [
        build_mapping_response(m)
        for m in mappings
        if m.attribute is not None
    ]


def _build_base_item_response_fields(item: Item) -> dict:
    images = [PublicImageResponse.model_validate(img) for img in (item.images or [])]
    primary_url = resolve_item_primary_image_url(item)
    category_id, category_name, category_details = resolve_item_category_fields(item)
    return {
        "id": item.id,
        "name": item.name,
        "description": item.description,
        "price": item.price,
        "category_id": category_id,
        "category": category_name,
        "category_name": category_name,
        "category_details": category_details,
        "image": primary_url,
        "primary_image_url": primary_url,
        "images": images,
        "attributes": build_public_product_attributes(item),
        "is_featured": bool(item.is_featured),
        "created_at": item.created_at,
    }


def build_item_public_response(item: Item) -> ItemInDBPublic:
    """Serialize an Item into ItemInDBPublic with category_rel truth, images, and active attributes."""
    return ItemInDBPublic(**_build_base_item_response_fields(item))


def build_item_admin_response(item: Item) -> ItemInDBAdmin:
    """Serialize an Item into ItemInDBAdmin with stock, category_rel truth, images, and full mappings."""
    return ItemInDBAdmin(
        **_build_base_item_response_fields(item),
        stock=item.stock,
        attribute_mappings=build_admin_product_attribute_mappings(item),
    )


async def validate_and_build_cart_selection_snapshot(
    db: AsyncSession,
    *,
    product_id: int,
    selections: Optional[List[CartAttributeSelectionCreate]],
) -> List[dict]:
    """
    Validate customer-submitted attribute selections against the product's active mappings
    and build a canonical, deterministically ordered JSON snapshot.
    """
    if not selections:
        return []

    seen_attr_ids: set[int] = set()
    for sel in selections:
        if sel.attribute_id in seen_attr_ids:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Duplicate selection provided for attribute_id {sel.attribute_id}.",
            )
        seen_attr_ids.add(sel.attribute_id)

    mappings = (
        await db.execute(
            select(ProductAttributeValue)
            .options(
                selectinload(ProductAttributeValue.attribute),
                selectinload(ProductAttributeValue.attribute_value),
            )
            .where(ProductAttributeValue.product_id == product_id)
        )
    ).scalars().all()

    mappings_by_attr: Dict[int, List[ProductAttributeValue]] = {}
    for mapping in mappings:
        mappings_by_attr.setdefault(mapping.attribute_master_id, []).append(mapping)

    snapshot: List[dict] = []
    for sel in selections:
        attr_mappings = mappings_by_attr.get(sel.attribute_id)
        if not attr_mappings:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Attribute {sel.attribute_id} is not available for this product.",
            )

        attr = attr_mappings[0].attribute
        if attr is None or not attr.is_active:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Attribute {sel.attribute_id} is inactive and cannot be selected.",
            )

        if attr.type == AttributeType.DISPLAY_ONLY.value:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"DISPLAY_ONLY attribute '{attr.attribute_name}' cannot be selected by customers."
                ),
            )

        if attr.type == AttributeType.TEXTBOX.value:
            if sel.value_id is not None or sel.text_value is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"TEXTBOX attribute '{attr.attribute_name}' requires text_value and no value_id.",
                )
            has_null_mapping = any(m.value_id is None for m in attr_mappings)
            if not has_null_mapping:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"TEXTBOX attribute '{attr.attribute_name}' is not enabled for this product.",
                )
            snapshot.append(
                {
                    "attribute_id": attr.id,
                    "attribute_name": attr.attribute_name,
                    "type": AttributeType.TEXTBOX.value,
                    "text_value": sel.text_value,
                }
            )
            continue

        if attr.type == AttributeType.DROPDOWN.value:
            if sel.value_id is None or sel.text_value is not None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"DROPDOWN attribute '{attr.attribute_name}' requires value_id and no text_value.",
                )
            matched_mapping = next(
                (m for m in attr_mappings if m.value_id == sel.value_id),
                None,
            )
            if matched_mapping is None or matched_mapping.attribute_value is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"Selected value_id {sel.value_id} is not mapped to attribute "
                        f"'{attr.attribute_name}' for this product."
                    ),
                )
            val = matched_mapping.attribute_value
            if not val.is_active or val.attribute_master_id != attr.id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"Selected value '{val.value}' for attribute '{attr.attribute_name}' is inactive."
                    ),
                )
            snapshot.append(
                {
                    "attribute_id": attr.id,
                    "attribute_name": attr.attribute_name,
                    "type": AttributeType.DROPDOWN.value,
                    "value_id": val.id,
                    "value": val.value,
                }
            )

    snapshot.sort(key=lambda entry: entry["attribute_id"])
    return snapshot


def canonical_selection_key(snapshot: Optional[List[dict]]) -> tuple:
    """Build a canonical, order-independent key for comparing cart item attribute selections."""
    if not snapshot:
        return ()

    normalized_items = []
    for entry in snapshot:
        attr_type = entry.get("type")
        text_val = entry.get("text_value")
        normalized_text = text_val.strip() if isinstance(text_val, str) else None
        normalized_items.append(
            (
                int(entry["attribute_id"]),
                str(attr_type),
                entry.get("value_id"),
                normalized_text,
            )
        )
    normalized_items.sort(key=lambda item: item[0])
    return tuple(normalized_items)
