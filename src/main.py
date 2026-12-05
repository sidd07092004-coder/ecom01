# src/main.py

import os

from dotenv import load_dotenv

load_dotenv()

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .database import check_database_connection
from .dependencies import get_current_user
from .routers import admin, attributes, auth, cart, items, orders, public
from .services.media_storage import ensure_media_directories, get_media_root


class MediaStaticFiles(StaticFiles):
    """Read-only static file handler anchored dynamically to the configured MEDIA_ROOT."""

    def __init__(self) -> None:
        super().__init__(directory=None, check_dir=False, follow_symlink=False)

    async def check_config(self) -> None:
        ensure_media_directories()

    def lookup_path(self, path: str) -> tuple[str, os.stat_result | None]:
        media_dir = os.path.realpath(str(get_media_root()))
        joined_path = os.path.join(media_dir, path)
        full_path = os.path.realpath(joined_path)
        if os.path.commonpath([full_path, media_dir]) != media_dir:
            return "", None
        try:
            return full_path, os.stat(full_path)
        except (FileNotFoundError, NotADirectoryError):
            return "", None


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

# Mount public read-only media directory
app.mount("/media", MediaStaticFiles(), name="media")

# Include the API routers
app.include_router(auth.router)
app.include_router(items.router)
app.include_router(public.router)
app.include_router(cart.router, dependencies=[Depends(get_current_user)])
app.include_router(orders.router, dependencies=[Depends(get_current_user)])
app.include_router(admin.router)
app.include_router(attributes.router)


@app.on_event("startup")
async def on_startup():
    ensure_media_directories()
    await check_database_connection()
    print(
        "Swagger UI available at http://0.0.0.0:4001/docs (host: http://127.0.0.1:5004/docs)",
        flush=True,
    )
