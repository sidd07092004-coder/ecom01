# src/main.py

import os
from typing import Any

from dotenv import load_dotenv

load_dotenv()

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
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


def _unwrap_nullable_anyof(prop_schema: dict[str, Any]) -> None:
    """
    Collapse Pydantic v2 `anyOf: [{type: ...}, {type: "null"}]` on multipart/form-data fields
    so Swagger UI displays native binary file selectors and scalar form controls.
    """
    any_of = prop_schema.get("anyOf")
    if not isinstance(any_of, list) or len(any_of) != 2:
        return
    non_null_branches = [
        branch
        for branch in any_of
        if isinstance(branch, dict) and branch.get("type") != "null"
    ]
    null_branches = [
        branch
        for branch in any_of
        if isinstance(branch, dict) and branch.get("type") == "null"
    ]
    if len(non_null_branches) == 1 and len(null_branches) == 1:
        prop_schema.pop("anyOf", None)
        for key, value in non_null_branches[0].items():
            prop_schema.setdefault(key, value)


def _normalize_multipart_openapi_schemas(openapi_schema: dict[str, Any]) -> None:
    """
    Ensure optional `multipart/form-data` UploadFile and Form fields emit flat OpenAPI schemas
    (`$ref` instead of `allOf`, and `type: string` + `format: binary` instead of `anyOf`)
    so Swagger UI renders Choose File controls reliably.
    """
    components = openapi_schema.get("components", {}).get("schemas", {})
    for path_item in openapi_schema.get("paths", {}).values():
        if not isinstance(path_item, dict):
            continue
        for operation in path_item.values():
            if not isinstance(operation, dict):
                continue
            multipart = (
                operation.get("requestBody", {})
                .get("content", {})
                .get("multipart/form-data")
            )
            if not isinstance(multipart, dict):
                continue
            schema_obj = multipart.get("schema")
            if not isinstance(schema_obj, dict):
                continue

            all_of = schema_obj.get("allOf")
            if (
                isinstance(all_of, list)
                and len(all_of) == 1
                and isinstance(all_of[0], dict)
                and "$ref" in all_of[0]
            ):
                schema_obj = {"$ref": all_of[0]["$ref"]}
                multipart["schema"] = schema_obj

            target_schema = schema_obj
            ref = schema_obj.get("$ref")
            if isinstance(ref, str) and ref.startswith("#/components/schemas/"):
                comp_name = ref.rsplit("/", 1)[-1]
                target_schema = components.get(comp_name, {})

            properties = target_schema.get("properties")
            if isinstance(properties, dict):
                for prop_schema in properties.values():
                    if isinstance(prop_schema, dict):
                        _unwrap_nullable_anyof(prop_schema)


def custom_openapi() -> dict[str, Any]:
    """Generate and cache OpenAPI schema with Swagger-compatible multipart file fields."""
    if app.openapi_schema:
        return app.openapi_schema
    openapi_schema = get_openapi(
        title=app.title,
        version=app.version,
        description=app.description,
        routes=app.routes,
    )
    _normalize_multipart_openapi_schemas(openapi_schema)
    app.openapi_schema = openapi_schema
    return app.openapi_schema


app.openapi = custom_openapi


@app.on_event("startup")
async def on_startup():
    ensure_media_directories()
    await check_database_connection()
    print(
        "Swagger UI available at http://0.0.0.0:4001/docs (host: http://127.0.0.1:5004/docs)",
        flush=True,
    )
