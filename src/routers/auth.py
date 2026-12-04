from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from ..database import get_db
from ..dependencies import bearer_scheme, get_current_user
from ..models.revoked_token import RevokedToken
from ..models.user import User
from ..schemas.user import (
    Token,
    UserAddressInput,
    UserAddressResponse,
    UserCreate,
    UserInDB,
    UserLogin,
    UserProfileMeResponse,
    UserUpdate,
    UserUpdateAddress,
)
from ..auth.hashing import hash_password, verify_password
from ..auth.jwt_handler import (
    create_access_token,
    decode_access_token,
    get_token_expiration,
)

REVOKED_TOKEN_CLEANUP_BATCH_SIZE = 500


async def cleanup_expired_revoked_tokens(
    db: AsyncSession,
    *,
    limit: int = REVOKED_TOKEN_CLEANUP_BATCH_SIZE,
    now: datetime | None = None,
) -> int:
    """Safely delete up to `limit` expired revocation records without touching active tokens."""
    cutoff = now or datetime.now(timezone.utc)
    expired_jtis_subquery = (
        select(RevokedToken.jti)
        .where(RevokedToken.expires_at <= cutoff)
        .order_by(RevokedToken.expires_at.asc())
        .limit(limit)
    )
    result = await db.execute(
        delete(RevokedToken).where(RevokedToken.jti.in_(expired_jtis_subquery))
    )
    return int(result.rowcount or 0)

router = APIRouter(prefix="/auth", tags=["Auth"])


@router.post("/signup", status_code=status.HTTP_201_CREATED)
async def signup(user: UserCreate, db: AsyncSession = Depends(get_db)):
    """
    Registers a new user.
    """
    # Check if a user with the same email already exists
    user_query = select(User).where(User.email == user.email)
    result = await db.execute(user_query)
    existing_user = result.scalars().first()

    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email is already registered"
        )

    # ✅ Phone number check kept ONLY in signup
    phone_query = select(User).where(User.Phone_Number == user.Phone_Number)
    phone_result = await db.execute(phone_query)
    existing_user_by_phone = phone_result.scalars().first()

    if existing_user_by_phone:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Phone number already registered"
        )

    # Hash the password and create the new user
    hashed_password = hash_password(user.password)
    new_user = User(
        email=user.email,
        hashed_password=hashed_password,
        Name=user.Name,
        Phone_Number=user.Phone_Number,
        Address=user.Address,
        City=user.City,
        State=user.State,
        Zip=user.Zip
    )

    db.add(new_user)
    await db.commit()
    await db.refresh(new_user)

    return {"message": "User created successfully"}


@router.post("/login", response_model=Token)
async def login(user_credentials: UserLogin, db: AsyncSession = Depends(get_db)):
    """
    Authenticates a user with email and password and returns a JWT access token.
    """
    user_query = select(User).where(User.email == user_credentials.email)
    result = await db.execute(user_query)
    user = result.scalars().first()

    if not user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Incorrect email or password"
        )

    if not verify_password(user_credentials.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Incorrect email or password"
        )

    # Create the access token
    access_token = create_access_token(data={"email": user.email, "is_admin": user.is_admin})

    return {
        "access_token": access_token,
        "token_type": "bearer",
        "email": user.email,
        "is_admin": user.is_admin
    }


