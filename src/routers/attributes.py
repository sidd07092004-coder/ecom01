"""Admin CRUD endpoints for dynamic product attributes, predefined values, and product mappings."""

from typing import List, Optional

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db
from ..dependencies import get_admin_user
from ..models.user import User
from ..schemas.attribute import (
    AttributeMasterCreate,
    AttributeMasterDetailResponse,
    AttributeMasterResponse,
    AttributeMasterUpdate,
    AttributeType,
    AttributeValueCreate,
    AttributeValueResponse,
    AttributeValueUpdate,
    ProductAttributeMappingCreate,
    ProductAttributeMappingResponse,
    ProductAttributeMappingUpdate,
)
from ..services import attribute_service

router = APIRouter(prefix="/admin", tags=["Admin Attributes"])

_COMMON_ADMIN_RESPONSES = {
    401: {"description": "Authentication credentials were missing, invalid, or revoked"},
    403: {"description": "Admin privileges are required"},
}


@router.post(
    "/attributes",
    response_model=AttributeMasterResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a reusable product attribute",
    responses={
        **_COMMON_ADMIN_RESPONSES,
        409: {"description": "An attribute with the same name already exists"},
        422: {"description": "Validation error (empty name or unsupported type)"},
    },
)
async def create_attribute(
    payload: AttributeMasterCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """Create a new attribute definition (DROPDOWN, TEXTBOX, or DISPLAY_ONLY)."""
    return await attribute_service.create_attribute_master(db, payload)


@router.get(
    "/attributes",
    response_model=List[AttributeMasterResponse],
    summary="List all product attributes",
    responses={**_COMMON_ADMIN_RESPONSES},
)
async def list_attributes(
    is_active: Optional[bool] = Query(
        default=None,
        description="Optional filter by active status; omit to list both active and inactive attributes",
    ),
    type: Optional[AttributeType] = Query(
        default=None,
        description="Optional filter by attribute type",
    ),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """List attribute definitions, optionally filtered by active status and/or type."""
    return await attribute_service.list_attribute_masters(
        db,
        is_active=is_active,
        attr_type=type,
    )


@router.get(
    "/attributes/{attribute_id}",
    response_model=AttributeMasterDetailResponse,
    summary="Get attribute details with its values",
    responses={
        **_COMMON_ADMIN_RESPONSES,
        404: {"description": "Attribute not found"},
    },
)
async def get_attribute(
    attribute_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """Retrieve a single attribute definition along with all its active and inactive values."""
    return await attribute_service.get_attribute_master(
        db, attribute_id, with_values=True
    )


@router.patch(
    "/attributes/{attribute_id}",
    response_model=AttributeMasterResponse,
    summary="Update an attribute definition or active status",
    responses={
        **_COMMON_ADMIN_RESPONSES,
        400: {"description": "Empty update or incompatible attribute type change"},
        404: {"description": "Attribute not found"},
        409: {"description": "Another attribute with the same name already exists"},
    },
)
async def update_attribute(
    attribute_id: int,
    payload: AttributeMasterUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """Update attribute name, type (when safe), or active status."""
    return await attribute_service.update_attribute_master(db, attribute_id, payload)


@router.delete(
    "/attributes/{attribute_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Hard delete an attribute and cascade remove its values and mappings",
    responses={
        **_COMMON_ADMIN_RESPONSES,
        404: {"description": "Attribute not found"},
    },
)
async def delete_attribute(
    attribute_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """Permanently delete an attribute along with its predefined values and product mappings."""
    await attribute_service.delete_attribute_master(db, attribute_id)


@router.post(
    "/attributes/{attribute_id}/values",
    response_model=AttributeValueResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a predefined value for an attribute",
    responses={
        **_COMMON_ADMIN_RESPONSES,
        400: {"description": "Predefined values cannot be created for TEXTBOX attributes"},
        404: {"description": "Parent attribute not found"},
        409: {"description": "Duplicate value for this attribute"},
    },
)
async def create_attribute_value(
    attribute_id: int,
    payload: AttributeValueCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """Add a new predefined value to a DROPDOWN or DISPLAY_ONLY attribute."""
    return await attribute_service.create_attribute_value(db, attribute_id, payload)


@router.get(
    "/attributes/{attribute_id}/values",
    response_model=List[AttributeValueResponse],
    summary="List all predefined values for an attribute",
    responses={
        **_COMMON_ADMIN_RESPONSES,
        404: {"description": "Parent attribute not found"},
    },
)
async def list_attribute_values(
    attribute_id: int,
    is_active: Optional[bool] = Query(
        default=None,
        description="Optional filter by active status; omit to list both active and inactive values",
    ),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """List predefined values belonging to an attribute."""
    return await attribute_service.list_attribute_values(
        db, attribute_id, is_active=is_active
    )


@router.get(
    "/attribute-values/{value_id}",
    response_model=AttributeValueResponse,
    summary="Retrieve a single attribute value by ID",
    responses={
        **_COMMON_ADMIN_RESPONSES,
        404: {"description": "Attribute value not found"},
    },
)
async def get_attribute_value(
    value_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """Fetch a single predefined attribute value record."""
    return await attribute_service.get_attribute_value(db, value_id)


@router.patch(
    "/attribute-values/{value_id}",
    response_model=AttributeValueResponse,
    summary="Update or activate/deactivate an attribute value",
    responses={
        **_COMMON_ADMIN_RESPONSES,
        400: {"description": "Empty or null update fields"},
        404: {"description": "Attribute value not found"},
        409: {"description": "Duplicate value under the same attribute"},
    },
)
async def update_attribute_value(
    value_id: int,
    payload: AttributeValueUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """Update an attribute value's text or active status without physical deletion."""
    return await attribute_service.update_attribute_value(db, value_id, payload)


@router.delete(
    "/attribute-values/{value_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Hard delete an attribute value and cascade remove mappings",
    responses={
        **_COMMON_ADMIN_RESPONSES,
        404: {"description": "Attribute value not found"},
    },
)
async def delete_attribute_value(
    value_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """Permanently delete an attribute value and remove product mappings referencing it."""
    await attribute_service.delete_attribute_value(db, value_id)


@router.post(
    "/products/{product_id}/attributes",
    response_model=ProductAttributeMappingResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Assign an attribute and optional value to a product",
    responses={
        **_COMMON_ADMIN_RESPONSES,
        400: {"description": "Invalid attribute/value combination or inactive attribute"},
        404: {"description": "Product, attribute, or attribute value not found"},
        409: {"description": "Duplicate product attribute mapping"},
    },
)
async def assign_product_attribute(
    product_id: int,
    payload: ProductAttributeMappingCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """Create a mapping between a product (items.id), an active attribute, and an optional value."""
    return await attribute_service.create_product_attribute_mapping(
        db, product_id, payload
    )


@router.get(
    "/products/{product_id}/attributes",
    response_model=List[ProductAttributeMappingResponse],
    summary="List all attribute mappings for a product",
    responses={
        **_COMMON_ADMIN_RESPONSES,
        404: {"description": "Product not found"},
    },
)
async def get_product_attributes(
    product_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """Retrieve all active and inactive attribute mappings assigned to a product."""
    return await attribute_service.list_product_attribute_mappings(db, product_id)


@router.patch(
    "/product-attribute-values/{mapping_id}",
    response_model=ProductAttributeMappingResponse,
    summary="Update a product attribute mapping",
    responses={
        **_COMMON_ADMIN_RESPONSES,
        400: {"description": "Invalid attribute/value combination or inactive attribute"},
        404: {"description": "Mapping, attribute, or attribute value not found"},
        409: {"description": "Duplicate product attribute mapping"},
    },
)
async def update_product_attribute_mapping(
    mapping_id: int,
    payload: ProductAttributeMappingUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """Update the attribute and/or value referenced by a product attribute mapping."""
    return await attribute_service.update_product_attribute_mapping(
        db, mapping_id, payload
    )


@router.delete(
    "/product-attribute-values/{mapping_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove an attribute mapping from a product",
    responses={
        **_COMMON_ADMIN_RESPONSES,
        404: {"description": "Product attribute mapping not found"},
    },
)
async def delete_product_attribute_mapping(
    mapping_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    """Delete a product-attribute-value mapping by its mapping ID."""
    await attribute_service.delete_product_attribute_mapping(db, mapping_id)
