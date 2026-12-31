"""Write the layout self-test PDF (plan 163, 3.9): 23 sound pages for the failure classes D1 to D12.

Standard library only and deterministic: the committed ``src/kh_convert/selftest-layout.pdf`` must equal a
fresh run (tests/unit/test_layout_corpus.py). Usage: ``python scripts/make_layout_pdf.py [output.pdf]``.
The text is invented. Every page is built together with its exact truth (cells, spans, headings, controls and
label-value pairs), so ``tests/support/layout_truth.py`` reads the truth from ``PAGES`` and cannot drift.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

import make_selftest_pdf as base  # noqa: E402
import make_tables_pdf as tb  # noqa: E402

DEFAULT_OUTPUT = Path(__file__).resolve().parent.parent / "src" / "kh_convert" / "selftest-layout.pdf"
LEFT, ROW = tb.LEFT, tb.ROW


class Page(NamedTuple):
    ops: bytes
    d_class: str
    truth: dict[str, Any]


def table_truth(
    head: list[list[str]], rows: list[list[str]], spans: list[dict[str, Any]] | None = None, **extra: Any
) -> dict[str, Any]:
    return {"head": head, "rows": rows, "spans": spans or [], "groups": [], "scope": "", "unit": "", **extra}


def truth(**parts: Any) -> dict[str, Any]:
    return {
        "headings": [],
        "not_headings": [],
        "tables": [],
        "controls": [],
        "pairs": [],
        "layer": [],
        **parts,
    }


def op(x: float, y: float, text: str, size: int = 10, bold: bool = False) -> bytes:
    return base.text_op(x, y, size, text, bold=bold)


# --- backgrounds under a table ---


def dots(x: float, y: float, w: float, h: float) -> bytes:
    ops = bytearray(b"q 0.6 g\n")
    for gx in range(0, int(w), 7):
        for gy in range(0, int(h), 7):
            ops += b"%g %g 1.4 1.4 re f\n" % (x + gx + 2, y - gy - 4)
    return bytes(ops) + b"Q\n"


def hatch(x: float, y: float, w: float, h: float, step: int, gray: float, both: bool) -> bytes:
    ops = bytearray(b"q %g %g %g %g re W n %g G 0.6 w\n" % (x, y - h, w, h, gray))
    for k in range(-int(h), int(w), step):
        ops += b"%g %g m %g %g l S\n" % (x + k, y - h, x + k + h, y)
        if both:
            ops += b"%g %g m %g %g l S\n" % (x + k, y, x + k + h, y - h)
    return bytes(ops) + b"Q\n"


def indexation(n: int) -> Page:
    head = [["Year", "Index", "Factor"]]
    rows = [[str(2020 + i), f"{100 + n * 3 + i * 2}.{i + n}", f"1.{n}{i:02d}"] for i in range(5)]
    widths = [90, 100, 100]
    height = ROW * 6
    back = (
        dots(LEFT, 700, sum(widths), height),
        hatch(LEFT, 700, sum(widths), height, 6, 0.6, both=True),
        hatch(LEFT, 700, sum(widths), height, 4, 0.45, both=True),
    )[n - 1]
    names = ["dots", "cross-hatch", "dark hatch"]
    ops = tb.title("Indexation table") + op(LEFT, 740, f"Background: {names[n - 1]}.", 11)
    ops += back + tb.table([*head, *rows], widths)
    return Page(ops, "D1", truth(headings=["Indexation table"], tables=[table_truth(head, rows)]))


# --- pages 4 to 8 ---


def adjacent_stacked() -> Page:
    a_head, a_rows = [["Code", "Name", "Class"]], [["A1", "Knee", "3"], ["A2", "Hip", "4"]]
    b_head, b_rows = (
        [["Region", "Rate", "Cap", "Note"]],
        [["North", "7", "90", "none"], ["South", "9", "80", "none"]],
    )
    ops = tb.title("Adjacent tables") + tb.table([*a_head, *a_rows], [90, 120, 80])
    ops += tb.table([*b_head, *b_rows], [90, 80, 80, 80], y=700 - 3 * ROW)
    tables = [table_truth(a_head, a_rows), table_truth(b_head, b_rows)]
    return Page(ops, "D3", truth(headings=["Adjacent tables"], tables=tables))


def adjacent_side() -> Page:
    a_head, a_rows = [["Code", "Name"]], [["A1", "Knee"], ["A2", "Hip"]]
    b_head, b_rows = [["Region", "Rate", "Cap"]], [["North", "7", "90"], ["South", "9", "80"]]
    ops = tb.title("Tables side by side") + tb.table([*a_head, *a_rows], [80, 100])
    ops += tb.table([*b_head, *b_rows], [70, 60, 60], x=LEFT + 180)
    tables = [table_truth(a_head, a_rows), table_truth(b_head, b_rows)]
    return Page(ops, "D3", truth(headings=["Tables side by side"], tables=tables))


def no_control() -> Page:
    head, rows = (
        [["Option", "Included", "Note"]],
        [["Basic", "", "standard"], ["Plus", "Yes", "extra"], ["Max", "", ""]],
    )
    widths = [100, 100, 120]
    ops = tb.title("Options on a pattern") + dots(LEFT, 700, sum(widths), ROW * 4)
    ops += tb.table([*head, *rows], widths)
    return Page(ops, "D5", truth(headings=["Options on a pattern"], tables=[table_truth(head, rows)]))


OFFER_HEAD = [["Item", "Quantity", "Price"]]
OFFER_ROWS = [
    ["Chair", "4", "400"],
    ["Table", "1", "200"],
    ["Option: delivery", "", ""],
    ["Subtotal", "", "600"],
]


def offer(ruled: bool) -> Page:
    widths = [130, 80, 80]
    rows = [*OFFER_HEAD, *OFFER_ROWS]
    ops = tb.title("Offer" if ruled else "Offer, unruled")
    ops += tb.table(rows, widths) if ruled else tb.cells(LEFT, 700, widths, rows, 1)
    name = "Offer" if ruled else "Offer, unruled"
    return Page(ops, "D6", truth(headings=[name], tables=[table_truth(OFFER_HEAD, OFFER_ROWS)]))


# --- pages 9 to 13 ---


def vertical_groups() -> Page:
    widths = [50, 80, 190, 60]
    head = [["Group", "Code", "Procedure", "Class"]]
    rows = [
        ["Surgery", "A10", "Knee repair", "3"],
        ["", "A11", "Hip repair", "4"],
        ["", "A12", "Wrist repair", "3"],
        ["Dental", "B20", "Crown", "2"],
        ["", "B21", "Bridge", "2"],
        ["", "B22", "Implant", "5"],
    ]
    x, y, total = LEFT, 700, sum(widths)
    ops = bytearray(tb.title("Vertical group labels") + b"0.5 w\n")
    for i in range(8):
        left = x + (widths[0] if i in (2, 3, 5, 6) else 0)
        ops += b"%g %g m %g %g l S\n" % (left, y - i * ROW, x + total, y - i * ROW)
    edge = x
    for w in (0, *widths):
        edge += w
        ops += b"%g %g m %g %g l S\n" % (edge, y, edge, y - 7 * ROW)
    ops += tb.cells(x, y, widths, head, 1)
    ops += tb.cells(x + widths[0], y - ROW, widths[1:], [r[1:] for r in rows], 0)
    for label, row in (("Surgery", 0), ("Dental", 3)):
        ops += b"BT /F2 9 Tf 0 1 -1 0 %g %g Tm (%s) Tj ET\n" % (
            x + 30,
            y - (row + 4) * ROW + 12,
            label.encode(),
        )
    spans = [
        {"label": "Surgery", "row": 0, "col": 0, "rows": 3},
        {"label": "Dental", "row": 3, "col": 0, "rows": 3},
    ]
    return Page(
        bytes(ops), "D7", truth(headings=["Vertical group labels"], tables=[table_truth(head, rows, spans)])
    )


MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def payments() -> Page:
    head = [["Month", "Due", "Paid"]]
    rows = [
        [m, "250", "" if m == "Aug" else "250"] for m in MONTHS
    ]  # August is a true blank: nothing was paid
    ops = tb.title("Monthly payments") + tb.table([*head, *rows], [90, 90, 90], y=740)
    return Page(ops, "D4", truth(headings=["Monthly payments"], tables=[table_truth(head, rows)]))


BOX_ROWS = [["Dental basic", "500 000"], ["Dental plus", ""], ["Travel", "900 000"], ["Accident", "750 000"]]
BOX_STATES = ["selected", "unselected", "selected", "unselected"]


def drawn_boxes() -> Page:
    head = [["Option", "Selected", "Sum insured"]]
    rows = [[a, "", b] for a, b in BOX_ROWS]
    widths = [130, 80, 110]
    ops = bytearray(tb.title("Drawn check boxes") + tb.table([*head, *rows], widths))
    for r, state in enumerate(BOX_STATES, start=1):
        ops += tb.square(LEFT + 130 + 33, 700 - r * ROW - 17, "cross" if state == "selected" else "")
    controls = [{"label": a, "state": s} for (a, _), s in zip(BOX_ROWS, BOX_STATES, strict=True)]
    return Page(
        bytes(ops),
        "D8",
        truth(headings=["Drawn check boxes"], tables=[table_truth(head, rows)], controls=controls),
    )


TYPED = ["[x]", "[ ]", "(x)", "( )"]


def typed_signs() -> Page:
    head = [["Option", "Selected", "Sum insured"]]
    rows = [[a, sign, b] for (a, b), sign in zip(BOX_ROWS, TYPED, strict=True)]
    ops = tb.title("Typed signs") + tb.table([*head, *rows], [130, 80, 110])
    controls = [
        {"label": a, "state": "selected" if "x" in s else "unselected"}
        for (a, _), s in zip(BOX_ROWS, TYPED, strict=True)
    ]
    return Page(
        ops, "D9", truth(headings=["Typed signs"], tables=[table_truth(head, rows)], controls=controls)
    )


FEES = [
    ("Monthly fee", "45.00", "per month"),
    ("Annual fee", "480.00", "per year"),
    ("Set-up fee", "120.00", "once"),
    ("Late fee", "15.00", "per reminder"),
    ("Card fee", "3.50", "per month"),
    ("Transfer fee", "0.30", "per transfer"),
]


def labelled_values() -> Page:
    ops = bytearray(
        tb.title("Charges") + op(LEFT, 735, "Label", bold=True) + op(260, 735, "Value (EUR)", bold=True)
    )
    ops += op(360, 735, "Period", bold=True)
    for i, (label, value, period) in enumerate(FEES):
        y = 712 - i * 20
        ops += op(LEFT, y, label) + op(260, y, value) + op(360, y, period)
    pairs = [{"label": a, "period": p, "value": v} for a, v, p in FEES]
    return Page(bytes(ops), "D10", truth(headings=["Charges"], pairs=pairs))


# --- pages 14 to 18 ---

ITEM_HEAD = [["Code", "Item", "Amount"]]
ITEMS = [[f"K{i:02d}", f"Item number {i}", str(100 + i * 11)] for i in range(1, 24)]


def continued(first: bool) -> Page:
    widths = [60, 160, 80]
    if first:
        rows = ITEMS[:17]
        ops = tb.title("Item list") + tb.table([*ITEM_HEAD, *rows], widths, y=740)
        return Page(ops, "D3", truth(headings=["Item list"], tables=[table_truth(ITEM_HEAD, rows)]))
    rows = ITEMS[17:]
    other_head, other_rows = [["Region", "Rate"]], [["North", "7"], ["South", "9"]]
    ops = tb.table([*ITEM_HEAD, *rows], widths, y=780)
    ops += tb.table([*other_head, *other_rows], [100, 80], y=780 - 7 * ROW)
    tables = [table_truth(ITEM_HEAD, rows), table_truth(other_head, other_rows)]
    return Page(ops, "D3", truth(tables=tables))


def progressive() -> Page:
    head = [["Band", "Rate", "Band", "Rate", "Band", "Rate", "Band", "Rate", "Band", "Rate"]]
    rows = [[v for p in range(5) for v in pair(r * 5 + p + 1)] for r in range(15)]
    ops = tb.title("Progressive rates") + tb.table([*head, *rows], [52] * 10, y=740, x=40)
    pairs = [
        {
            "label": f"Band {r * 5 + p + 1:02d}",
            "period": "",
            "value": rows[r][2 * p + 1],
            "row": r,
            "col": 2 * p + 1,
        }
        for r in range(15)
        for p in range(5)
    ]
    return Page(
        ops, "D4", truth(headings=["Progressive rates"], tables=[table_truth(head, rows)], pairs=pairs)
    )


def pair(n: int) -> tuple[str, str]:
    return f"Band {n:02d}", f"{(n * 7) % 31 + 1}.{n % 10}%"


MATRIX_HEAD = [["From \\ To", "North", "East", "South", "West"]]
MATRIX_ROWS = [
    ["North", "5", "5", "-", "0"],
    ["East", "", "5", "0", "7"],
    ["South", "7", "-", "", "5"],
    ["West", "0", "7", "5", "5"],
]


def matrix() -> Page:
    ops = tb.title("Transfer matrix") + tb.table([*MATRIX_HEAD, *MATRIX_ROWS], [80, 70, 70, 70, 70])
    return Page(
        ops, "D4", truth(headings=["Transfer matrix"], tables=[table_truth(MATRIX_HEAD, MATRIX_ROWS)])
    )


def two_heading_rows() -> Page:
    head = [["", "2025", "2026"], ["Item", "EUR thousand", "EUR thousand"]]
    rows = [
        ["Operating", "", ""],
        ["Sales", "1 200", "1 350"],
        ["Costs", "900", "950"],
        ["Financing", "", ""],
        ["Interest", "40", "35"],
    ]
    widths = [130, 110, 110]
    ops = tb.title("Annual figures") + op(LEFT, 740, "Amounts in thousands, rounded.", 11)
    ops += tb.table([*head, *rows], widths, y=720, bold=2, merged=(2, 5))
    groups = [{"label": "Operating", "row": 0}, {"label": "Financing", "row": 3}]
    one = table_truth(head, rows, unit="Amounts in thousands, rounded.")
    one["groups"] = groups
    return Page(ops, "D2", truth(headings=["Annual figures"], tables=[one]))


# --- pages 19 to 23 ---

LIST_ROWS = [["A10", "Knee repair"], ["A11", "Hip repair"], ["A12", "Wrist repair"], ["B20", "Crown"]]


def label_line() -> Page:
    ops = bytearray(
        tb.title("Procedure list") + op(LEFT, 735, "Code", bold=True) + op(140, 735, "Procedure", bold=True)
    )
    for i, (code, name) in enumerate(LIST_ROWS):
        ops += op(LEFT, 712 - i * 18, code) + op(140, 712 - i * 18, name)
    one = table_truth([["Code", "Procedure"]], LIST_ROWS)
    return Page(
        bytes(ops), "D12", truth(headings=["Procedure list"], not_headings=["Code Procedure"], tables=[one])
    )


# The text layer reads 7 where the glyph is a 4 and the other way round: both are valid digits (font F3).
SWAP = str.maketrans("47", "74")
AMOUNTS = [["Rent", "1 740"], ["Heating", "280"], ["Water", "95"], ["Insurance", "1 070"]]


def swapped_digits() -> Page:
    head = [["Cost", "Amount"]]
    layer = [[a, b.translate(SWAP)] for a, b in AMOUNTS]  # what is stored in the text layer
    rows = [[a, b.translate(SWAP)] for a, b in layer]  # what is drawn
    assert rows == AMOUNTS
    ops = bytearray(
        tb.title("Cost sheet") + tb.rules(LEFT, 700, [130, 100], 5) + tb.cells(LEFT, 700, [130, 100], head, 1)
    )
    for r, (name, text) in enumerate(layer):
        y = 700 - (r + 1) * ROW - ROW + 7
        ops += op(LEFT + 5, y, name) + b"BT /F3 10 Tf %g %g Td (%s) Tj ET\n" % (LEFT + 135, y, text.encode())
    entries = [[r, 1, layer[r][1]] for r in range(4) if layer[r][1] != rows[r][1]]
    return Page(
        bytes(ops), "D11", truth(headings=["Cost sheet"], tables=[table_truth(head, rows)], layer=entries)
    )


def edition(year: int, status: str, days: str, excess: str) -> Page:
    name = f"Handling rules, edition {year}"
    period = f"edition {year} ({status})"
    ops = tb.title(name) + op(LEFT, 735, f"Status of this edition: {status}.", 11)
    ops += op(LEFT, 710, f"Maximum claim period: {days}") + op(LEFT, 690, f"Excess: {excess}")
    pairs = [
        {"label": "Maximum claim period", "period": period, "value": days},
        {"label": "Excess", "period": period, "value": excess},
    ]
    return Page(ops, "D10", truth(headings=[name], pairs=pairs))


def option_scopes() -> Page:
    head = [["Cover", "Limit", "Fee"]]
    selected, general = (
        [["Dental", "500", "12"], ["Travel", "900", "20"]],
        [["Dental", "300", "9"], ["Travel", "600", "15"]],
    )
    ops = tb.title("Options") + op(LEFT, 735, "Selected option", 12, True)
    ops += tb.table([*head, *selected], [100, 80, 80], y=725)
    ops += op(LEFT, 620, "General option", 12, True) + tb.table([*head, *general], [100, 80, 80], y=610)
    tables = [
        table_truth(head, selected, scope="Selected option"),
        table_truth(head, general, scope="General option"),
    ]
    return Page(ops, "D12", truth(headings=["Options", "Selected option", "General option"], tables=tables))


def pages() -> list[Page]:
    return [
        indexation(1),
        indexation(2),
        indexation(3),
        adjacent_stacked(),
        adjacent_side(),
        no_control(),
        offer(True),
        offer(False),
        vertical_groups(),
        payments(),
        drawn_boxes(),
        typed_signs(),
        labelled_values(),
        continued(True),
        continued(False),
        progressive(),
        matrix(),
        two_heading_rows(),
        label_line(),
        swapped_digits(),
        edition(2024, "reference", "30 days", "100"),
        edition(2026, "governing", "45 days", "150"),
        option_scopes(),
    ]


PAGES = pages()


def to_unicode() -> bytes:
    """Identity for the printable range: code 7 is read as 7 although font F3 draws a 4 there."""
    lines = [
        "/CIDInit /ProcSet findresource begin 12 dict begin begincmap",
        "/CMapName /Adobe-Identity-UCS def /CMapType 2 def",
    ]
    lines += [
        "1 begincodespacerange <00> <FF> endcodespacerange",
        "1 beginbfrange",
        "<20> <7E> <0020>",
        "endbfrange",
    ]
    lines += ["endcmap CMapName currentdict /CMap defineresource pop end end"]
    return ("\n".join(lines) + "\n").encode("ascii")


def build() -> bytes:
    count = len(PAGES)
    kids = b" ".join(b"%d 0 R" % (5 + i) for i in range(count))
    font = b"<< /Type /Font /Subtype /Type1 /BaseFont /%s /Encoding /WinAnsiEncoding >>"
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, count),
        3: font % b"Helvetica",
        4: font % b"Helvetica-Bold",
    }
    f3, cmap = 5 + 2 * count, 6 + 2 * count
    for i, page in enumerate(PAGES):
        objects[5 + i] = (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents %d 0 R "
            b"/Resources << /Font << /F1 3 0 R /F2 4 0 R /F3 %d 0 R >> >> >>" % (5 + count + i, f3)
        )
        objects[5 + count + i] = b"<< /Length %d >>\nstream\n%s\nendstream" % (len(page.ops), page.ops)
    objects[f3] = (
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /ToUnicode %d 0 R /Encoding << /Type /Encoding "
        b"/BaseEncoding /WinAnsiEncoding /Differences [52 /seven 55 /four] >> >>" % cmap
    )
    data = to_unicode()
    objects[cmap] = b"<< /Length %d >>\nstream\n%s\nendstream" % (len(data), data)
    return base.assemble(objects)


def main(argv: list[str]) -> int:
    output = Path(argv[0]) if argv else DEFAULT_OUTPUT
    output.write_bytes(build())
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
