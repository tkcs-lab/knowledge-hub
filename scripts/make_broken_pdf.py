"""Write the broken-font self-test PDF (plan 142, 3.3): two pages whose fonts have a damaged ToUnicode map.

Standard library only and deterministic: the committed ``src/kh_convert/selftest-broken.pdf`` must equal a
fresh run (tests/unit/test_selftest_pdf.py). Usage: ``python scripts/make_broken_pdf.py [output.pdf]``.

Pages 1 and 2 use Helvetica fonts, not embedded, whose map keeps the codes of ``a`` to ``m`` and sends every
other code from 33 to 255 to U+FFFD, so a text extractor reads replacement characters. Page 3 uses Helvetica
with WinAnsi encoding and no map: its text is good. The standard fonts have no ő and ű, so the two strokes of
the double acute are drawn as lines over ``o`` and ``u``. The text is invented.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import make_selftest_pdf as base  # noqa: E402

DEFAULT_OUTPUT = Path(__file__).resolve().parent.parent / "src" / "kh_convert" / "selftest-broken.pdf"

# Helvetica advance widths in 1/1000 em, for the letters of the accented line.
WIDTHS = {
    " ": 278,
    "A": 667,
    "z": 500,
    "o": 556,
    "r": 333,
    "é": 556,
    "s": 500,
    "a": 556,
    "t": 278,
    "u": 556,
    "l": 222,
    "ó": 556,
}
DOUBLE_ACUTE = {"ő": "o", "ű": "u"}

ROWS = [
    ["Beosztas", "Osszeg", "Megjegyzes"],
    ["Portas", "1 250 000 Ft", "ejszakai muszak"],
    ["Gondnok", "640 500 Ft", "kulso szolgalat"],
    ["Takarito", "385 200 Ft", "napi muszak"],
]


def accented_line(x: float, y: float, size: int, text: str) -> bytes:
    """The text with ő and ű written as o and u, and two strokes over each of them."""
    plain = "".join(DOUBLE_ACUTE.get(ch, ch) for ch in text)
    ops = bytearray(base.text_op(x, y, size, plain))
    ops += b"%g w\n" % (0.07 * size)
    cursor = x
    for ch in text:
        width = WIDTHS[DOUBLE_ACUTE.get(ch, ch)] * size / 1000
        if ch in DOUBLE_ACUTE:
            for d in (0.30, 0.62):
                sx = cursor + width * d
                ops += b"%g %g m %g %g l S\n" % (sx, y + 0.58 * size, sx + 0.09 * size, y + 0.73 * size)
        cursor += width
    return bytes(ops)


def page_one() -> bytes:
    ops = bytearray()
    ops += base.text_op(72, 760, 20, "Broken font self-test", bold=True)
    ops += accented_line(72, 725, 14, "Az őrző és a tűzoltó")
    ops += base.text_op(72, 695, 12, "Budget by role:")
    ops += base.table_ops(72, 675, [130, 120, 170], 24, ROWS)
    return bytes(ops)


def page_two() -> bytes:
    ops = bytearray()
    ops += base.text_op(72, 760, 12, "The second broken page lists the dates.")
    ops += base.text_op(72, 735, 12, "2026-03-15 and 2026-11-30")
    return bytes(ops)


def damaged_cmap() -> bytes:
    """Codes 97 to 109 map to themselves, every other code from 33 to 255 to U+FFFD, in blocks of 100."""
    entries = [
        f"<{code:02X}> <{code if 97 <= code <= 109 else 0xFFFD:04X}>" for code in range(33, 256)
    ]
    lines = [
        "/CIDInit /ProcSet findresource begin 12 dict begin begincmap",
        "/CMapName /Adobe-Identity-UCS def /CMapType 2 def",
        "1 begincodespacerange <00> <FF> endcodespacerange",
    ]
    for start in range(0, len(entries), 100):
        block = entries[start : start + 100]
        lines += [f"{len(block)} beginbfchar", *block, "endbfchar"]
    lines.append("endcmap CMapName currentdict /CMap defineresource pop end end")
    return ("\n".join(lines) + "\n").encode("ascii")


def build() -> bytes:
    def stream(data: bytes) -> bytes:
        return b"<< /Length %d >>\nstream\n%s\nendstream" % (len(data), data)

    objects: dict[int, bytes] = {}
    differences = " ".join(f"{code} /{name}" for code, name in sorted(base.EXTRA_NAMES.items()))
    objects[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[2] = b"<< /Type /Pages /Kids [3 0 R 4 0 R 5 0 R] /Count 3 >>"
    for number, content, regular, bold in ((3, 6, 9, 10), (4, 7, 9, 10), (5, 8, 13, 14)):
        objects[number] = (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Contents %d 0 R "
            b"/Resources << /Font << /F1 %d 0 R /F2 %d 0 R >> >> >>"
            % (base.PAGE_W, base.PAGE_H, content, regular, bold)
        )
    objects[6] = stream(page_one())
    objects[7] = stream(page_two())
    objects[8] = stream(base.page_two())
    for number, name in ((9, b"Helvetica"), (10, b"Helvetica-Bold")):
        objects[number] = (
            b"<< /Type /Font /Subtype /Type1 /BaseFont /%s /Encoding 12 0 R /ToUnicode 11 0 R >>" % name
        )
    objects[11] = stream(damaged_cmap())
    objects[12] = b"<< /Type /Encoding /BaseEncoding /WinAnsiEncoding /Differences [%s] >>" % (
        differences.encode("ascii")
    )
    for number, name in ((13, b"Helvetica"), (14, b"Helvetica-Bold")):
        objects[number] = b"<< /Type /Font /Subtype /Type1 /BaseFont /%s /Encoding /WinAnsiEncoding >>" % name
    return base.assemble(objects)


def main(argv: list[str]) -> int:
    target = Path(argv[1]) if len(argv) > 1 else DEFAULT_OUTPUT
    target.write_bytes(build())
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
