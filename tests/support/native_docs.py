"""Recognized documents for the failure classes D1 to D12 (plan 163, 3.9), built with docling-core.

``right(page)`` is the document a perfect reader gives for a page of the corpus, built from the truth
files (``layout_truth``, ``form_truth``); ``wrong(d_class)`` is the same with one deliberate fault;
``partial(page)`` is a document whose page failed and ``oversize(cells)`` one table of that many cells.
``read_layout`` and ``read_form`` bring a document back to the shape that
``layout_report`` and ``form_report`` take, so the two reports can judge it. ``canonical_bytes`` is the
canonical serialization of a document.

How the truth is carried (the only places docling-core offers):

- a heading is a ``section_header`` (level 1 for the page, level 2 for a scope of the tables that follow);
  a plain line is a ``text`` item; a table keeps its heading rows as ``column_header`` cells, a group row as
  cells with ``row_section``, a vertical label as one cell with ``row_span``, its unit line as the caption;
- a control of a table page is a ``checkbox_selected`` or ``checkbox_unselected`` item named by its label;
- a label-value pair and a form field are a key-value item: a ``key`` cell, a ``value`` cell and, for a
  period, an unspecified cell. docling-core has no cell label for an unanswered or a conflicting control, so
  the ``checkbox`` cell of a form field holds the state word (``selected``, ``unselected``, ``unanswered``,
  ``conflict``);
- the text layer of a table (what the page stores, which may differ from what is drawn) is an extra
  field of the table's ``meta`` (``kh__text_layer``, a list of ``[row, col, text]``); ``meta`` allows extras.
"""

from __future__ import annotations

import copy
import json
from typing import Any, Literal

from docling_core.types.doc import (
    BoundingBox,
    CoordOrigin,
    DocItemLabel,
    DoclingDocument,
    FloatingMeta,
    KeyValueItem,
    ProvenanceItem,
    SectionHeaderItem,
    Size,
    TableCell,
    TableData,
    TableItem,
    TextItem,
)
from docling_core.types.doc.items.key_value import (
    GraphCell,
    GraphCellLabel,
    GraphData,
    GraphLink,
    GraphLinkLabel,
)

from knowledge_hub.processing.fingerprints import canonical
from tests.support import form_truth, layout_truth

Kind = Literal["layout", "form"]
LAYOUT_PAGES = sorted(layout_truth.TRUTH)
FORM_PAGES = sorted(form_truth.TRUTH)
D_CLASSES = [f"D{n}" for n in range(1, 13)]
# the page of the layout corpus on which the fault of each class is made
WRONG_PAGE = {
    "D1": 18, "D2": 18, "D3": 4, "D4": 10, "D5": 6, "D6": 7,
    "D7": 9, "D8": 11, "D9": 12, "D10": 13, "D11": 20, "D12": 19,
}  # fmt: skip
LAYER_KEY = "kh__text_layer"
PAGE_SIZE = Size(width=612, height=792)
CHECKBOX = {"selected": DocItemLabel.CHECKBOX_SELECTED, "unselected": DocItemLabel.CHECKBOX_UNSELECTED}


# --- building ---


