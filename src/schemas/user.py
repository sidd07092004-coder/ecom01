# src/schemas/user.py

from pydantic import BaseModel, ConfigDict, EmailStr
from datetime import datetime
from typing import Optional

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



class UserUpdateAddress(BaseModel):
        """
        Pydantic schema for updating a user's address.
        """
        Address: Optional[str] 
        City: Optional[str]
        State: Optional[str]
        Zip: Optional[str]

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
    Pydantic schema for returning the authenticated user's safe profile.
    """
    id: int
    email: EmailStr
    Name: str
    Phone_Number: Optional[str] = None
    is_admin: bool = False
    created_at: Optional[datetime] = None
    Address: Optional[str] = None
    City: Optional[str] = None
    State: Optional[str] = None
    Zip: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)
