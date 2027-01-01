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
import io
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

DPI = 150
WIDTH, HEIGHT = 1275, 1650  # pixels
POINT = 72 / DPI
PAGE_SIZE = Size(width=WIDTH * POINT, height=HEIGHT * POINT)
NAMES = ("png", "jpeg", "tiff")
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
BOX = 25  # pixels: a check box of 12 points
ROW = 60
COLUMNS_A = (100, 500, 800, 1100)
COLUMNS_B = (100, 500, 1100)
TOP_A, TOP_B = 200, 600
DIGITS = "Ref 2024 4711 0815"

Px = tuple[float, float, float, float]


def _font(size: int) -> Any:
    from PIL import ImageFont

    return ImageFont.load_default(size=size)


def _truth() -> dict[str, Any]:
    """What the picture shows, in pixels: texts with their boxes and the facts the reading must hold."""
    from PIL import Image, ImageDraw

    draw = ImageDraw.Draw(Image.new("L", (WIDTH, HEIGHT), 255))
    words: list[tuple[str, Px, int, tuple[float, int]]] = []  # text, box, font size, origin of the drawing

    def put(text: str, x: int, y: int, size: int) -> Px:
        font = _font(size)
        x0 = float(x)
        boxes: list[Px] = []
        for word in text.split():
            boxes.append(draw.textbbox((x0, y), word, font=font))
            words.append((word, boxes[-1], size, (x0, y)))
            x0 += draw.textlength(word + " ", font=font)
        return (boxes[0][0], min(b[1] for b in boxes), boxes[-1][2], max(b[3] for b in boxes))

    heading = {"text": "Quarterly Report", "box": put("Quarterly Report", 100, 90, 44)}

    def table(
        columns: tuple[int, ...], top: int, head: list[str], rows: list[list[str]], group: int | None
    ) -> Any:
        cells: list[list[dict[str, Any]]] = []
        for r, row in enumerate([head, *rows]):
            line = []
            for c, text in enumerate(row):
                spanned = group == r - 1 and c == 0
                right = columns[-1] if spanned else columns[c + 1]
                box = (float(columns[c]), float(top + r * ROW), float(right), float(top + (r + 1) * ROW))
                if text:
                    put(text, columns[c] + 12, top + r * ROW + 14, 30)
                line.append({"text": text, "box": box, "span": len(columns) - 1 if spanned else 1})
                if spanned:
                    break
            cells.append(line)
        end = top + (len(rows) + 1) * ROW
        return {"columns": columns, "top": top, "bottom": end, "cells": cells, "group": group}

    a = table(
        COLUMNS_A,
        TOP_A,
        ["Item", "Quantity", "Price"],
        [["Hardware"], ["Cable", "12", "3.50"], ["Adapter", "7", "9.20"], ["Subtotal", "", "12.70"]],
        0,
    )
    b = table(COLUMNS_B, TOP_B, ["Code", "Remark"], [["A17", "Checked on site"]], None)
    controls = []
    for i, (label, state) in enumerate((("Accepted", "selected"), ("Declined", "unselected"))):
        y = 830 + i * 60
        text = put(label, 145, y - 2, 30)
        controls.append(
            {
                "label": label,
                "state": state,
                "square": (100.0, float(y), 100.0 + BOX, float(y + BOX)),
                "text": text,
            }
        )
    digits = {"text": DIGITS, "box": put(DIGITS, 100, 1000, 30)}
    return {"heading": heading, "tables": [a, b], "controls": controls, "digits": digits, "words": words}


def _page_image() -> Any:
    from PIL import Image, ImageDraw

    t = _truth()
    image = Image.new("L", (WIDTH, HEIGHT), 255)
    draw = ImageDraw.Draw(image)
    for table in t["tables"]:
        columns, top = table["columns"], table["top"]
        for r in range(len(table["cells"]) + 1):
            draw.line([(columns[0], top + r * ROW), (columns[-1], top + r * ROW)], fill=0, width=2)
        for r, line in enumerate(table["cells"]):
            for x in columns if len(line) == len(columns) - 1 else (columns[0], columns[-1]):
                draw.line([(x, top + r * ROW), (x, top + (r + 1) * ROW)], fill=0, width=2)
    for text, _box, size, origin in t["words"]:
        draw.text(origin, text, font=_font(size), fill=0)
    for control in t["controls"]:
        x0, y0, x1, y1 = (int(v) for v in control["square"])
        draw.rectangle([x0, y0, x1, y1], outline=0, width=2)
        if control["state"] == "selected":
            draw.line([(x0 + 5, y0 + 5), (x1 - 5, y1 - 5)], fill=0, width=3)
            draw.line([(x0 + 5, y1 - 5), (x1 - 5, y0 + 5)], fill=0, width=3)
    return image


def picture(name: str) -> bytes:
    """The picture as PNG, JPEG or a TIFF of two frames."""
    if name not in NAMES:
        raise ValueError(name)
    image = _page_image()
    out = io.BytesIO()
    if name == "png":
        image.save(out, format="PNG", dpi=(DPI, DPI))
    elif name == "jpeg":
        image.save(out, format="JPEG", quality=95, dpi=(DPI, DPI))
    else:
        image.save(
            out,
            format="TIFF",
            save_all=True,
            append_images=[image.copy()],
            dpi=(DPI, DPI),
            compression="tiff_lzw",
        )
    return out.getvalue()


def pages(name: str) -> int:
    return 2 if name == "tiff" else 1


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
