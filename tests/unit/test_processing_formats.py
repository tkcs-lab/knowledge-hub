import io
import zipfile

import pytest

from knowledge_hub.processing import formats as f

pytestmark = pytest.mark.unit


def _zip(names, big=None):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n in names:
            z.writestr(n, b"x")
    return buf.getvalue()


def test_type_sets():
    assert len(f.PROCESSED_TYPES) == 8
    assert f.NATIVE_TYPES == ("text/markdown", "text/plain")


@pytest.mark.parametrize(
    "ct,data",
    [
        ("application/pdf", b"%PDF-1.7 x"),
        ("image/png", b"\x89PNG\r\n\x1a\nrest"),
        ("image/jpeg", b"\xff\xd8\xff\xe0"),
        ("image/tiff", b"II*\x00xx"),
        ("image/tiff", b"MM\x00*xx"),
        ("text/html", b"<!DOCTYPE HTML><p>x"),
        ("text/html", b"<HTML><body>"),
        (f.DOCX, _zip(["[Content_Types].xml", "word/document.xml"])),
        (f.PPTX, _zip(["[Content_Types].xml", "ppt/presentation.xml"])),
        (f.XLSX, _zip(["[Content_Types].xml", "xl/workbook.xml"])),
    ],
)
def test_sniff_accepts(ct, data):
    assert f.sniff(ct, data) is None


@pytest.mark.parametrize(
    "ct,data",
    [
        ("application/pdf", b"PK\x03\x04"),
        ("image/png", b"%PDF-"),
        ("image/jpeg", b"\x89PNG"),
        ("image/tiff", b"II*"),
        ("text/html", b"\xff\xfe<html>"),
        ("text/html", b"plain text"),
        (f.DOCX, b"not a zip"),
        (f.DOCX, _zip(["[Content_Types].xml", "ppt/presentation.xml"])),
        (f.XLSX, _zip(["xl/workbook.xml"])),
    ],
)
def test_sniff_mismatch(ct, data):
    assert f.sniff(ct, data) == f.MISMATCH == "the file does not match its content type"


def test_ole_and_unknown_type_refused():
    assert f.sniff("application/pdf", b"\xd0\xcf\x11\xe0\xa1") == "the content type is not supported"
    assert f.sniff(f.DOCX, b"\xd0\xcf\x11\xe0") == "the content type is not supported"
    assert f.sniff("text/csv", b"a,b") == "the content type is not supported"


def test_archive_member_count_limit(monkeypatch):
    data = _zip(["[Content_Types].xml", "word/document.xml", "a", "b"])
    monkeypatch.setattr(f, "MAX_MEMBERS", 3)
    assert f.sniff(f.DOCX, data) == f.MISMATCH
    monkeypatch.setattr(f, "MAX_MEMBERS", 4)
    assert f.sniff(f.DOCX, data) is None


def test_archive_member_size_limit(monkeypatch):
    data = _zip(["[Content_Types].xml", "word/document.xml"])
    monkeypatch.setattr(f, "MAX_MEMBER_BYTES", 0)
    assert f.sniff(f.DOCX, data) == f.MISMATCH


def test_archive_total_size_limit(monkeypatch):
    data = _zip(["[Content_Types].xml", "word/document.xml"])
    monkeypatch.setattr(f, "MAX_TOTAL_BYTES", 1)
    assert f.sniff(f.DOCX, data) == f.MISMATCH