class _Builder:
    def __init__(self, name: str) -> None:
        self.doc = DoclingDocument(name=name)
        self.page = 0
        self.y = 40.0

    def start(self, page: int) -> None:
        self.page, self.y = page, 40.0
        self.doc.add_page(page_no=page, size=PAGE_SIZE)

    def prov(self, text: str = "", height: float = 14.0) -> ProvenanceItem:
        top = self.y
        height = min(height, max(PAGE_SIZE.height - 40 - top, 1.0))  # a long table ends at the page
        self.y = min(top + height + 6, PAGE_SIZE.height - 40)
        box = BoundingBox(l=72, t=top, r=540, b=top + height, coord_origin=CoordOrigin.TOPLEFT)
        return ProvenanceItem(page_no=self.page, bbox=box, charspan=(0, len(text)))

    def heading(self, text: str, level: int = 1) -> None:
        self.doc.add_heading(text, level=level, prov=self.prov(text))

    def text(self, text: str, label: DocItemLabel = DocItemLabel.TEXT) -> None:
        self.doc.add_text(label=label, text=text, prov=self.prov(text))

    def table(self, table: dict[str, Any], caption: str = "") -> None:
        head, rows = table["head"], table["rows"]
        spans = {(s["row"], s["col"]): s for s in table.get("spans", [])}
        groups = {g["row"] for g in table.get("groups", [])}
        cells = []
        for r, row in enumerate([*head, *rows]):
            body = r - len(head)
            for c, text in enumerate(row):
                span = spans.get((body, c)) if body >= 0 else None
                height = span["rows"] if span else 1
                if (
                    not span
                    and body >= 0
                    and any(s["col"] == c and s["row"] < body < s["row"] + s["rows"] for s in spans.values())
                ):
                    continue  # covered by a vertical label
                cells.append(
                    TableCell(
                        text=text,
                        row_span=height,
                        col_span=1,
                        start_row_offset_idx=r,
                        end_row_offset_idx=r + height,
                        start_col_offset_idx=c,
                        end_col_offset_idx=c + 1,
                        column_header=body < 0,
                        row_header=bool(span),
                        row_section=body in groups and c == 0,
                    )
                )
        width = max(len(row) for row in [*head, *rows])
        data = TableData(table_cells=cells, num_rows=len(head) + len(rows), num_cols=width)
        cap = (
            self.doc.add_text(label=DocItemLabel.CAPTION, text=caption, prov=self.prov(caption))
            if caption
            else None
        )
        item = self.doc.add_table(
            data=data, caption=cap, prov=self.prov(height=10.0 * (len(head) + len(rows)))
        )
        layer = table.get("layer")
        if layer:
            item.meta = FloatingMeta(**{LAYER_KEY: layer})

    def pair(self, label: str | None, value: str, period: str | None) -> None:
        cells: list[GraphCell] = []
        links: list[GraphLink] = []

        def add(kind: GraphCellLabel, text: str) -> int:
            cells.append(GraphCell(label=kind, cell_id=len(cells), text=text, orig=text))
            return len(cells) - 1

        key = add(GraphCellLabel.KEY, label) if label is not None else None
        val = add(GraphCellLabel.VALUE, value)
        per = add(GraphCellLabel.UNSPECIFIED, period) if period is not None else None
        if key is not None:
            links.append(GraphLink(label=GraphLinkLabel.TO_VALUE, source_cell_id=key, target_cell_id=val))
            if per is not None:
                links.append(GraphLink(label=GraphLinkLabel.TO_CHILD, source_cell_id=key, target_cell_id=per))
        self.doc.add_key_values(graph=GraphData(cells=cells, links=links), prov=self.prov(value))

    def field(self, label: str, value: str, state: str) -> None:
        cells = [GraphCell(label=GraphCellLabel.KEY, cell_id=0, text=label, orig=label)]
        if state == "filled":
            cells.append(GraphCell(label=GraphCellLabel.VALUE, cell_id=1, text=value, orig=value))
        else:
            cells.append(GraphCell(label=GraphCellLabel.CHECKBOX, cell_id=1, text=state, orig=state))
        links = [GraphLink(label=GraphLinkLabel.TO_VALUE, source_cell_id=0, target_cell_id=1)]
        self.doc.add_key_values(graph=GraphData(cells=cells, links=links), prov=self.prov(label))


def _layout_page(b: _Builder, page: dict[str, Any], number: int) -> None:
    b.start(number)
    headings = list(page["headings"])
    scopes = {t["scope"] for t in page["tables"] if t.get("scope")}
    for heading in headings:
        if heading not in scopes:
            b.heading(heading, 1)
    for line in page["not_headings"]:
        b.text(line)
    for t, table in enumerate(page["tables"]):
        if table.get("scope"):
            b.heading(table["scope"], 2)
        layer = page["layer"] if t == 0 else []
        b.table({**table, "layer": layer}, caption=table.get("unit", ""))
    for control in page["controls"]:
        b.text(control["label"], CHECKBOX[control["state"]])
    for pair in page["pairs"]:
        b.pair(pair["label"], pair["value"], pair["period"])


def _form_page(b: _Builder, page: dict[str, Any], number: int) -> None:
    b.start(number)
    for field in page["fields"]:
        if field["visible"]:
            b.field(field["label"], field["value"], field["state"])
    for sentence in page["sentences"]:
        b.text(sentence)


def build(
    pages: list[int],
    kind: Kind = "layout",
    *,
    truth: dict[int, dict[str, Any]] | None = None,
    failed: tuple[int, ...] = (),
) -> DoclingDocument:
    """One document with the given corpus pages; ``truth`` replaces the truth of the corpus (for the faults).

    A page in ``failed`` is registered and holds nothing.
    """
    layout = kind == "layout"
    source = truth or (layout_truth.truth_document() if layout else form_truth.TRUTH)
    b = _Builder("selftest-layout" if layout else "selftest-form")
    for n in pages:
        if n in failed:
            b.start(n)
        elif layout:
            _layout_page(b, source[n], n)
        else:
            _form_page(b, source[n], n)
    return b.doc


