# src/auth/jwt_handler.py

import os
import time
from datetime import datetime, timedelta, timezone
from jose import jwt, JWTError
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

# Get JWT settings from environment variables
JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY")
JWT_ALGORITHM = os.getenv("JWT_ALGORITHM")
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", 14400))

if not JWT_SECRET_KEY or not JWT_ALGORITHM:
    raise ValueError("JWT_SECRET_KEY and JWT_ALGORITHM environment variables must be set")

def create_access_token(data: dict) -> str:
    """
    Creates a JWT access token.
    
    Args:
        data (dict): The data to be encoded into the token (e.g., user_id, is_admin).
    
    Returns:
        str: The encoded JWT token.
    """
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, JWT_SECRET_KEY, algorithm=JWT_ALGORITHM)
    return encoded_jwt

def decode_access_token(token: str) -> dict:
    """
    Decodes a JWT access token and returns its payload.
    
    Args:
        token (str): The JWT token to decode.
    
    Returns:
        dict: The decoded payload.
    
    Raises:
        JWTError: If the token is invalid or expired.
    """
    try:
        payload = jwt.decode(token, JWT_SECRET_KEY, algorithms=[JWT_ALGORITHM])
        return payload
    except JWTError as e:
        raise JWTError(f"Could not validate credentials: {e}")

