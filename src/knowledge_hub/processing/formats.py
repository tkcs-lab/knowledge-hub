"""Processed and native content types, and the content sniff of an upload."""

from __future__ import annotations

import io
import zipfile

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

PROCESSED_TYPES: tuple[str, ...] = (
    "application/pdf",
    DOCX,
    PPTX,
    XLSX,
    "text/html",
    "image/png",
    "image/jpeg",
    "image/tiff",
)
NATIVE_TYPES: tuple[str, ...] = ("text/markdown", "text/plain")

UNSUPPORTED = "the content type is not supported"
MISMATCH = "the file does not match its content type"

OLE_MAGIC = b"\xd0\xcf\x11\xe0"
MAX_MEMBERS = 10000
MAX_MEMBER_BYTES = 256 * 1024 * 1024
MAX_TOTAL_BYTES = 512 * 1024 * 1024

_OOXML_MAIN = {
    DOCX: "word/document.xml",
    PPTX: "ppt/presentation.xml",
    XLSX: "xl/workbook.xml",
}


def _archive_ok(content_type: str, data: bytes) -> bool:
    try:
        infos = zipfile.ZipFile(io.BytesIO(data)).infolist()
    except (zipfile.BadZipFile, ValueError, OSError):
        return False
    if len(infos) > MAX_MEMBERS:
        return False
    if any(i.file_size > MAX_MEMBER_BYTES for i in infos):
        return False
    if sum(i.file_size for i in infos) > MAX_TOTAL_BYTES:
        return False
    names = {i.filename for i in infos}
    return "[Content_Types].xml" in names and _OOXML_MAIN[content_type] in names


def sniff(content_type: str, data: bytes) -> str | None:
    """Return a refusal text when ``data`` does not fit ``content_type``, else None."""
    if content_type not in PROCESSED_TYPES:
        return UNSUPPORTED
    if data.startswith(OLE_MAGIC):
        return UNSUPPORTED
    if content_type == "application/pdf":
        ok = data.startswith(b"%PDF-")
    elif content_type == "image/png":
        ok = data.startswith(b"\x89PNG\r\n\x1a\n")
    elif content_type == "image/jpeg":
        ok = data.startswith(b"\xff\xd8\xff")
    elif content_type == "image/tiff":
        ok = data.startswith((b"II*\x00", b"MM\x00*"))
    elif content_type == "text/html":
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            return MISMATCH
        head = text[:4096].lower()
        ok = "<html" in head or "<!doctype html" in head
    else:
        ok = _archive_ok(content_type, data)
    return None if ok else MISMATCH
