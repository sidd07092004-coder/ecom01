# src/main.py

import os

from dotenv import load_dotenv

load_dotenv()

from fastapi import FastAPI, Depends
from .database import check_database_connection, get_db
from .routers import auth, items, cart, orders, admin
from .dependencies import get_current_user
from fastapi.middleware.cors import CORSMiddleware

# FastAPI application instance
app = FastAPI(
    title="E-commerce API",
    description="A FastAPI backend for an e-commerce website.",
    version="1.0.0",
)

def parse_cors_origins(value: str | None) -> list[str]:
    """Parse comma-separated CORS origins from the environment."""
    origins = [origin.strip() for origin in (value or "").split(",") if origin.strip()]
    return origins or ["http://localhost:3000"]


origins = parse_cors_origins(os.getenv("CORS_ORIGINS"))

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,  # Make sure this is specific if allow_credentials is True
    allow_credentials=True,  # Set to True if your frontend sends auth headers/cookies
    allow_methods=["*"],  # Allow all common methods, including OPTIONS
    allow_headers=["*"],  # Allow all headers your frontend might send
)

# Include the API routers
app.include_router(auth.router)
app.include_router(items.router)
app.include_router(cart.router, dependencies=[Depends(get_current_user)])
app.include_router(orders.router, dependencies=[Depends(get_current_user)])
app.include_router(admin.router)


@app.on_event("startup")
async def on_startup():
    await check_database_connection()
    print(
        "Swagger UI available at http://0.0.0.0:4001/docs "
        "(host: http://127.0.0.1:5004/docs)",
        flush=True,
    )
