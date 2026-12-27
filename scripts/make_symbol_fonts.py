"""Write ``src/kh_convert/symbol_fonts.py`` from the symbol font table of mammoth 1.13.1 (plan 144, 3.1).

Usage: ``python scripts/make_symbol_fonts.py [output.py]``, with ``mammoth==1.13.1``
installed. mammoth is needed only here; neither the hub nor the converter image installs it.
"""

from __future__ import annotations

import re
import sys
import unicodedata
from pathlib import Path

DEFAULT_OUTPUT = Path(__file__).resolve().parent.parent / "src" / "kh_convert" / "symbol_fonts.py"
FONTS = ("Symbol", "Webdings", "Wingdings", "Wingdings 2", "Wingdings 3")
NONE = "\ufffd"

# A single plain arrow of any weight becomes the basic arrow: fonts, the tokenizer and search know that one.
ARROWS = {
    "LEFTWARDS": "\u2190",
    "UPWARDS": "\u2191",
    "RIGHTWARDS": "\u2192",
    "DOWNWARDS": "\u2193",
    "NORTH WEST": "\u2196",
    "NORTH EAST": "\u2197",
    "SOUTH EAST": "\u2198",
    "SOUTH WEST": "\u2199",
}
PLAIN_ARROW = re.compile(
    r"(?:WIDE-HEADED |SANS-SERIF )?(LEFTWARDS|UPWARDS|RIGHTWARDS|DOWNWARDS|(?:NORTH|SOUTH) (?:WEST|EAST)) "
    r"(?:(?:VERY )?(?:LIGHT|MEDIUM|HEAVY) BARB )?ARROW"
)

HEADER = '''"""Characters of the symbol fonts that PDF files carry as private-use codes (plan 144, 3.1).

Written by scripts/make_symbol_fonts.py; do not edit. A string holds the characters of the codes 0x20 to 0xFF
of one font; U+FFFD stands for a code without a known character.

The table comes from dingbat-to-unicode, as shipped in mammoth 1.13.1 (BSD-2-Clause), Copyright (c)
Michael Williamson. Redistribution and use in source and binary forms, with or without modification, are
permitted provided that the following conditions are met: 1. Redistributions of source code must retain
the above copyright notice, this list of conditions and the following disclaimer. 2. Redistributions in
binary form must reproduce the above copyright notice, this list of conditions and the following
disclaimer in the documentation and/or other materials provided with the distribution. THIS SOFTWARE IS
PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES,
INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR
PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT OWNER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT,
INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO,
PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION)
HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING
NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
POSSIBILITY OF SUCH DAMAGE.
"""

from __future__ import annotations

FIRST_CODE = 0x20
'''


def plain(ch: str) -> str:
    """The basic arrow for a single plain arrow, else the character itself."""
    match = PLAIN_ARROW.fullmatch(unicodedata.name(ch, ""))
    return ARROWS[match.group(1)] if match else ch


def usable(ch: str) -> bool:
    return ch.isprintable() and unicodedata.category(ch) not in ("Co", "Cn", "Cs", "Mn")


def escaped(ch: str) -> str:
    return f"\\U{ord(ch):08x}" if ord(ch) > 0xFFFF else f"\\u{ord(ch):04x}"


def source() -> str:
    from mammoth.docx.dingbats import dingbats

    parts = [HEADER, "FONTS: dict[str, str] = {\n"]
    for font in FONTS:
        chars = [plain(chr(dingbats.get((font, code), 0xFFFD))) for code in range(0x20, 0x100)]
        chars = [ch if usable(ch) else NONE for ch in chars]
        parts.append(f'    "{font.replace(" ", "").lower()}": (\n')
        for start in range(0, len(chars), 8):
            row = "".join(escaped(ch) for ch in chars[start : start + 8])
            parts.append(f'        "{row}"\n')
        parts.append("    ),\n")
    parts.append("}\n")
    return "".join(parts)


def main(argv: list[str]) -> int:
    target = Path(argv[1]) if len(argv) > 1 else DEFAULT_OUTPUT
    target.write_text(source(), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
