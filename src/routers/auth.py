from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from ..database import get_db
from ..dependencies import get_current_user
from ..models.user import User
from ..schemas.user import UserCreate, UserInDB, Token, UserLogin, UserProfileMeResponse, UserUpdate, UserUpdateAddress
from ..auth.hashing import hash_password, verify_password
from ..auth.jwt_handler import create_access_token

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
async def logout(current_user: User = Depends(get_current_user)):
    print(f"User '{current_user.email}' logged out (client-side token discard).")
    return {"message": "Logged out successfully. Please discard your token."}


@router.get(
    "/profile/me",
    response_model=UserProfileMeResponse,
    status_code=status.HTTP_200_OK,
    summary="Get authenticated user profile",
)
async def get_my_profile(current_user: User = Depends(get_current_user)):
    """
    Retrieves the complete safe profile for the currently authenticated user.
    """
    return UserProfileMeResponse.model_validate(current_user)


@router.get("/address")
async def get_address(current_user: User = Depends(get_current_user)):
    """
    Retrieves the address details for the authenticated user.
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
    """
    current_user.Address = user_update.Address
    current_user.City = user_update.City
    current_user.State = user_update.State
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
