"""Write the converter self-test PDF (plan 111, 3.8): two pages, a text layer, one table, Hungarian text.

Standard library only and deterministic: the committed ``src/kh_convert/selftest.pdf`` must equal a fresh run
(tests/unit/test_selftest_pdf.py). Usage: ``python scripts/make_selftest_pdf.py [output.pdf]``.

The text is set in Helvetica (a standard font, nothing embedded) with an encoding that adds the Hungarian
double-acute letters, whose glyph names odblacute, udblacute, Odblacute and Udblacute are in the Adobe Glyph
List, and a ToUnicode map so every extractor reads them back as ő, ű, Ő and Ű.
"""

from __future__ import annotations

import sys
from pathlib import Path

DEFAULT_OUTPUT = Path(__file__).resolve().parent.parent / "src" / "kh_convert" / "selftest.pdf"

# Codes 128-131 carry the double-acute letters; every other code follows WinAnsi (é is 233).
EXTRA = {"ő": 128, "ű": 129, "Ő": 130, "Ű": 131}
EXTRA_NAMES = {128: "odblacute", 129: "udblacute", 130: "Odblacute", 131: "Udblacute"}

PAGE_W, PAGE_H = 595, 842

TABLE = [
    ["Beosztas", "Letszam", "Megjegyzes"],
    ["Orzo", "4", "ejszakai muszak"],
    ["Tuzolto", "6", "kulso szolgalat"],
    ["Karbantarto", "3", "napi muszak"],
]


def encode(text: str) -> bytes:
    out = bytearray()
    for ch in text:
        if ch in EXTRA:
            out.append(EXTRA[ch])
        else:
            out += ch.encode("cp1252")
    return bytes(out)


def escape(raw: bytes) -> bytes:
    return raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def text_op(x: float, y: float, size: int, text: str, bold: bool = False) -> bytes:
    font = b"/F2" if bold else b"/F1"
    return b"BT %s %d Tf %g %g Td (%s) Tj ET\n" % (font, size, x, y, escape(encode(text)))


def table_ops(x: float, y_top: float, widths: list[int], row_h: int, rows: list[list[str]]) -> bytes:
    ops = bytearray(b"0.5 w\n")
    total_w = sum(widths)
    total_h = row_h * len(rows)
    for i in range(len(rows) + 1):
        y = y_top - i * row_h
        ops += b"%g %g m %g %g l S\n" % (x, y, x + total_w, y)
    edge = x
    for w in [0, *widths]:
        edge += w
        ops += b"%g %g m %g %g l S\n" % (edge, y_top, edge, y_top - total_h)
    for r, row in enumerate(rows):
        cx = x
        for c, cell in enumerate(row):
            ops += text_op(cx + 6, y_top - r * row_h - row_h + 8, 11, cell, bold=r == 0)
            cx += widths[c]
    return bytes(ops)


def page_one() -> bytes:
    ops = bytearray()
    ops += text_op(72, 760, 20, "Kh-convert self-test", bold=True)
    ops += text_op(72, 730, 12, "This page has a heading, a sentence and one ruled table.")
    ops += text_op(72, 710, 12, "Az őrző és a tűzoltó")
    ops += text_op(72, 680, 12, "Staffing by role:")
    ops += table_ops(72, 660, [130, 90, 200], 24, TABLE)
    return bytes(ops)


def page_two() -> bytes:
    ops = bytearray()
    ops += text_op(72, 760, 16, "Second page", bold=True)
    ops += text_op(72, 735, 12, "The converter must read a text layer on every page.")
    ops += text_op(72, 715, 12, "Plain English text follows the Hungarian line on page one.")
    return bytes(ops)


def to_unicode_cmap() -> bytes:
    lines = [
        "/CIDInit /ProcSet findresource begin 12 dict begin begincmap",
        "/CMapName /Adobe-Identity-UCS def /CMapType 2 def",
        "1 begincodespacerange <00> <FF> endcodespacerange",
        "2 beginbfrange",
        "<00> <7F> <0000>",
        "<84> <FF> <0084>",
        "endbfrange",
        "4 beginbfchar",
        "<80> <0151>",
        "<81> <0171>",
        "<82> <0150>",
        "<83> <0170>",
        "endbfchar",
        "endcmap CMapName currentdict /CMap defineresource pop end end",
    ]
    return ("\n".join(lines) + "\n").encode("ascii")


def assemble(objects: dict[int, bytes]) -> bytes:
    """The file around numbered objects: header, offsets, cross-reference table and trailer."""
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: dict[int, int] = {}
    for number in sorted(objects):
        offsets[number] = len(out)
        out += b"%d 0 obj\n%s\nendobj\n" % (number, objects[number])
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for number in sorted(objects):
        out += b"%010d 00000 n \n" % offsets[number]
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return bytes(out)


def build() -> bytes:
    objects: dict[int, bytes] = {}

    def stream(data: bytes) -> bytes:
        return b"<< /Length %d >>\nstream\n%s\nendstream" % (len(data), data)

    differences = " ".join(f"{code} /{name}" for code, name in sorted(EXTRA_NAMES.items()))
    objects[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[2] = b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>"
    for number, content in ((3, 5), (4, 6)):
        objects[number] = (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Contents %d 0 R "
            b"/Resources << /Font << /F1 7 0 R /F2 8 0 R >> >> >>" % (PAGE_W, PAGE_H, content)
        )
    objects[5] = stream(page_one())
    objects[6] = stream(page_two())
    for number, base in ((7, b"Helvetica"), (8, b"Helvetica-Bold")):
        objects[number] = (
            b"<< /Type /Font /Subtype /Type1 /BaseFont /%s /Encoding 9 0 R /ToUnicode 10 0 R >>" % base
        )
    objects[9] = b"<< /Type /Encoding /BaseEncoding /WinAnsiEncoding /Differences [%s] >>" % (
        differences.encode("ascii")
    )
    objects[10] = stream(to_unicode_cmap())

    return assemble(objects)


def main(argv: list[str]) -> int:
    target = Path(argv[1]) if len(argv) > 1 else DEFAULT_OUTPUT
    target.write_bytes(build())
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
