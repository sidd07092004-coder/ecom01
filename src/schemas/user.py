# src/schemas/user.py

from pydantic import BaseModel, ConfigDict, EmailStr, model_validator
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
    Pydantic schema for a user object as it would appear in the database.
    """
    id: int
    email: EmailStr
    is_admin: bool = False
    created_at: datetime
    Name: str
    Phone_Number: str
    Address: Optional[str] = None
    City: Optional[str] = None
    State: Optional[str] = None
    Zip: Optional[str] = None

    class Config:
        from_attributes = True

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
    """Nested address input payload for updating a user's address."""
    line1: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    zip: Optional[str] = None


class UserAddressResponse(BaseModel):
    """Pydantic schema representing a user's structured address object."""
    line1: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    zip: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class UserUpdateAddress(BaseModel):
    """
    Pydantic schema for updating a user's address.
    Supports both the preferred nested Address object and legacy flat fields.
    """
    Address: Optional[Union[UserAddressInput, str]] = None
    City: Optional[str] = None
    State: Optional[str] = None
    Zip: Optional[str] = None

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
    Pydantic schema for updating a user's details.
    """
    Name: Optional[str]
    email: Optional[EmailStr]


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