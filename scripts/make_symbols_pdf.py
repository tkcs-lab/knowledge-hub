"""Write the symbol self-test PDF (plan 144, 3.5): sound pages with a few symbol-font characters.

Standard library only and deterministic: the committed ``src/kh_convert/selftest-symbols.pdf`` must equal a
fresh run (tests/unit/test_selftest_pdf.py). Usage: ``python scripts/make_symbols_pdf.py [output.pdf]``.

Page 1: a table whose percentages stand around the arrow of Wingdings 3 (U+F0D2 in the map). Page 2: the same
code in Symbol (a registered sign) and in an unknown font (not to be guessed). The fonts are not embedded.
The text is invented.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import make_selftest_pdf as base  # noqa: E402

DEFAULT_OUTPUT = Path(__file__).resolve().parent.parent / "src" / "kh_convert" / "selftest-symbols.pdf"

ROWS = [
    ["Szolgáltatás", "Díj változása", "Határidö"],
    ["Karbantartás", "12,5% > 14,0%", "30 nap"],
    ["Takarítás", "8,0% > 9,5%", "15 nap"],
    ["Örzés", "20,0% > 18,0%", "60 nap"],
]
FILLER = [
    "A felek megállapodnak abban, hogy a szolgáltatás díja évente egyszer változik.",
    "A megrendelö a számlát a kézhezvételtöl számított harminc napon belül fizeti ki.",
    "A vállalkozó a munkát a saját eszközeivel és a saját költségén végzi el.",
    "Az értesítéseket a felek írásban küldik meg egymásnak a megadott címekre.",
]
SYMBOL_CODE = "\\322"  # 0xD2, octal


def line(x: float, y: float, text: str, font: str = "F1", size: int = 11) -> bytes:
    return b"BT /%s %d Tf %g %g Td (%s) Tj ET\n" % (
        font.encode(), size, x, y, base.escape(text.encode("cp1252")),
    )  # fmt: skip


def mixed(x: float, y: float, before: str, font: str, after: str) -> bytes:
    """One line with a symbol in the middle, the glyph set in another font."""
    return b"BT /F1 11 Tf %g %g Td (%s ) Tj /%s 11 Tf (%s) Tj /F1 11 Tf ( %s) Tj ET\n" % (
        x, y, before.encode("cp1252"), font.encode(), SYMBOL_CODE.encode(), after.encode("cp1252"),
    )  # fmt: skip


def filler(y: float) -> bytes:
    return b"".join(line(72, y - 16 * i, text) for i, text in enumerate(FILLER * 3))


def page_one() -> bytes:
    empty = [[cell if ">" not in cell else "" for cell in row] for row in ROWS]
    ops = bytearray(line(72, 770, "Díjak", "F2", 18))
    ops += base.table_ops(72, 740, [130, 150, 120], 24, empty)
    for r, row in enumerate(ROWS):
        if ">" in row[1]:
            before, after = row[1].split(" > ")
            ops += mixed(72 + 130 + 6, 740 - r * 24 - 24 + 8, before, "F3", after)
    return bytes(ops + filler(600))


def page_two() -> bytes:
    ops = bytearray(line(72, 770, "Jelek", "F2", 18))
    ops += mixed(72, 740, "A Minta", "F4", "név védjegy.")
    ops += mixed(72, 720, "Ismeretlen jel", "F5", "marad a szövegben.")
    return bytes(ops + filler(680))


def cmap(entries: list[tuple[int, int]]) -> bytes:
    """A ToUnicode map in blocks of at most 100 entries."""
    lines = [
        "/CIDInit /ProcSet findresource begin 12 dict begin begincmap",
        "/CMapName /Adobe-Identity-UCS def /CMapType 2 def",
        "1 begincodespacerange <00> <FF> endcodespacerange",
    ]
    for start in range(0, len(entries), 100):
        block = entries[start : start + 100]
        lines += [f"{len(block)} beginbfchar", *(f"<{c:02X}> <{u:04X}>" for c, u in block), "endbfchar"]
    lines.append("endcmap CMapName currentdict /CMap defineresource pop end end")
    return ("\n".join(lines) + "\n").encode("ascii")


def build() -> bytes:
    def stream(data: bytes) -> bytes:
        return b"<< /Length %d >>\nstream\n%s\nendstream" % (len(data), data)

    helvetica = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica%s /Encoding /WinAnsiEncoding >>"
    symbol = (
        b"<< /Type /Font /Subtype /TrueType /BaseFont /ABCDEE+%s /FirstChar 210 /LastChar 210 /Widths [900] "
        b"/ToUnicode 12 0 R >>"
    )
    fonts = b" ".join(b"/F%d %d 0 R" % (n, 6 + n) for n in range(1, 6))
    objects: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>",
        7: helvetica % b"",
        8: helvetica % b"-Bold",
        9: symbol % b"Wingdings3",
        10: symbol % b"Symbol",
        11: symbol % b"CompanyIcons",
        12: stream(cmap([(0xD2, 0xF0D2)])),
    }
    for index, content in enumerate((page_one(), page_two())):
        objects[3 + index] = (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Contents %d 0 R "
            b"/Resources << /Font << %s >> >> >>" % (base.PAGE_W, base.PAGE_H, 5 + index, fonts)
        )
        objects[5 + index] = stream(content)
    return base.assemble(objects)


def main(argv: list[str]) -> int:
    target = Path(argv[1]) if len(argv) > 1 else DEFAULT_OUTPUT
    target.write_bytes(build())
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
