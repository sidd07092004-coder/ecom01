# src/dependencies.py

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from .database import get_db
from .auth.jwt_handler import decode_access_token
from .models.user import User
from .schemas.user import TokenData

# Use HTTPBearer for dependency injection
# This will handle the "Authorization: Bearer <token>" header
bearer_scheme = HTTPBearer()

async def get_current_user(token_creds: HTTPAuthorizationCredentials = Depends(bearer_scheme), db: AsyncSession = Depends(get_db)):
    """
    Dependency to get the current authenticated user from the JWT token.
    
    Args:
        token_creds (HTTPAuthorizationCredentials): The credentials object from the Authorization header.
        db (AsyncSession): The database session dependency.
    
    Returns:
        User: The User object from the database.
    
    Raises:
        HTTPException: If the token is invalid or the user is not found.
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    
    try:
        # The actual token string is in token_creds.credentials
        payload = decode_access_token(token_creds.credentials)
        email: str = payload.get("email")
        is_admin: bool = payload.get("is_admin", False)
        if email is None:
            raise credentials_exception
        token_data = TokenData(email=email, is_admin=is_admin)
    except Exception as e:
        raise credentials_exception
    
    # Query the database for the user
    user_query = select(User).where(User.email == token_data.email)
    result = await db.execute(user_query)
    user = result.scalars().first()
    
    if user is None:
        raise credentials_exception
        
    return user

async def get_admin_user(current_user: User = Depends(get_current_user)):
    """
    Dependency to get the current authenticated user, and check if they are an admin.
    
    Args:
        current_user (User): The authenticated User object.
    
    Raises:
        HTTPException: If the user is not an admin.
    """
    if not current_user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to access this resource"
        )
    return current_user
