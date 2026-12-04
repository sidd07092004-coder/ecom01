# src/dependencies.py

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from .database import get_db
from .auth.jwt_handler import decode_access_token
from .models.revoked_token import RevokedToken
from .models.user import User
from .schemas.user import TokenData

# Use HTTPBearer for dependency injection
# This will handle the "Authorization: Bearer <token>" header
bearer_scheme = HTTPBearer()


async def get_current_user(
    token_creds: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
):
    """
    Dependency to get the current authenticated user from the JWT token.
    Validates signature, expiration, required jti claim, revocation status,
    and database user existence.
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )

    try:
        payload = decode_access_token(token_creds.credentials)
        email: str = payload.get("email")
        jti = payload.get("jti")
        is_admin: bool = payload.get("is_admin", False)
        if not email or not isinstance(jti, str) or not jti.strip():
            raise credentials_exception
        token_data = TokenData(email=email, is_admin=is_admin)
    except Exception:
        raise credentials_exception

    # Reject any token whose jti has been revoked
    revoked_query = select(RevokedToken.jti).where(RevokedToken.jti == jti)
    revoked_result = await db.execute(revoked_query)
    if revoked_result.scalar_one_or_none() is not None:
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
    """
    if not current_user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to access this resource",
        )
    return current_user