@router.post("/logout")
async def logout(
    token_creds: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Revokes the current JWT access token in the database so it cannot be reused.
    """
    try:
        payload = decode_access_token(token_creds.credentials)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    jti = payload.get("jti")
    if not isinstance(jti, str) or not jti.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )

    expires_at = get_token_expiration(payload)

    try:
        await cleanup_expired_revoked_tokens(db)
        db.add(
            RevokedToken(
                jti=jti,
                user_id=current_user.id,
                expires_at=expires_at,
            )
        )
        await db.commit()
    except IntegrityError:
        await db.rollback()
    except SQLAlchemyError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to revoke session token",
        ) from exc

    print(f"User '{current_user.email}' logged out (token revoked).")
    return {"message": "Logged out successfully. Please discard your token."}


@router.get(
    "/profile/me",
    response_model=UserProfileMeResponse,
    status_code=status.HTTP_200_OK,
    summary="Get authenticated user profile",
)
async def get_my_profile(current_user: User = Depends(get_current_user)):
    """
    Retrieves the complete safe profile for the currently authenticated user,
    mapping existing User address columns into a nested Address object.
    """
    return UserProfileMeResponse(
        id=current_user.id,
        email=current_user.email,
        Name=current_user.Name,
        Phone_Number=current_user.Phone_Number,
        is_admin=bool(current_user.is_admin),
        created_at=current_user.created_at,
        Address=UserAddressResponse(
            line1=current_user.Address,
            city=current_user.City,
            state=current_user.State,
            zip=current_user.Zip,
        ),
    )


@router.get("/address")
async def get_address(current_user: User = Depends(get_current_user)):
    """
    Retrieves the flat address details for the authenticated user (legacy format).
    """
    return {
        "Address": current_user.Address,
        "City": current_user.City,
        "State": current_user.State,
        "Zip": current_user.Zip
    }


@router.patch("/address")
async def update_address(
    user_update: UserUpdateAddress,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Updates the address details for the authenticated user.
    Accepts either a nested Address object (`{"Address": {"line1", "city", "state", "zip"}}`)
    or legacy flat fields (`{"Address", "City", "State", "Zip"}`).
    """
    if isinstance(user_update.Address, UserAddressInput):
        nested = user_update.Address
        if not nested.model_fields_set:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No address fields provided to update.",
            )
        if "line1" in nested.model_fields_set:
            current_user.Address = nested.line1
        if "city" in nested.model_fields_set:
            current_user.City = nested.city
        if "state" in nested.model_fields_set:
            current_user.State = nested.state
        if "zip" in nested.model_fields_set:
            current_user.Zip = nested.zip
    else:
        if not user_update.model_fields_set:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No address fields provided to update.",
            )
        if "Address" in user_update.model_fields_set:
            current_user.Address = user_update.Address
        if "City" in user_update.model_fields_set:
            current_user.City = user_update.City
        if "State" in user_update.model_fields_set:
            current_user.State = user_update.State
        if "Zip" in user_update.model_fields_set:
            current_user.Zip = user_update.Zip

    await db.commit()
    await db.refresh(current_user)

    return {
        "message": "Address updated successfully",
        "Address": current_user.Address,
        "City": current_user.City,
        "State": current_user.State,
        "Zip": current_user.Zip,
    }


# ===============================================================
# ✅ UPDATED: Split profile update into two endpoints
# ===============================================================

@router.patch("/profile/details", status_code=status.HTTP_200_OK)
async def update_profile_details(
    user_update: UserUpdate,  # should contain only Name and Email
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Updates Name and Email only.
    """
    update_data = user_update.model_dump(exclude_unset=True)

    if not update_data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No fields provided to update."
        )

    # ✅ Email uniqueness check
    if "email" in update_data and update_data["email"] != current_user.email:
        existing_email_query = select(User).where(User.email == update_data["email"])
        existing_user_with_email = (await db.execute(existing_email_query)).scalars().first()
        if existing_user_with_email:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This email is already in use."
            )
        current_user.email = update_data["email"]

    if "Name" in update_data:
        current_user.Name = update_data["Name"]

    await db.commit()
    await db.refresh(current_user)

    return {
        "message": "Profile details updated successfully",
        "Name": current_user.Name,
        "email": current_user.email,
    }


from ..schemas.user import UserUpdatePassword  # ✅ import new schema

from ..schemas.user import UserUpdatePassword  # ✅ updated import

@router.patch("/profile/password", status_code=status.HTTP_200_OK)
async def update_profile_password(
    password_update: UserUpdatePassword,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Updates only the password.
    Requires old_password and new_password.
    """
    # ✅ verify old password
    if not verify_password(password_update.old_password, current_user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Old password is incorrect."
        )

    # ✅ hash and store new password
    current_user.hashed_password = hash_password(password_update.new_password)

    await db.commit()
    await db.refresh(current_user)

    return {"message": "Password updated successfully"}
