# src/schemas/user.py

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator
from datetime import datetime
from typing import Optional, Union

class UserCreate(BaseModel):
    """
    Pydantic schema for creating a new user.
    """
    email: EmailStr
    password: str
    Name: str
    Phone_Number: str
    Address: Optional[str] = None
    City: Optional[str] = None
    State: Optional[str] = None
    Zip: Optional[str] = None

class UserLogin(BaseModel):
    """
    Pydantic schema for creating a new user.
    """
    email: EmailStr
    password: str

class UserInDB(BaseModel):
    """
    Pydantic schema for a safe user response matching User database nullability.
    Never exposes hashed_password, password, or session token fields.
    """
    id: int
    email: EmailStr
    is_admin: bool = False
    created_at: Optional[datetime] = None
    Name: str
    Phone_Number: Optional[str] = None
    Address: Optional[str] = None
    City: Optional[str] = None
    State: Optional[str] = None
    Zip: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)

    @field_validator("is_admin", mode="before")
    @classmethod
    def _coerce_null_is_admin(cls, value: Optional[bool]) -> bool:
        return False if value is None else bool(value)

class UserUpdateAdmin(BaseModel):
    """
    Pydantic schema for updating a user's admin status.
    """
    is_admin: bool

class Token(BaseModel):
    """
    Pydantic schema for the JWT token response.
    """
    access_token: str
    token_type: str
    email: str
    is_admin: bool = False

class TokenData(BaseModel):
    """
    Pydantic schema for the data contained in the JWT token.
    """
    email: Optional[str] = None
    is_admin: Optional[bool] = False



class UserAddressInput(BaseModel):
    """Nested address input payload for partially or fully updating a user's address."""
    line1: Optional[str] = Field(default=None, description="Street address line 1")
    city: Optional[str] = Field(default=None, description="City name")
    state: Optional[str] = Field(default=None, description="State or region")
    zip: Optional[str] = Field(default=None, description="Postal / ZIP code")

    model_config = ConfigDict(
        json_schema_extra={
            "example": {"city": "Delhi"}
        }
    )


class UserAddressResponse(BaseModel):
    """Pydantic schema representing a user's structured address object."""
    line1: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    zip: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class UserUpdateAddress(BaseModel):
    """
    Pydantic schema for partially or fully updating a user's address.
    Preferred format uses the nested `Address` object (`{"Address": {"city": "Delhi"}}`).
    Legacy flat fields (`Address`, `City`, `State`, `Zip`) remain supported for backward compatibility.
    Do not mix nested and flat formats in the same request.
    """
    Address: Optional[Union[UserAddressInput, str]] = Field(
        default=None,
        description="Preferred nested address object (`{line1, city, state, zip}`), or legacy flat street string",
    )
    City: Optional[str] = Field(
        default=None,
        description="Legacy flat city field (do not mix with nested Address)",
    )
    State: Optional[str] = Field(
        default=None,
        description="Legacy flat state field (do not mix with nested Address)",
    )
    Zip: Optional[str] = Field(
        default=None,
        description="Legacy flat postal code field (do not mix with nested Address)",
    )

    model_config = ConfigDict(
        json_schema_extra={
            "example": {"Address": {"city": "Delhi"}}
        }
    )

    @model_validator(mode="after")
    def _validate_no_mixed_address_formats(self) -> "UserUpdateAddress":
        if isinstance(self.Address, UserAddressInput) and any(
            field in self.model_fields_set for field in ("City", "State", "Zip")
        ):
            raise ValueError(
                "Do not mix nested Address object with top-level City, State, or Zip fields."
            )
        return self


class UserUpdate(BaseModel):
    """
    Pydantic schema for partially updating a user's profile details.
    Only supplied fields are modified; omitted fields retain existing database values.
    """
    Name: Optional[str] = Field(
        default=None,
        description="Updated full name (cannot be null or blank when supplied)",
    )
    email: Optional[EmailStr] = Field(
        default=None,
        description="Updated email address (cannot be null when supplied; changing email requires re-login)",
    )
    Phone_Number: Optional[str] = Field(
        default=None,
        description="Updated unique phone number (send null to clear this nullable field)",
    )

    model_config = ConfigDict(
        json_schema_extra={
            "example": {"Name": "New Name"}
        }
    )

    @field_validator("Name")
    @classmethod
    def _validate_name(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            raise ValueError("Name must not be null.")
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("Name must not be empty.")
        return trimmed

    @field_validator("email")
    @classmethod
    def _validate_email(cls, value: Optional[EmailStr]) -> Optional[EmailStr]:
        if value is None:
            raise ValueError("email must not be null.")
        return value

    @field_validator("Phone_Number")
    @classmethod
    def _validate_phone_number(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("Phone_Number must not be blank; send null to clear it.")
        return trimmed


class UserUpdatePassword(BaseModel):
    old_password: str
    new_password: str


class UserProfileMeResponse(BaseModel):
    """
    Pydantic schema for returning the authenticated user's safe profile
    with a nested Address object mapped from User database columns.
    """
    id: int
    email: EmailStr
    Name: str
    Phone_Number: Optional[str] = None
    is_admin: bool = False
    created_at: Optional[datetime] = None
    Address: UserAddressResponse

    model_config = ConfigDict(from_attributes=True)