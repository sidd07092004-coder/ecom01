"""Strict raster image validation for product and category uploads."""

from __future__ import annotations

import io
import os
from dataclasses import dataclass

from fastapi import HTTPException, UploadFile, status
from PIL import Image, UnidentifiedImageError

DEFAULT_MAX_IMAGE_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MB
_READ_CHUNK_SIZE = 64 * 1024

ALLOWED_IMAGE_FORMATS: dict[str, tuple[str, str]] = {
    "JPEG": ("image/jpeg", ".jpg"),
    "PNG": ("image/png", ".png"),
    "WEBP": ("image/webp", ".webp"),
}

ALLOWED_UPLOAD_CONTENT_TYPES = {
    "",
    "application/octet-stream",
    "image/jpeg",
    "image/jpg",
    "image/png",
    "image/webp",
}

DISALLOWED_EXTENSIONS = {
    ".svg",
    ".svgz",
    ".html",
    ".htm",
    ".xhtml",
    ".xml",
    ".exe",
    ".dll",
    ".bat",
    ".cmd",
    ".sh",
    ".php",
    ".js",
    ".mjs",
    ".py",
    ".pl",
}


@dataclass(frozen=True)
class ValidatedImage:
    """Result of validating an uploaded raster image."""

    content: bytes
    content_type: str
    extension: str
    original_filename: str
    size_bytes: int


def get_max_image_upload_bytes() -> int:
    """Return the configured maximum upload size in bytes (default 5 MB)."""
    raw = os.getenv("MAX_IMAGE_UPLOAD_BYTES", "").strip()
    if not raw:
        return DEFAULT_MAX_IMAGE_UPLOAD_BYTES
    try:
        parsed = int(raw)
        return parsed if parsed > 0 else DEFAULT_MAX_IMAGE_UPLOAD_BYTES
    except ValueError:
        return DEFAULT_MAX_IMAGE_UPLOAD_BYTES


def sanitize_original_filename(filename: str | None, fallback_ext: str = "") -> str:
    """Extract a safe display filename without directory components or control chars."""
    raw = (filename or "").replace("\\", "/")
    base = os.path.basename(raw).replace("\x00", "").strip()
    cleaned = "".join(ch for ch in base if ch >= " " and ch != "\x7f").lstrip(".")
    if not cleaned:
        return f"upload{fallback_ext}"
    return cleaned[:255]


def _looks_like_disallowed_payload(raw_bytes: bytes) -> bool:
    head = raw_bytes[:512].lstrip().lower()
    if head.startswith((b"<svg", b"<?xml", b"<!doctype html", b"<html", b"<script")):
        return True
    if raw_bytes.startswith((b"MZ", b"\x7fELF", b"#!")):
        return True
    return b"<svg" in head


async def validate_uploaded_image(upload_file: UploadFile) -> ValidatedImage:
    """Read and validate an uploaded image file against size, format, and Pillow decode."""
    if upload_file is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Image file is required",
        )

    sanitized_name = sanitize_original_filename(upload_file.filename)
    _, ext = os.path.splitext(sanitized_name.lower())
    if ext in DISALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Unsupported file type. Allowed image formats: JPEG, PNG, WEBP.",
        )

    declared_mime = (upload_file.content_type or "").split(";")[0].strip().lower()
    if declared_mime not in ALLOWED_UPLOAD_CONTENT_TYPES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Unsupported media type. Allowed image formats: JPEG, PNG, WEBP.",
        )

    max_bytes = get_max_image_upload_bytes()
    chunks: list[bytes] = []
    total_size = 0
    while True:
        chunk = await upload_file.read(_READ_CHUNK_SIZE)
        if not chunk:
            break
        total_size += len(chunk)
        if total_size > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"Image file exceeds maximum allowed size of {max_bytes} bytes.",
            )
        chunks.append(chunk)

    raw_bytes = b"".join(chunks)
    if not raw_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded image file is empty.",
        )

    if _looks_like_disallowed_payload(raw_bytes):
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Unsupported file content. Allowed image formats: JPEG, PNG, WEBP.",
        )

    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            detected_format = (img.format or "").upper()
            if detected_format not in ALLOWED_IMAGE_FORMATS:
                raise HTTPException(
                    status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                    detail="Unsupported image format. Allowed formats: JPEG, PNG, WEBP.",
                )
            img.verify()

        # Re-open and decode pixels completely to catch truncated or malformed streams.
        with Image.open(io.BytesIO(raw_bytes)) as decoded:
            decoded.load()
    except HTTPException:
        raise
    except Image.DecompressionBombError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Image dimensions exceed safe processing limits.",
        ) from exc
    except UnidentifiedImageError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or unrecognized image file.",
        ) from exc
    except (OSError, SyntaxError, ValueError, EOFError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Corrupted or malformed image data.",
        ) from exc

    canonical_mime, canonical_ext = ALLOWED_IMAGE_FORMATS[detected_format]
    final_name = sanitize_original_filename(upload_file.filename, fallback_ext=canonical_ext)
    return ValidatedImage(
        content=raw_bytes,
        content_type=canonical_mime,
        extension=canonical_ext,
        original_filename=final_name,
        size_bytes=len(raw_bytes),
    )