def right(page: int, kind: Kind = "layout") -> DoclingDocument:
    """The document a perfect reader gives for one page of the layout or the form corpus."""
    return build([page], kind)


def corpus(kind: Kind = "layout") -> DoclingDocument:
    """All pages of a corpus in one document."""
    return build(LAYOUT_PAGES if kind == "layout" else FORM_PAGES, kind)


# --- the faults ---


def _fault(d_class: str, page: dict[str, Any]) -> None:
    """Change one page of the truth in place so that the document built from it has the fault of the class."""
    table = page["tables"][0] if page["tables"] else None
    if d_class == "D1":  # no heading row; the unit line is a loose text line
        shift = len(table["head"])
        table["groups"] = [{**g, "row": g["row"] + shift} for g in table["groups"]]
        table["rows"] = [*table["head"], *table["rows"]]
        table["head"] = []
        page["not_headings"].append(table["unit"])
        table["unit"] = ""
    elif d_class == "D2":  # the first group row is a plain row
        table["groups"] = table["groups"][1:]
    elif d_class == "D3":  # two tables joined into one
        second = page["tables"].pop(1)
        width = max(len(table["head"][0]), len(second["head"][0]))
        table["rows"] = [*table["rows"], *second["head"], *second["rows"]]
        table["rows"] = [row + [""] * (width - len(row)) for row in table["rows"]]
        table["head"] = [table["head"][0] + [""] * (width - len(table["head"][0]))]
    elif d_class == "D4":  # one cell emptied
        table["rows"][0][2] = ""
    elif d_class == "D5":  # an empty cell reported as a check box
        page["controls"].append({"label": table["rows"][2][0], "state": "unselected"})
    elif d_class == "D6":  # the subtotal one row lower than its label
        label, price = table["rows"][3], table["rows"][3][2]
        label[2] = ""
        table["rows"].append(["", "", price])
    elif d_class == "D7":  # a vertical label owning one row too few
        table["spans"][0]["rows"] -= 1
    elif d_class == "D8":  # a selected control inverted
        control = next(c for c in page["controls"] if c["state"] == "selected")
        control["state"] = "unselected"
    elif d_class == "D9":  # a selected control missing
        control = next(c for c in page["controls"] if c["state"] == "selected")
        page["controls"].remove(control)
    elif d_class == "D10":  # the value without its label and period
        page["pairs"][0] = {"label": None, "period": None, "value": page["pairs"][0]["value"]}
    elif d_class == "D11":  # another valid digit
        table["rows"][0][1] = table["rows"][0][1].replace("7", "9")
    elif d_class == "D12":  # the column label line is a heading of the next block
        line = page["not_headings"].pop()
        page["headings"].append(line)
        table["scope"] = line
    else:
        raise ValueError(d_class)


def _form_fault(d_class: str, page: dict[str, Any]) -> None:
    fields = page["fields"]
    field = next(f for f in fields if f["state"] == "selected")
    if d_class == "D8":
        field["state"] = "unselected"
    elif d_class == "D9":
        fields.remove(field)
    else:
        raise ValueError(d_class)


def wrong(d_class: str, kind: Kind = "layout") -> DoclingDocument:
    """The document of the page that carries ``d_class`` with that one fault (form pages: D8 and D9 only)."""
    if kind == "form":
        page = 1
        truth = {page: copy.deepcopy(form_truth.TRUTH[page])}
        _form_fault(d_class, truth[page])
        return build([page], "form", truth=truth)
    page = WRONG_PAGE[d_class]
    truth = {page: layout_truth.truth_document()[page]}
    _fault(d_class, truth[page])
    return build([page], "layout", truth=truth)


def partial(page: int) -> DoclingDocument:
    """The whole layout corpus in which ``page`` failed: the page is registered and holds nothing."""
    return build(LAYOUT_PAGES, "layout", failed=(page,))


