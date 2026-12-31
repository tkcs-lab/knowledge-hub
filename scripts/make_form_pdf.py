"""Write the form and mixed self-test PDFs (plan 163, 3.9): controls, unreadable layers, a scan and a picture.

Standard library only and deterministic: the committed ``src/kh_convert/selftest-form.pdf`` and
``selftest-mixed.pdf`` must equal a fresh run (tests/unit/test_form_corpus.py).
Usage: ``python scripts/make_form_pdf.py [form.pdf mixed.pdf]``.

``selftest-form.pdf`` has four pages: 1 a filled form whose text layer is unreadable (damaged character map),
with leader lines, five filled fields, one hidden field and four boxes; 2 a sound form with an option group
whose value sits on the parent, a selected, an unselected and an unanswered box; 3 a box whose value and
appearance state disagree and a mark drawn in an unselected box; 4 an unreadable layer with one sentence in
very light print. ``selftest-mixed.pdf`` has three pages: 1 a scanned page (image only, Hungarian and
English), 2 text beside a picture that holds text, 3 a page with no text at all. The scan is drawn from a
5x7 pixel font defined here (capitals only) and stored run-length coded, so the bytes do not depend on the
zlib release. Every field and page is built together with its truth, so ``tests/support/form_truth.py``
reads the truth from ``FIELDS``, ``SENTENCES`` and ``MIXED`` and cannot drift. The text is invented.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

import make_broken_pdf as broken  # noqa: E402
import make_selftest_pdf as base  # noqa: E402

KH = Path(__file__).resolve().parent.parent / "src" / "kh_convert"
FORM_OUTPUT, MIXED_OUTPUT = KH / "selftest-form.pdf", KH / "selftest-mixed.pdf"

FORM_KINDS = ["form_unreadable_layer", "form", "form_conflict", "unreadable_layer"]
MIXED_KINDS = ["scan", "text_and_picture", "no_text"]


class Field(NamedTuple):
    page: int
    name: str
    label: str
    kind: str  # text | box | radio
    value: str  # the value as stored; "" when there is none
    state: str  # filled | selected | unselected | unanswered | conflict
    visible: bool
    rect: tuple[int, int, int, int]
    appearance: str = ""  # box and radio: the appearance state (/AS)
    mark: bool = False  # a mark is drawn on the page itself over the box
    group: str = ""  # radio: the group the control belongs to


def _row(y: int) -> tuple[int, int, int, int]:
    return (300, y, 500, y + 20)


def _box(y: int) -> tuple[int, int, int, int]:
    return (300, y, 311, y + 11)


FIELDS: list[Field] = [
    Field(1, "f_name", "Full name", "text", "Kovács Anna", "filled", True, _row(690)),
    Field(1, "f_city", "City", "text", "Szeged", "filled", True, _row(650)),
    Field(1, "f_street", "Street", "text", "Tisza Lajos krt. 12", "filled", True, _row(610)),
    Field(1, "f_born", "Date of birth", "text", "1988-04-17", "filled", True, _row(570)),
    Field(1, "f_phone", "Phone", "text", "+36 62 555 0147", "filled", True, _row(530)),
    Field(1, "f_note", "Internal note", "text", "HIDDEN-7391", "filled", False, _row(490)),
    Field(1, "f_news", "Newsletter", "box", "Yes", "selected", True, _box(440), "Yes"),
    Field(1, "f_call", "Call back", "box", "Off", "unselected", True, _box(410), "Off"),
    Field(1, "f_post", "Paper post", "box", "Yes", "selected", True, _box(380), "Yes"),
    Field(1, "f_mail", "E-mail copy", "box", "Off", "unselected", True, _box(350), "Off"),
    Field(2, "g_yes", "Insured: Yes", "radio", "Yes", "selected", True, _box(690), "Yes", group="Insured"),
    Field(2, "g_no", "Insured: No", "radio", "Yes", "unselected", True, _box(660), "Off", group="Insured"),
    Field(2, "g_sel", "Accept the terms", "box", "Yes", "selected", True, _box(600), "Yes"),
    Field(2, "g_off", "Send a reminder", "box", "Off", "unselected", True, _box(570), "Off"),
    Field(2, "g_none", "Join the panel", "box", "", "unanswered", True, _box(540), "Off"),
    Field(3, "h_split", "Renew the contract", "box", "Yes", "conflict", True, _box(690), "Off"),
    Field(3, "h_mark", "Waive the notice", "box", "Off", "conflict", True, _box(650), "Off", mark=True),
]

TITLES = {1: "Customer form", 2: "Consent form", 3: "Contract form", 4: "Transfer notice"}
LOST = "The transfer deadline is the fifteenth of March."
SENTENCES = {4: [LOST]}
PAGE4_BODY = ["Please read this notice and keep a copy.", "Questions go to the office on the first floor."]
LIGHT = 0.9  # the gray level of the lost sentence

# --- the scan font: capitals, digits and the signs the pages need; each glyph 5 columns by 7 rows ---

GLYPHS: dict[str, list[str]] = {
    "A": [".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
    "B": ["####.", "#...#", "#...#", "####.", "#...#", "#...#", "####."],
    "C": [".###.", "#...#", "#....", "#....", "#....", "#...#", ".###."],
    "D": ["####.", "#...#", "#...#", "#...#", "#...#", "#...#", "####."],
    "E": ["#####", "#....", "#....", "####.", "#....", "#....", "#####"],
    "F": ["#####", "#....", "#....", "####.", "#....", "#....", "#...."],
    "G": [".###.", "#...#", "#....", "#.###", "#...#", "#...#", ".####"],
    "H": ["#...#", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
    "I": [".###.", "..#..", "..#..", "..#..", "..#..", "..#..", ".###."],
    "J": ["..###", "...#.", "...#.", "...#.", "...#.", "#..#.", ".##.."],
    "K": ["#...#", "#..#.", "#.#..", "##...", "#.#..", "#..#.", "#...#"],
    "L": ["#....", "#....", "#....", "#....", "#....", "#....", "#####"],
    "M": ["#...#", "##.##", "#.#.#", "#.#.#", "#...#", "#...#", "#...#"],
    "N": ["#...#", "##..#", "#.#.#", "#..##", "#...#", "#...#", "#...#"],
    "O": [".###.", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
    "P": ["####.", "#...#", "#...#", "####.", "#....", "#....", "#...."],
    "Q": [".###.", "#...#", "#...#", "#...#", "#.#.#", "#..#.", ".##.#"],
    "R": ["####.", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"],
    "S": [".####", "#....", "#....", ".###.", "....#", "....#", "####."],
    "T": ["#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."],
    "U": ["#...#", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
    "V": ["#...#", "#...#", "#...#", "#...#", "#...#", ".#.#.", "..#.."],
    "W": ["#...#", "#...#", "#...#", "#.#.#", "#.#.#", "##.##", "#...#"],
    "X": ["#...#", "#...#", ".#.#.", "..#..", ".#.#.", "#...#", "#...#"],
    "Y": ["#...#", "#...#", ".#.#.", "..#..", "..#..", "..#..", "..#.."],
    "Z": ["#####", "....#", "...#.", "..#..", ".#...", "#....", "#####"],
    "0": [".###.", "#...#", "#..##", "#.#.#", "##..#", "#...#", ".###."],
    "1": ["..#..", ".##..", "..#..", "..#..", "..#..", "..#..", ".###."],
    "2": [".###.", "#...#", "....#", "...#.", "..#..", ".#...", "#####"],
    "3": ["####.", "....#", "....#", ".###.", "....#", "....#", "####."],
    "4": ["...#.", "..##.", ".#.#.", "#..#.", "#####", "...#.", "...#."],
    "5": ["#####", "#....", "####.", "....#", "....#", "#...#", ".###."],
    "6": [".###.", "#....", "#....", "####.", "#...#", "#...#", ".###."],
    "7": ["#####", "....#", "...#.", "..#..", ".#...", ".#...", ".#..."],
    "8": [".###.", "#...#", "#...#", ".###.", "#...#", "#...#", ".###."],
    "9": [".###.", "#...#", "#...#", ".####", "....#", "....#", ".###."],
    ".": [".....", ".....", ".....", ".....", ".....", ".##..", ".##.."],
    ",": [".....", ".....", ".....", ".....", ".##..", "..#..", ".#..."],
    ":": [".....", ".##..", ".##..", ".....", ".##..", ".##..", "....."],
    "-": [".....", ".....", ".....", "#####", ".....", ".....", "....."],
    " ": [".....", ".....", ".....", ".....", ".....", ".....", "....."],
}
# Accents sit in two extra rows above the capital.
ACCENTS: dict[str, tuple[str, list[str]]] = {
    "Á": ("A", ["...#.", "..#.."]),
    "É": ("E", ["...#.", "..#.."]),
    "Í": ("I", ["...#.", "..#.."]),
    "Ó": ("O", ["...#.", "..#.."]),
    "Ú": ("U", ["...#.", "..#.."]),
    "Ö": ("O", [".....", ".#.#."]),
    "Ü": ("U", [".....", ".#.#."]),
    "Ő": ("O", [".#.#.", "#.#.."]),
    "Ű": ("U", [".#.#.", "#.#.."]),
}
BLANK2 = [".....", "....."]

MARGIN, PX = 100, 4  # left margin in pixels; pixels per font dot
SCAN_W, SCAN_H = 1240, 1754  # A4 at 150 dpi
SCAN_LINES = [
    "A SZKENNELT OLDAL MAGYAR ÉS ANGOL",
    "SZÖVEGET TARTALMAZ.",
    "AZ ŐRZŐ ÉS A TŰZOLTÓ A KÖZPONTI",
    "ÉPÜLETBEN DOLGOZIK.",
    "",
    "THIS PAGE WAS SCANNED. THE LETTERS",
    "ARE PIXELS ONLY.",
    "THE FEE IS 4,780 FORINT PER MONTH",
    "FROM 2026-03-01.",
]
PICTURE_LINES = ["NYITVATARTÁS: HÉTFŐ-PÉNTEK 8-16", "OPENING HOURS: MONDAY-FRIDAY 8-16"]
PICTURE_W, PICTURE_H, PICTURE_PX = 500, 110, 2
MIXED_TEXT = [
    "Visitor information",
    "The reception desk is on the ground floor.",
    "The sign at the entrance shows the hours.",
]
MIXED: dict[int, dict[str, Any]] = {
    1: {"kind": "scan", "text_layer": [], "image_text": [line for line in SCAN_LINES if line]},
    2: {"kind": "text_and_picture", "text_layer": MIXED_TEXT, "image_text": PICTURE_LINES},
    3: {"kind": "no_text", "text_layer": [], "image_text": []},
}


def glyph(ch: str) -> list[str]:
    if ch in ACCENTS:
        letter, accent = ACCENTS[ch]
        return [*accent, *GLYPHS[letter]]
    return [*BLANK2, *GLYPHS[ch]]


def draw_lines(lines: list[str], width: int, height: int, left: int, top: int, px: int = PX) -> bytes:
    """A 1-bit image, 1 = white, capitals at ``px`` pixels per dot; rows byte aligned."""
    stride = (width + 7) // 8
    rows = [bytearray(b"\xff" * stride) for _ in range(height)]
    pitch = 9 * px + 4 * px  # a line: two accent rows, seven letter rows, a gap
    for n, line in enumerate(lines):
        for i, ch in enumerate(line):
            cells = glyph(ch)
            for gy, cells_row in enumerate(cells):
                for gx, dot in enumerate(cells_row):
                    if dot != "#":
                        continue
                    for dy in range(px):
                        y = top + n * pitch + gy * px + dy
                        for dx in range(px):
                            x = left + i * 6 * px + gx * px + dx
                            if y < height and x < width:
                                rows[y][x // 8] &= ~(0x80 >> (x % 8)) & 0xFF
    return b"".join(bytes(r) for r in rows)


def run_length(data: bytes) -> bytes:
    """PackBits (the PDF RunLengthDecode filter): fixed rules, so the output never depends on a library."""
    out = bytearray()
    i, n = 0, len(data)
    while i < n:
        run = 1
        while i + run < n and run < 128 and data[i + run] == data[i]:
            run += 1
        if run >= 2:
            out += bytes([257 - run, data[i]])
            i += run
            continue
        j = i
        while j < n and j - i < 128 and not (j + 1 < n and data[j] == data[j + 1]):
            j += 1
        out += bytes([j - i - 1]) + data[i:j]
        i = j
    out.append(128)
    return bytes(out)


def image_object(width: int, height: int, pixels: bytes) -> bytes:
    data = run_length(pixels)
    return (
        b"<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceGray "
        b"/BitsPerComponent 1 /Filter /RunLengthDecode /Length %d >>\nstream\n%s\nendstream"
    ) % (
        width,
        height,
        len(data),
        data,
    )


# --- objects ---


def stream(data: bytes, extra: bytes = b"") -> bytes:
    return b"<< %s/Length %d >>\nstream\n%s\nendstream" % (extra, len(data), data)


def pdf_string(text: str) -> bytes:
    return b"(" + base.escape(base.encode(text)) + b")"


def op(font: str, x: float, y: float, size: int, text: str, gray: float = 0) -> bytes:
    return b"BT %g g /%s %d Tf %g %g Td (%s) Tj ET\n" % (
        gray,
        font.encode(),
        size,
        x,
        y,
        base.escape(base.encode(text)),
    )


def leader(x1: int, x2: int, y: int) -> bytes:
    return b"q [1 3] 0 d 0.6 w %g %g m %g %g l S Q\n" % (x1, y, x2, y)


def box_stream(on: bool) -> bytes:
    ops = b"0.5 w 0.5 0.5 10 10 re S\n"
    if on:
        ops += b"1.2 w 1 1 m 10 10 l S 1 10 m 10 1 l S\n"
    return stream(ops, b"/Type /XObject /Subtype /Form /BBox [0 0 11 11] ")


def label_ops(page: int, fields: list[Field]) -> bytes:
    """Labels in front of the fields; page 1 uses the font with the damaged map, hidden fields get none."""
    font = "F3" if page == 1 else "F1"
    ops = bytearray(op("F3" if page == 1 else "F2", 60, 760, 18, TITLES[page]))
    for f in fields:
        if not f.visible:
            continue
        x, y = f.rect[0], f.rect[1]
        label = f.label
        ops += op(font, 60, y + (4 if f.kind == "text" else 1), 11, label)
        if page == 1:
            width = len(label) * 6 + 66
            ops += leader(width, x - 8, y + (2 if f.kind == "text" else 0))
        if f.mark:
            ops += b"q 1.2 w %d %d m %d %d l S %d %d m %d %d l S Q\n" % (
                x + 1,
                y + 1,
                x + 10,
                y + 10,
                x + 1,
                y + 10,
                x + 10,
                y + 1,
            )
    return bytes(ops)


def page_four() -> bytes:
    ops = bytearray(op("F3", 60, 760, 18, TITLES[4]))
    for i, line in enumerate(PAGE4_BODY):
        ops += op("F3", 60, 700 - i * 22, 12, line)
    return bytes(ops) + op("F3", 60, 600, 12, LOST, LIGHT)


def build_form() -> bytes:
    objects: dict[int, bytes] = {}
    counter = [7]

    def new(body: bytes) -> int:
        counter[0] += 1
        objects[counter[0]] = body
        return counter[0]

    font = b"<< /Type /Font /Subtype /Type1 /BaseFont /%s /Encoding /WinAnsiEncoding >>"
    objects[3], objects[4] = font % b"Helvetica", font % b"Helvetica-Bold"
    objects[5] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding 7 0 R /ToUnicode 6 0 R >>"
    objects[6] = stream(broken.damaged_cmap())
    objects[7] = b"<< /Type /Encoding /BaseEncoding /WinAnsiEncoding >>"
    page_ids = [new(b"") for _ in range(4)]
    on, off = new(box_stream(True)), new(box_stream(False))
    annots: dict[int, list[int]] = {n: [] for n in range(1, 5)}
    top: list[int] = []
    groups: dict[str, list[int]] = {}
    for f in FIELDS:
        x1, y1, x2, y2 = f.rect
        rect = b"/Rect [%d %d %d %d] /P %d 0 R" % (x1, y1, x2, y2, page_ids[f.page - 1])
        if f.kind == "text":
            ap = stream(
                b"/Tx BMC q BT /Helv 10 Tf 0 g 3 6 Td %s Tj ET Q EMC" % pdf_string(f.value),
                b"/Type /XObject /Subtype /Form /BBox [0 0 %d %d] /Resources << /Font << /Helv 3 0 R >> >> "
                % (x2 - x1, y2 - y1),
            )
            body = (
                b"<< /Type /Annot /Subtype /Widget /FT /Tx /T %s /V %s /DA (/Helv 10 Tf 0 g) /F %d %s "
                b"/MK << /BC [0] >> /AP << /N %d 0 R >> >>"
                % (pdf_string(f.name), pdf_string(f.value), 4 if f.visible else 2, rect, new(ap))
            )
            number = new(body)
            top.append(number)
        elif f.kind == "box":
            value = b"/V /%s " % f.value.encode() if f.value else b""
            number = new(
                b"<< /Type /Annot /Subtype /Widget /FT /Btn /T %s %s/AS /%s /F 4 %s "
                b"/AP << /N << /Yes %d 0 R /Off %d 0 R >> >> >>"
                % (pdf_string(f.name), value, f.appearance.encode(), rect, on, off)
            )
            top.append(number)
        else:  # radio kid: no /V of its own, the value is on the parent
            state = b"Yes" if f.name == "g_yes" else b"No"
            number = new(
                b"<< /Type /Annot /Subtype /Widget /AS /%s /F 4 %s /Parent PARENT 0 R "
                b"/AP << /N << /%s %d 0 R /Off %d 0 R >> >> >>"
                % (b"Off" if f.appearance == "Off" else state, rect, state, on, off)
            )
            groups.setdefault(f.group, []).append(number)
        annots[f.page].append(number)
    for name, kids in groups.items():
        parent = new(
            b"<< /FT /Btn /Ff 49152 /T %s /V /Yes /Kids [%s] >>"
            % (pdf_string(name), b" ".join(b"%d 0 R" % k for k in kids))
        )
        for k in kids:
            objects[k] = objects[k].replace(b"PARENT", b"%d" % parent)
        top.append(parent)
    objects[1] = (
        b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [%s] /DA (/Helv 10 Tf 0 g) "
        b"/DR << /Font << /Helv 3 0 R >> >> >> >>"
    ) % b" ".join(b"%d 0 R" % n for n in top)
    objects[2] = b"<< /Type /Pages /Kids [%s] /Count 4 >>" % b" ".join(b"%d 0 R" % p for p in page_ids)
    for n, pid in enumerate(page_ids, start=1):
        content = page_four() if n == 4 else label_ops(n, [f for f in FIELDS if f.page == n])
        objects[pid] = (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Contents %d 0 R /Annots [%s] "
            b"/Resources << /Font << /F1 3 0 R /F2 4 0 R /F3 5 0 R >> >> >>"
            % (base.PAGE_W, base.PAGE_H, new(stream(content)), b" ".join(b"%d 0 R" % a for a in annots[n]))
        )
    return base.assemble(objects)


def build_mixed() -> bytes:
    objects: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R 4 0 R 5 0 R] /Count 3 >>",
        6: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        7: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
    }
    box = b"/MediaBox [0 0 %d %d] /Resources << /Font << /F1 6 0 R /F2 7 0 R >> " % (base.PAGE_W, base.PAGE_H)
    objects[3] = b"<< /Type /Page /Parent 2 0 R %s/XObject << /Im1 8 0 R >> >> /Contents 9 0 R >>" % box
    objects[4] = b"<< /Type /Page /Parent 2 0 R %s/XObject << /Im1 10 0 R >> >> /Contents 11 0 R >>" % box
    objects[5] = b"<< /Type /Page /Parent 2 0 R %s>> /Contents 12 0 R >>" % box
    objects[8] = image_object(SCAN_W, SCAN_H, draw_lines(SCAN_LINES, SCAN_W, SCAN_H, MARGIN, 140))
    objects[9] = stream(b"q %d 0 0 %d 0 0 cm /Im1 Do Q\n" % (base.PAGE_W, base.PAGE_H))
    objects[10] = image_object(
        PICTURE_W, PICTURE_H, draw_lines(PICTURE_LINES, PICTURE_W, PICTURE_H, 12, 10, PICTURE_PX)
    )
    ops = bytearray(base.text_op(60, 760, 18, "Visitor information", bold=True))
    for i, line in enumerate(MIXED_TEXT[1:]):
        ops += base.text_op(60, 720 - i * 18, 11, line)
    ops += b"q 250 0 0 55 300 640 cm /Im1 Do Q\n0.5 w 300 640 250 55 re S\n"
    objects[11] = stream(bytes(ops))
    objects[12] = stream(b"0.5 w 100 300 395 240 re S 100 300 m 495 540 l S 100 540 m 495 300 l S\n")
    return base.assemble(objects)


def main(argv: list[str]) -> int:
    form, mixed = (Path(argv[0]), Path(argv[1])) if len(argv) >= 2 else (FORM_OUTPUT, MIXED_OUTPUT)
    form.write_bytes(build_form())
    mixed.write_bytes(build_mixed())
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
