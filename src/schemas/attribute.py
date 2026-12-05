"""Pydantic v2 schemas for dynamic product attributes, mappings, and cart/order selections."""

from datetime import datetime
from enum import Enum
from typing import Annotated, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class AttributeType(str, Enum):
    """Supported dynamic attribute behavior types."""

    DROPDOWN = "DROPDOWN"
    TEXTBOX = "TEXTBOX"
    DISPLAY_ONLY = "DISPLAY_ONLY"


def normalize_attribute_text(value: str, field_label: str) -> str:
    """Trim leading/trailing whitespace and collapse internal spacing, rejecting blank text."""
    normalized = " ".join(value.split())
    if not normalized:
        raise ValueError(f"{field_label} must not be empty.")
    return normalized


class AttributeMasterCreate(BaseModel):
    """Admin payload for creating a reusable attribute definition."""

    attribute_name: str = Field(
        ...,
        description="Attribute name (normalized and unique case-insensitively)",
        examples=["Color"],
    )
    type: AttributeType = Field(
        ...,
        description="Attribute type: DROPDOWN, TEXTBOX, or DISPLAY_ONLY",
        examples=["DROPDOWN"],
    )
    is_active: bool = Field(
        default=True,
        description="Whether this attribute is active (defaults to true)",
    )

    @field_validator("attribute_name")
    @classmethod
    def _validate_attribute_name(cls, value: str) -> str:
        return normalize_attribute_text(value, "attribute_name")


class AttributeMasterUpdate(BaseModel):
    """Admin payload for partially updating an attribute definition."""

    attribute_name: Optional[str] = Field(
        default=None,
        description="Updated attribute name",
    )
    type: Optional[AttributeType] = Field(
        default=None,
        description="Updated attribute type (blocked if existing values/mappings would become invalid)",
    )
    is_active: Optional[bool] = Field(
        default=None,
        description="Activate or deactivate this attribute",
    )

    @field_validator("attribute_name")
    @classmethod
    def _validate_attribute_name(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        return normalize_attribute_text(value, "attribute_name")


class AttributeValueCreate(BaseModel):
    """Admin payload for creating a predefined option/specification value for an attribute."""

    value: str = Field(
        ...,
        description="Option or specification value (unique per attribute, case-insensitive)",
        examples=["Red"],
    )
    is_active: bool = Field(
        default=True,
        description="Whether this attribute value is active (defaults to true)",
    )

    @field_validator("value")
    @classmethod
    def _validate_value(cls, value: str) -> str:
        return normalize_attribute_text(value, "value")


class AttributeValueUpdate(BaseModel):
    """Admin payload for partially updating an attribute value."""

    value: Optional[str] = Field(
        default=None,
        description="Updated option value",
    )
    is_active: Optional[bool] = Field(
        default=None,
        description="Activate or deactivate this attribute value",
    )

    @field_validator("value")
    @classmethod
    def _validate_value(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        return normalize_attribute_text(value, "value")


class AttributeValueResponse(BaseModel):
    """Response schema for an attribute_master_values record."""

    id: int
    attribute_master_id: int
    value: str
    is_active: bool
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class AttributeMasterResponse(BaseModel):
    """Response schema for an attribute_master record."""

    id: int
    attribute_name: str
    type: AttributeType
    is_active: bool
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class AttributeMasterDetailResponse(AttributeMasterResponse):
    """Detailed attribute response including all predefined values (active and inactive)."""

    values: List[AttributeValueResponse] = Field(default_factory=list)

    model_config = ConfigDict(from_attributes=True)


class ProductAttributeMappingCreate(BaseModel):
    """Admin payload for mapping an attribute (and optional value) to a product."""

    attribute_master_id: int = Field(
        ...,
        gt=0,
        description="Existing active attribute_master ID",
    )
    value_id: Optional[int] = Field(
        default=None,
        gt=0,
        description="Predefined attribute value ID (required for DROPDOWN/DISPLAY_ONLY; must be null for TEXTBOX)",
    )


class ProductAttributeMappingUpdate(BaseModel):
    """Admin payload for updating an existing product attribute mapping."""

    attribute_master_id: Optional[int] = Field(
        default=None,
        gt=0,
        description="Replacement attribute_master ID",
    )
    value_id: Optional[int] = Field(
        default=None,
        gt=0,
        description="Replacement value_id (null for TEXTBOX)",
    )


class ProductAttributeMappingResponse(BaseModel):
    """Detailed admin response for a product_attribute_values mapping."""

    id: int
    product_id: int
    attribute_master_id: int
    attribute_name: str
    type: AttributeType
    attribute_is_active: bool
    value_id: Optional[int] = None
    value: Optional[str] = None
    value_is_active: Optional[bool] = None
    attribute: AttributeMasterResponse
    attribute_value: Optional[AttributeValueResponse] = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class PublicProductAttributeValueResponse(BaseModel):
    """Publicly exposed active value option for a product attribute."""

    value_id: int
    value: str


class PublicProductAttributeResponse(BaseModel):
    """Publicly exposed active product attribute with active mapped values."""

    attribute_id: int
    attribute_name: str
    type: AttributeType
    values: List[PublicProductAttributeValueResponse] = Field(default_factory=list)


class CartAttributeSelectionCreate(BaseModel):
    """Customer attribute selection submitted when adding a product to the cart."""

    attribute_id: int = Field(..., gt=0, description="ID of the product attribute")
    value_id: Optional[int] = Field(
        default=None,
        gt=0,
        description="Selected option value_id (required for DROPDOWN attributes)",
    )
    text_value: Optional[str] = Field(
        default=None,
        description="Customer-entered text (required for TEXTBOX attributes, 1-500 chars)",
    )

    @model_validator(mode="after")
    def _validate_selection_shape(self) -> "CartAttributeSelectionCreate":
        if self.value_id is None and self.text_value is None:
            raise ValueError(
                "Either value_id (for DROPDOWN) or text_value (for TEXTBOX) must be provided."
            )
        if self.value_id is not None and self.text_value is not None:
            raise ValueError("Provide either value_id or text_value, not both.")
        if self.text_value is not None:
            trimmed = self.text_value.strip()
            if not trimmed:
                raise ValueError("text_value must not be empty.")
            if len(trimmed) > 500:
                raise ValueError("text_value must not exceed 500 characters.")
            self.text_value = trimmed
        return self


class SelectedDropdownAttributeSnapshot(BaseModel):
    """Stored snapshot of a customer-selected DROPDOWN attribute."""

    attribute_id: int
    attribute_name: str
    type: Literal["DROPDOWN"] = "DROPDOWN"
    value_id: int
    value: str


class SelectedTextboxAttributeSnapshot(BaseModel):
    """Stored snapshot of a customer-entered TEXTBOX attribute."""

    attribute_id: int
    attribute_name: str
    type: Literal["TEXTBOX"] = "TEXTBOX"
    text_value: str


SelectedAttributeSnapshot = Annotated[
    Union[SelectedDropdownAttributeSnapshot, SelectedTextboxAttributeSnapshot],
    Field(discriminator="type"),
]