def oversize(cells: int, columns: int = 10) -> DoclingDocument:
    """One page with one table of ``cells`` cells (a last short row is padded), for the limits."""
    rows = -(-cells // columns)
    body = [[f"r{r}c{c}" for c in range(columns)] for r in range(rows)]
    b = _Builder("oversize")
    b.start(1)
    b.table({"head": [[f"h{c}" for c in range(columns)]], "rows": body})
    return b.doc


# --- reading ---


def _page_of(item: Any) -> int:
    return int(item.prov[0].page_no)


def _graph(item: KeyValueItem) -> dict[GraphCellLabel, str]:
    return {cell.label: cell.text for cell in item.graph.cells}


def read_layout(doc: DoclingDocument) -> dict[int, dict[str, Any]]:
    """A document in the shape of ``layout_truth.TRUTH[page]``."""
    pages: dict[int, dict[str, Any]] = {}
    previous: Any = None
    for item, _ in doc.iterate_items():
        number = _page_of(item)
        page = pages.setdefault(number, _empty())
        if isinstance(item, SectionHeaderItem):
            page["headings"].append(item.text)
        elif isinstance(item, TableItem):
            page["tables"].append(_read_table(doc, item, previous))
            if item.meta is not None:
                page["layer"] += [list(entry) for entry in (item.meta.model_extra or {}).get(LAYER_KEY, [])]
        elif isinstance(item, KeyValueItem):
            cells = _graph(item)
            label, value = cells.get(GraphCellLabel.KEY, ""), cells.get(GraphCellLabel.VALUE, "")
            page["pairs"].append(
                {"label": label, "period": cells.get(GraphCellLabel.UNSPECIFIED, ""), "value": value}
            )
        elif isinstance(item, TextItem):
            if item.label in (DocItemLabel.CHECKBOX_SELECTED, DocItemLabel.CHECKBOX_UNSELECTED):
                state = "selected" if item.label == DocItemLabel.CHECKBOX_SELECTED else "unselected"
                page["controls"].append({"label": item.text, "state": state})
            elif item.label == DocItemLabel.TEXT:
                page["not_headings"].append(item.text)
        previous = item
    return pages


def _empty() -> dict[str, Any]:
    return {"headings": [], "not_headings": [], "tables": [], "controls": [], "pairs": [], "layer": []}


def _read_table(doc: DoclingDocument, item: TableItem, previous: Any) -> dict[str, Any]:
    data = item.data
    grid = [[""] * data.num_cols for _ in range(data.num_rows)]
    header_rows: set[int] = set()
    spans: list[dict[str, Any]] = []
    sections: dict[int, str] = {}
    for cell in data.table_cells:
        r, c = cell.start_row_offset_idx, cell.start_col_offset_idx
        if cell.column_header:
            header_rows.add(r)
        grid[r][c] = cell.text
        if cell.row_span > 1 or cell.col_span > 1:
            spans.append({"label": cell.text, "row": r, "col": c, "rows": cell.row_span})
        if cell.row_section:
            sections[r] = cell.text
    count = len(header_rows)
    spans = [{**s, "row": s["row"] - count} for s in spans]
    caption = "".join(ref.resolve(doc).text for ref in item.captions)
    scope = ""
    if isinstance(previous, SectionHeaderItem) and previous.level >= 2:
        scope = previous.text
    return {
        "head": [grid[r] for r in sorted(header_rows)],
        "rows": grid[count:],
        "spans": spans,
        "groups": [{"label": label, "row": r - count} for r, label in sorted(sections.items())],
        "scope": scope,
        "unit": caption,
    }


def read_form(doc: DoclingDocument) -> dict[int, dict[str, Any]]:
    """A document in the shape that ``form_report`` takes: ``{page: {fields, sentences, text}}``."""
    pages: dict[int, dict[str, Any]] = {}
    for item, _ in doc.iterate_items():
        page = pages.setdefault(_page_of(item), {"fields": [], "sentences": [], "text": []})
        if isinstance(item, KeyValueItem):
            cells = _graph(item)
            label = cells.get(GraphCellLabel.KEY, "")
            if GraphCellLabel.CHECKBOX in cells:
                state, value = cells[GraphCellLabel.CHECKBOX], ""
            else:
                state, value = "filled", cells.get(GraphCellLabel.VALUE, "")
            page["fields"].append({"label": label, "value": value, "state": state, "visible": True})
        elif isinstance(item, TextItem) and item.label == DocItemLabel.TEXT:
            page["sentences"].append(item.text)
    return pages


def canonical_bytes(doc: DoclingDocument) -> bytes:
    """The canonical serialization of a document: sorted keys, no spaces, UTF-8."""
    return canonical(json.loads(doc.model_dump_json()))
