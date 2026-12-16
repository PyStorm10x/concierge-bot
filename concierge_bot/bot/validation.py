"""Валидация загружаемых файлов."""

from __future__ import annotations

from pathlib import Path

ALLOWED_EXTENSIONS = {".txt", ".md", ".pdf"}
MIME_WHITELIST = {
    "text/plain",
    "text/markdown",
    "application/pdf",
    "text/x-markdown",
    "application/octet-stream",
}


def validate_upload(
    file_name: str,
    file_size: int | None,
    mime_type: str | None,
    max_size_mb: int,
) -> str | None:
    """Returns error message or None if valid."""
    ext = Path(file_name).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        return f"Неподдерживаемый тип файла: {ext}"
    if file_size is not None and file_size > max_size_mb * 1024 * 1024:
        return f"Файл слишком большой (макс {max_size_mb} МБ)"
    if mime_type and mime_type not in MIME_WHITELIST:
        return f"Неподдерживаемый MIME-тип: {mime_type}"
    return None
