"""Synthetic pictures, the readings of them and the faults of a reading (plan 163, 3.18).

``picture(name)`` draws a page at 150 dpi with Pillow: a heading, a ruled table with a header row, a group row
and a subtotal, a second small ruled table, a marked and an empty check box of 12 points with their labels and
a line of digits. ``name`` is ``png``, ``jpeg`` or ``tiff`` (two frames). ``right(name)`` is the
DoclingDocument that a perfect reader gives for it, with boxes in the page size of the picture (612 x 792
points); ``wrong(name, fault)`` has one fault; ``tsv(name)`` is the Tesseract TSV of the drawn words, for a
fake engine. The data is made up.
"""

from __future__ import annotations

import copy
from typing import Any

from docling_core.types.doc import (
    BoundingBox,
    CoordOrigin,
    DocItemLabel,
    DoclingDocument,
    ProvenanceItem,
    Size,
    TableCell,
    TableData,
)

from kh_convert import selftest_stages as _built

# the drawing and its truth are built in the image's self-test; tests read them from here
DPI = _built.PIC_DPI
WIDTH = _built.PIC_WIDTH
HEIGHT = _built.PIC_HEIGHT
POINT = _built.PIC_POINT
NAMES = _built.PIC_NAMES
BOX = _built.PIC_BOX
ROW = _built.PIC_ROW
COLUMNS_A = _built.PIC_COLUMNS_A
COLUMNS_B = _built.PIC_COLUMNS_B
TOP_A = _built.PIC_TOP_A
TOP_B = _built.PIC_TOP_B
DIGITS = _built.PIC_DIGITS
Px = _built.PicBox
picture = _built.pic_original
pages = _built.pic_pages
_truth = _built.pic_truth
PAGE_SIZE = Size(width=WIDTH * POINT, height=HEIGHT * POINT)

FAULTS = (
    "cell_lost",
    "header_lost",
    "tables_joined",
    "subtotal_moved",
    "control_flipped",
    "control_missing",
    "heading_in_table",
    "digit_changed",
)


def tsv(name: str) -> str:
    """The TSV of Tesseract for the drawn words (pixels; the same for every frame)."""
    if name not in NAMES:
        raise ValueError(name)
    rows = ["level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"]
    rows.append(f"1\t1\t0\t0\t0\t0\t0\t0\t{WIDTH}\t{HEIGHT}\t-1\t")
    for n, (text, (left, top, right, bottom), _size, _origin) in enumerate(_truth()["words"], start=1):
        place = (round(left), round(top), round(right - left), round(bottom - top))
        rows.append("\t".join(["5", "1", "1", "1", str(n), "1", *map(str, place), "96", text]))
    return "\n".join(rows) + "\n"


# --- the reading ---


def _pt(box: Px) -> BoundingBox:
    return BoundingBox(
        l=box[0] * POINT,
        t=box[1] * POINT,
        r=box[2] * POINT,
        b=box[3] * POINT,
        coord_origin=CoordOrigin.TOPLEFT,
    )


def _prov(page: int, box: Px) -> ProvenanceItem:
    return ProvenanceItem(page_no=page, bbox=_pt(box), charspan=(0, 0))


def _table_item(doc: DoclingDocument, page: int, table: dict[str, Any]) -> None:
    cells: list[TableCell] = []
    for r, line in enumerate(table["cells"]):
        for cell in line:
            columns = table["columns"]
            c = columns.index(cell["box"][0])
            cells.append(
                TableCell(
                    text=cell["text"],
                    row_span=1,
                    col_span=cell["span"],
                    start_row_offset_idx=r,
                    end_row_offset_idx=r + 1,
                    start_col_offset_idx=c,
                    end_col_offset_idx=c + cell["span"],
                    column_header=bool(cell.get("header")),
                    row_header=False,
                    row_section=table["group"] is not None and r - table["head"] == table["group"] and c == 0,
                    bbox=_pt(cell["box"]),
                )
            )
    width = len(table["columns"]) - 1
    data = TableData(table_cells=cells, num_rows=len(table["cells"]), num_cols=width)
    box = (
        float(table["columns"][0]),
        float(table["top"]),
        float(table["columns"][-1]),
        float(table["bottom"]),
    )
    doc.add_table(data=data, prov=_prov(page, box))


def _prepare(truth: dict[str, Any]) -> dict[str, Any]:
    truth = copy.deepcopy(truth)
    for table in truth["tables"]:
        table["head"] = 1
        for cell in table["cells"][0]:
            cell["header"] = True
    return truth


def _build(truth: dict[str, Any], frames: int) -> DoclingDocument:
    doc = DoclingDocument(name="raster")
    for page in range(1, frames + 1):
        doc.add_page(page_no=page, size=PAGE_SIZE)
        one = truth if page == 1 else _prepare(_truth())
        if one["heading"] is not None:
            doc.add_heading(one["heading"]["text"], level=1, prov=_prov(page, one["heading"]["box"]))
        for extra in one.get("headings", []):
            doc.add_heading(extra["text"], level=2, prov=_prov(page, extra["box"]))
        for table in one["tables"]:
            _table_item(doc, page, table)
        for control in one["controls"]:
            label = (
                DocItemLabel.CHECKBOX_SELECTED
                if control["state"] == "selected"
                else DocItemLabel.CHECKBOX_UNSELECTED
            )
            box = (control["square"][0], control["square"][1], control["text"][2], control["text"][3])
            doc.add_text(label=label, text=control["label"], prov=_prov(page, box))
        doc.add_text(
            label=DocItemLabel.TEXT, text=one["digits"]["text"], prov=_prov(page, one["digits"]["box"])
        )
    return doc


def right(name: str) -> DoclingDocument:
    """What a perfect reader gives for the picture."""
    if name not in NAMES:
        raise ValueError(name)
    return _build(_prepare(_truth()), pages(name))


def wrong(name: str, fault: str) -> DoclingDocument:
    """The reading of the picture with one fault (on its first page)."""
    if name not in NAMES or fault not in FAULTS:
        raise ValueError((name, fault))
    t = _prepare(_truth())
    a, b = t["tables"]
    if fault == "cell_lost":
        cell = a["cells"][2][1]  # the quantity of the first data row
        cell["text"] = ""
    elif fault == "header_lost":
        for cell in a["cells"][0]:
            cell["header"] = False
        a["head"] = 0
    elif fault == "tables_joined":
        for line in b["cells"]:  # the rows of the second table go under the first, in its columns
            a["cells"].append(
                [
                    {
                        **cell,
                        "header": False,
                        "box": (float(COLUMNS_A[i]), cell["box"][1], float(COLUMNS_A[i + 1]), cell["box"][3]),
                    }
                    for i, cell in enumerate(line)
                ]
            )
        a["bottom"] = b["bottom"]
        t["tables"] = [a]
    elif fault == "subtotal_moved":
        last = a["cells"][-1]
        price = last[2]
        box = (price["box"][0], price["box"][1] + ROW, price["box"][2], price["box"][3] + ROW)
        a["cells"].append([{"text": price["text"], "box": box, "span": 1}])
        price["text"] = ""
        a["bottom"] += ROW
    elif fault == "control_flipped":
        t["controls"][0]["state"] = "unselected"
    elif fault == "control_missing":
        del t["controls"][0]
    elif fault == "heading_in_table":
        group = a["cells"][1][0]
        t["headings"] = [{"text": group["text"], "box": group["box"]}]
    elif fault == "digit_changed":
        t["digits"]["text"] = DIGITS.replace("4711", "4811")
    return _build(t, pages(name))
