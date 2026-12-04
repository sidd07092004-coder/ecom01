"""Persistent local/volume filesystem storage for uploaded product and category images."""

from __future__ import annotations

import os
import tempfile
import uuid
from pathlib import Path
from typing import Literal

DEFAULT_MEDIA_ROOT = "/app/media"
ALLOWED_SUBDIRS = ("products", "categories")


def get_media_root() -> Path:
    """Return the resolved root directory used for persistent media storage."""
    configured = os.getenv("MEDIA_ROOT", DEFAULT_MEDIA_ROOT).strip() or DEFAULT_MEDIA_ROOT
    return Path(configured).resolve()


def get_media_base_url() -> str:
    """Return the configured public base URL for media assets, or empty string."""
    return os.getenv("MEDIA_BASE_URL", "").strip().rstrip("/")


def ensure_media_directories() -> Path:
    """Ensure the configured media root and subdirectories exist."""
    root = get_media_root()
    for subdir in ALLOWED_SUBDIRS:
        (root / subdir).mkdir(parents=True, exist_ok=True)
    return root


def build_public_image_url(storage_key: str) -> str:
    """Build a public URL for a stored media object without exposing filesystem paths."""
    clean_key = storage_key.lstrip("/")
    base_url = get_media_base_url()
    if not base_url:
        return f"/media/{clean_key}"
    if base_url.endswith("/media"):
        return f"{base_url}/{clean_key}"
    return f"{base_url}/media/{clean_key}"


def resolve_storage_path(storage_key: str) -> Path:
    """Safely resolve a relative storage key inside MEDIA_ROOT, rejecting traversal."""
    if not storage_key or "\\" in storage_key or "\x00" in storage_key:
        raise ValueError("Invalid media storage key.")

    normalized = storage_key.lstrip("/")
    if normalized != storage_key or ".." in Path(normalized).parts:
        raise ValueError("Unsafe media storage key.")

    parts = Path(normalized).parts
    if len(parts) != 2 or parts[0] not in ALLOWED_SUBDIRS:
        raise ValueError("Media storage key must target products/ or categories/.")

    root = get_media_root()
    target = (root / normalized).resolve()
    if not target.is_relative_to(root):
        raise ValueError("Resolved media path escapes MEDIA_ROOT.")
    return target


def save_image_bytes(
    subdir: Literal["products", "categories"],
    content: bytes,
    extension: str,
) -> str:
    """Atomically persist validated image bytes under MEDIA_ROOT and return its storage_key."""
    if subdir not in ALLOWED_SUBDIRS:
        raise ValueError(f"Unsupported media subdirectory: {subdir}")

    ensure_media_directories()
    clean_ext = extension if extension.startswith(".") else f".{extension}"
    storage_key = f"{subdir}/{uuid.uuid4().hex}{clean_ext.lower()}"
    target = resolve_storage_path(storage_key)

    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=target.parent,
            prefix=".tmp-",
            suffix=clean_ext.lower(),
            delete=False,
        ) as tmp_file:
            tmp_path = Path(tmp_file.name)
            tmp_file.write(content)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, target)
        tmp_path = None
        return storage_key
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def delete_storage_file(storage_key: str | None) -> bool:
    """Remove a stored image file quietly; returns True if deleted, False otherwise."""
    if not storage_key:
        return False
    try:
        target = resolve_storage_path(storage_key)
    except ValueError:
        return False

    try:
        if target.exists() and target.is_file():
            target.unlink()
            return True
    except OSError:
        return False
    return False
