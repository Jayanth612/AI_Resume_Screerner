"""File type detection using magic bytes and extension validation."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Tuple

from app.config import settings
from app.ingestion.schemas import FileType, IngestionError

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".tiff", ".tif"}


def compute_file_hash(file_path: str) -> str:
    """Return SHA-256 hex digest of file contents."""
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def detect_file_type(file_path: str) -> Tuple[FileType, str]:
    """
    Detect file type via magic bytes first, falling back to extension.

    Returns:
        (canonical_type, normalized_extension)
    """
    if not os.path.exists(file_path):
        raise IngestionError(f"File not found: {file_path}")

    size = os.path.getsize(file_path)
    if size == 0:
        raise IngestionError(f"File is empty: {os.path.basename(file_path)}")
    if size > settings.max_file_bytes:
        raise IngestionError(
            f"File exceeds max size ({size / 1024 / 1024:.1f} MB > {settings.max_file_bytes / 1024 / 1024:.1f} MB)"
        )

    ext = Path(file_path).suffix.lower()
    with open(file_path, "rb") as f:
        header = f.read(16)

    # Magic bytes check
    if header.startswith(b"%PDF-"):
        return "pdf", ".pdf"
    if header.startswith(b"PK\x03\x04") and ext == ".docx":
        return "docx", ".docx"
    if header.startswith(b"\xff\xd8\xff"):
        return "image", ext or ".jpg"
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image", ".png"
    if header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return "image", ".webp"
    if header[:4] in (b"II*\x00", b"MM\x00*"):
        return "image", ".tiff"

    # Extension fallback
    if ext == ".pdf":
        raise IngestionError("File has .pdf extension but does not start with a valid %PDF- header.")
    if ext == ".docx":
        return "docx", ".docx"
    if ext in IMAGE_EXTENSIONS:
        return "image", ext

    raise IngestionError(
        f"Unsupported file format '{ext or 'unknown'}'. Supported: {sorted(settings.allowed_extensions)}"
    )
