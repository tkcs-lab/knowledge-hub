"""Write the table self-test PDF (plan 154, 3.7): 18 sound pages with the table layouts of issue 154.

Standard library only and deterministic: the committed ``src/kh_convert/selftest-tables.pdf`` must equal a
fresh run (tests/unit/test_selftest_pdf.py). Usage: ``python scripts/make_tables_pdf.py [output.pdf]``.
The text is invented. Page numbers matter: ``kh_convert.selftest.check_tables`` names them.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import make_selftest_pdf as base  # noqa: E402

DEFAULT_OUTPUT = Path(__file__).resolve().parent.parent / "src" / "kh_convert" / "selftest-tables.pdf"
# wide tables, converted with the smallest chunk budget so that they are cut by columns and within rows
WIDE_OUTPUT = DEFAULT_OUTPUT.with_name("selftest-wide.pdf")
LEFT, ROW = 60, 22

FEE_HEAD = ["Code", "Procedure", "Annual fee", "Monthly fee"]
FEE_WIDTHS = [60, 200, 100, 100]
FEES = [
    [f"C{i:03d}", f"Procedure number {i}", str(1000 + i * 7), "" if i % 5 == 0 else str(80 + i)]
    for i in range(1, 61)
]
WORDS = ["Knee", "Hip", "Wrist", "Ankle", "Elbow", "Shoulder", "Finger", "Heel", "Neck", "Back"]
KINDS = ["repair", "scan", "brace"]
LIST = [[f"{w} {k}", f"{w} group"] for k in KINDS for w in WORDS] * 2


def rules(x: float, y: float, widths: list[int], rows: int, merged: tuple[int, ...] = ()) -> bytes:
    """The grid of a table; a row in ``merged`` has no inner vertical rules: it is one cell."""
    ops = bytearray(b"0.5 w\n")
    for i in range(rows + 1):
        ops += b"%g %g m %g %g l S\n" % (x, y - i * ROW, x + sum(widths), y - i * ROW)
    edge = x
    for n, width in enumerate([0, *widths]):
        edge += width
        outer = n in (0, len(widths))
        for i in range(rows):
            if outer or i not in merged:
                ops += b"%g %g m %g %g l S\n" % (edge, y - i * ROW, edge, y - (i + 1) * ROW)
    return bytes(ops)


def cells(x: float, y: float, widths: list[int], rows: list[list[str]], bold: int) -> bytes:
    ops = bytearray()
    for r, row in enumerate(rows):
        left = x
        for c, text in enumerate(row):
            if text:
                ops += base.text_op(left + 5, y - r * ROW - ROW + 7, 10, text, bold=r < bold)
            left += widths[c]
    return bytes(ops)


def table(
    rows: list[list[str]],
    widths: list[int],
    y: float = 700,
    x: float = LEFT,
    bold: int = 1,
    merged: tuple[int, ...] = (),
) -> bytes:
    return rules(x, y, widths, len(rows), merged) + cells(x, y, widths, rows, bold)


def title(text: str) -> bytes:
    return base.text_op(LEFT, 770, 16, text, bold=True)


def amounts() -> bytes:
    rows = [
        ["Item", "Prior amount (EUR)", "New amount (EUR)", "Effective"],
        ["Base fee", "1 200", "1 350", "2026-01-01"],
        ["Service fee", "", "85", "2026-02-01"],
        ["Discount", "40", "", ""],
        ["Total", "1 160", "1 435", "2026-02-01"],
    ]
    intro = base.text_op(LEFT, 740, 11, "The amounts below change as shown.")
    return title("Adjustment notice") + intro + table(rows, [110, 120, 120, 100])


def premiums() -> bytes:
    rows = [
        ["Policy", "Annual premium", "Monthly instalment", "Start date", "First due"],
        ["Alpha", "2 400", "200", "2026-03-01", "2026-03-15"],
        ["Beta", "3 600", "300", "2026-04-01", "2026-04-15"],
        ["Gamma", "1 800", "150", "2026-05-01", "2026-05-15"],
    ]
    return title("Premium schedule") + table(rows, [80, 95, 110, 90, 90])


def merged() -> bytes:
    widths, y = [100, 90, 90, 90, 90], 700
    rows = [["Alpha", "2 400", "200", "2 520", "210"], ["Beta", "3 600", "300", "3 780", "315"]]
    ops = bytearray(title("Merged headings") + rules(LEFT, y - 2 * ROW, widths, 2))
    ops += b"%g %g m %g %g l S\n" % (LEFT, y, LEFT + 460, y)
    ops += b"%g %g m %g %g l S\n" % (LEFT + 100, y - ROW, LEFT + 460, y - ROW)
    for edge in (0, 100, 280, 460):
        ops += b"%g %g m %g %g l S\n" % (LEFT + edge, y, LEFT + edge, y - 2 * ROW)
    for edge in (190, 370):
        ops += b"%g %g m %g %g l S\n" % (LEFT + edge, y - ROW, LEFT + edge, y - 2 * ROW)
    ops += base.text_op(LEFT + 5, y - 29, 10, "Policy", bold=True)
    ops += base.text_op(LEFT + 170, y - 15, 10, "Prior", bold=True)
    ops += base.text_op(LEFT + 355, y - 15, 10, "New", bold=True)
    for x, text in ((105, "Annual"), (195, "Monthly"), (285, "Annual"), (375, "Monthly")):
        ops += base.text_op(LEFT + x, y - 37, 10, text, bold=True)
    return bytes(ops) + cells(LEFT, y - 2 * ROW, widths, rows, 0)


def benefits(drawn: bool) -> bytes:
    rows = [
        ["Option", "Selected", "Sum insured", "Premium"],
        ["Dental basic", "[X]", "500 000", "12"],
        ["Dental plus", "[ ]", "", ""],
        ["Travel", "[ ]", "900 000", "20"],
        ["Accident", "[X]", "750 000", "15"],
    ]
    if not drawn:
        rows.append(["Vision", "", "", ""])  # a row with a name only is a benefit, not a group
    if not drawn:
        return title("Selectable benefits") + table(rows, [130, 80, 110, 100])
    blank = [rows[0], *([r[0], "", *r[2:]] for r in rows[1:])]
    ops = bytearray(title("Drawn boxes") + table(blank, [130, 80, 110, 100]))
    for r, row in enumerate(rows[1:], start=1):
        x, y = 220, 700 - r * ROW - 17
        ops += b"%g %g 11 11 re S\n" % (x, y)
        if row[1] == "[X]":
            ops += b"1.2 w %g %g m %g %g l S " % (x, y, x + 11, y + 11)
            ops += b"%g %g m %g %g l S 0.5 w\n" % (x, y + 11, x + 11, y)
    return bytes(ops)


def groups() -> bytes:
    rows = [
        ["Code", "Procedure", "Class"],
        ["Group A: surgery", "", ""],
        ["A10", "Knee repair", "3"],
        ["A11", "Hip repair", "4"],
        ["Group B: dental", "", ""],
        ["B20", "Crown", "2"],
        ["B21", "Bridge", "2"],
    ]
    return title("Classification list") + table(rows, [90, 220, 80], merged=(1, 4))


def side_groups() -> bytes:
    rows = [
        ["Group", "Code", "Procedure"],
        ["Surgery", "A10", "Knee repair"],
        ["", "A11", "Hip repair"],
        ["Dental", "B20", "Crown"],
        ["", "B21", "Bridge"],
    ]
    return title("Side groups") + table(rows, [100, 80, 220])


def two_lists() -> bytes:
    first = [["Code", "Procedure"], ["A10", "Knee repair"], ["A11", "Hip repair"], ["A12", "Wrist repair"]]
    second = [["Code", "Procedure"], ["B20", "Crown"], ["B21", "Bridge"], ["B22", "Implant"]]
    heads = base.text_op(60, 735, 12, "Surgery", bold=True) + base.text_op(320, 735, 12, "Dental", bold=True)
    lists = table(first, [60, 150], y=725) + table(second, [60, 150], y=725, x=320)
    return title("Two lists side by side") + heads + lists


def limits() -> bytes:
    rows = [
        ["Substance", "Measured", "Limit"],
        ["Lead", "<LOQ", "5"],
        ["Zinc", "7", ">10"],
        ["Iron", "12", "40"],
    ]
    intro = base.text_op(LEFT, 740, 11, "Values <LOQ are left blank.")
    return title("Laboratory limits") + intro + table(rows, [120, 100, 100])


def independent(second: bool) -> bytes:
    """Two tables of their own at the same place on consecutive pages, with numbers as headings."""
    if second:
        rows = [["Region", "300", "400"], ["North", "7", "8"], ["South", "9", "10"]]
        return table(rows, [120, 100, 100], y=780)
    rows = [["Band", "100", "200"], ["Low", "1", "2"], ["High", "3", "4"]]
    return title("Band table") + table(rows, [120, 100, 100], y=740)


def square(x: float, y: float, inside: str) -> bytes:
    """A drawn 11 pt square with its lower left corner at x, y."""
    ops = b"%g %g 11 11 re S\n" % (x, y)
    if inside == "cross":
        ops += b"1.2 w %g %g m %g %g l S " % (x, y, x + 11, y + 11)
        ops += b"%g %g m %g %g l S 0.5 w\n" % (x, y + 11, x + 11, y)
    elif inside == "dot":
        ops += b"%g %g 3 3 re f\n" % (x + 4, y + 4)
    elif inside == "full":
        ops += b"%g %g 11 11 re f\n" % (x, y)
    elif inside:
        ops += base.text_op(x + 3, y + 2, 8, inside)
    return ops


def box_checks() -> bytes:
    widths = [130, 90, 90]
    names = ["Pair", "Boxed number", "Dotted box", "Box with word", "Full box", "Far box"]
    rows = [["Item", "First", "Second"], *([n, "", ""] for n in names)]
    ops = bytearray(title("Box checks") + table(rows, widths))

    def at(row: int, column: int, inside: str, shift: int = 8) -> bytes:
        return square(LEFT + sum(widths[:column]) + shift, 700 - row * ROW - 17, inside)

    ops += at(1, 1, "cross") + at(1, 2, "")
    ops += at(2, 1, "7") + at(3, 1, "dot") + at(5, 1, "full")
    ops += at(4, 1, "") + base.text_op(LEFT + 155, 700 - 4 * ROW - ROW + 7, 10, "Yes")
    ops += at(6, 1, "cross", shift=70)  # outside every text of its column: not to be given to a cell
    return bytes(ops)


def fees(first: bool, repeat: bool) -> bytes:
    if first:
        return title("Fee list") + table([FEE_HEAD, *FEES[:29]], FEE_WIDTHS, y=740)
    if repeat:
        return table([FEE_HEAD, *FEES[29:]], FEE_WIDTHS, y=780)
    return table(FEES[29:], FEE_WIDTHS, y=780, bold=0)


def words(first: bool) -> bytes:
    if first:
        rows = [["Procedure", "Class"], *LIST[:29]]
        return title("Procedure classes") + table(rows, [220, 200], y=740)
    return table(LIST[29:59], [220, 200], y=780, bold=0)


def pages() -> list[bytes]:
    return [
        amounts(), premiums(), merged(), benefits(False), benefits(True),
        groups(), side_groups(), two_lists(), limits(),
        fees(True, True), fees(False, True), fees(True, False), fees(False, False),
        words(True), words(False), independent(False), independent(True), box_checks(),
    ]  # fmt: skip


SIDE_CODES = [["A", "Knee"], ["B", "Hip"], ["C", "Wrist"]]
SIDE_WORK = ["ligament repair", "joint replacement", "tendon surgery", "bone fixation", "cast removal"]


def side_rows() -> list[list[str]]:
    """Five rows of three lists side by side: code and procedure, code and procedure, code and procedure."""
    return [
        [cell for code, part in SIDE_CODES for cell in (f"{code}{i + 10}", f"{part} {work}")]
        for i, work in enumerate(SIDE_WORK)
    ]


def side_by_side(headings: list[str], name: str) -> bytes:
    widths = [40, 125] * 3
    return title(name) + table([headings, *side_rows()], widths, x=50)


LONG_WORDS = [f"condition{i:02d}" for i in range(1, 61)]
HEAD_WORDS = [f"heading{i:02d}" for i in range(1, 25)]
# many tokens in few characters: a heading too long for a chunk that Docling still takes as a heading
HEAD_CODES = ["K7Q9-Z2X4 V8J3-W5P1 M6R2-T9B8 H4N7-C3D5", "F1G6-Y8L2 S9A3-E7U4 Q2W8-R5I6 B1D9-K3J7"]
TERMS = [["T1", "standard"], ["T2", "extended"], ["T3", "reduced"], ["T4", "waived"]]


def tall_cell_table(name: str, head: list[str], rows: list[list[str]]) -> bytes:
    """Two columns; the first row, and a row whose second text has line breaks, are as tall as they need."""
    widths = [70, 420]
    ops = bytearray(title(name) + b"0.5 w\n")
    y, edges = 700, [700]
    for r, (code, text) in enumerate([head, *rows]):
        lines = text.split("\n")
        ops += base.text_op(LEFT + 5, y - 13, 10, code, bold=r == 0)
        for n, part in enumerate(lines):
            ops += base.text_op(LEFT + widths[0] + 5, y - 13 * (n + 1), 10, part, bold=r == 0)
        y -= max(ROW, 13 * len(lines) + 8)
        edges.append(y)
    for edge in edges:
        ops += b"%g %g m %g %g l S\n" % (LEFT, edge, LEFT + sum(widths), edge)
    for x in (LEFT, LEFT + widths[0], LEFT + sum(widths)):
        ops += b"%g %g m %g %g l S\n" % (x, edges[0], x, edges[-1])
    return bytes(ops)


def lines_of(words_: list[str]) -> str:
    return "\n".join(" ".join(words_[i : i + 6]) for i in range(0, len(words_), 6))


def wide_pages() -> list[bytes]:
    same = ["Code", "Procedure"] * 3
    other = ["Surg", "Operation", "Dent", "Treatment", "Optic", "Service"]
    return [
        side_by_side(same, "Lists side by side"),
        tall_cell_table("Long heading", ["Code", "\n".join(HEAD_CODES)], TERMS),
        side_by_side(other, "Named lists"),
        tall_cell_table("Long row", ["Code", "Conditions"], [["L1", lines_of(LONG_WORDS)], ["L2", "none"]]),
        tall_cell_table("Tall first row", ["Code", lines_of(HEAD_WORDS)], TERMS),
    ]


def build(content: list[bytes] | None = None) -> bytes:
    content = pages() if content is None else content
    count = len(content)
    kids = b" ".join(b"%d 0 R" % (5 + i) for i in range(count))
    font = b"<< /Type /Font /Subtype /Type1 /BaseFont /%s /Encoding /WinAnsiEncoding >>"
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, count),
        3: font % b"Helvetica",
        4: font % b"Helvetica-Bold",
    }
    for i, ops in enumerate(content):
        objects[5 + i] = (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents %d 0 R "
            b"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> >>" % (5 + count + i)
        )
        objects[5 + count + i] = b"<< /Length %d >>\nstream\n%s\nendstream" % (len(ops), ops)
    return base.assemble(objects)


def main(argv: list[str]) -> int:
    output = Path(argv[0]) if argv else DEFAULT_OUTPUT
    output.write_bytes(build())
    wide = Path(argv[1]) if len(argv) > 1 else WIDE_OUTPUT if not argv else None
    if wide is not None:
        wide.write_bytes(build(wide_pages()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
