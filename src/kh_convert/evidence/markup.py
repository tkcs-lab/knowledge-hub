"""The original of a Word, PowerPoint, Excel or HTML file as the checks see it (plan 163, 3.17 and 3.18).

``MarkupSource(data, content_type)`` reads the markup of the original itself, independent of the Docling
backends, so that a fault of a backend cannot hide itself: the tables with every grid position, spans and
header marks, the headings with their levels, the text units, the controls and the number of embedded
pictures. It never changes a value and resolves no external entity, link or relationship target: DOCX,
PPTX and XLSX are read by python-docx, python-pptx and openpyxl (which use defusedxml when it is
installed) and by defusedxml directly, HTML by beautifulsoup4 with ``html.parser``.

The limits are enforced before any parser runs (``SourceError("source_too_large")``): for a zip, members,
bytes per member and bytes in all after decompression, counted while the members are read; cells; HTML size.
A zip or document that cannot be read gives ``SourceError("source_unreadable")``.

Texts are NFKC with white space collapsed. They stay inside these objects and never leave the module in a
measurement; nothing here logs a text. ``order`` is the position in reading order, counted over headings'
units, units and controls together: a heading has the order of the unit that holds its text, a control comes
after the unit of the block it stands in.

Conventions the checks may rely on:

- ``MTable.rows[r][c]`` is the cell that covers the grid position; a spanned cell is the same ``MCell`` (with
  the position ``row``, ``col`` and the spans of its origin) at every position it covers, as Docling's
  grid is.
  Positions of a sheet are relative to the top left cell of its used range.
- ``header_rows`` is ``None`` when the source marks no header (a table without ``w:tblHeader``, without the
  first row flag, without ``th`` or ``thead`` rows, a sheet without a defined table that has a header row).
- A control of kind ``text`` or ``choice`` has the state ``unanswered`` when it holds no value and
  ``selected`` when it holds one; a control whose state the markup does not say is ``unknown``. A hidden
  HTML input has the state ``unknown``: its value is never read.
"""

from __future__ import annotations

import io
import unicodedata
import zipfile
import zlib
from dataclasses import dataclass
from typing import Any

from kh_convert.evidence.source import SourceError

MAX_MEMBERS = 2000
MAX_MEMBER_BYTES = 64 * 1024 * 1024
MAX_TOTAL_BYTES = 256 * 1024 * 1024
MAX_CELLS = 200000
MAX_HTML_BYTES = 64 * 1024 * 1024
MAX_SPAN = 1000
GLYPHS = frozenset("\u2610\u2611\u2612\u25a1")

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
FORMATS = {DOCX: "docx", PPTX: "pptx", XLSX: "xlsx", "text/html": "html"}

_TOO_LARGE = "source_too_large"
_UNREADABLE = "source_unreadable"


@dataclass(frozen=True)
class MCell:
    text: str
    row: int
    col: int
    row_span: int = 1
    col_span: int = 1


@dataclass(frozen=True)
class MTable:
    index: int
    rows: list[list[MCell]]
    header_rows: frozenset[int] | None
    sheet: str | None = None


@dataclass(frozen=True)
class MHeading:
    text: str
    level: int
    order: int


@dataclass(frozen=True)
class MUnit:
    text: str
    kind: str  # paragraph, list_item, cell, text_box, slide_text, sheet_cell or html_block
    order: int


@dataclass(frozen=True)
class MControl:
    kind: str  # checkbox, radio, text, choice or other
    state: str  # selected, unselected, unanswered or unknown
    hidden: bool
    order: int


def norm(text: str) -> str:
    """NFKC with white space collapsed."""
    return " ".join(unicodedata.normalize("NFKC", text).split())


def _grid(raw: list[tuple[int, int, str, int, int]], nrows: int, budget: Any) -> list[list[MCell]]:
    """The grid of a table from its origin cells ``(row, col, text, row_span, col_span)``."""
    ncols = max((c + cs for _, c, _, _, cs in raw), default=0)
    budget(nrows * ncols)
    grid: list[list[MCell | None]] = [[None] * ncols for _ in range(nrows)]
    for r, c, text, rs, cs in raw:
        if r >= nrows:
            continue
        rs = max(1, min(rs, nrows - r))
        cell = MCell(text, r, c, rs, cs)
        for rr in range(r, r + rs):
            for cc in range(c, c + cs):
                if grid[rr][cc] is None:
                    grid[rr][cc] = cell
    return [[cell or MCell("", r, c) for c, cell in enumerate(row)] for r, row in enumerate(grid)]


class MarkupSource:
    """One DOCX, PPTX, XLSX or HTML original, read once."""

    kind = "markup"

    def __init__(self, data: bytes, content_type: str) -> None:
        fmt = FORMATS.get(content_type.split(";")[0].strip().lower())
        if fmt is None:
            raise SourceError(_UNREADABLE)
        self.format: str = fmt
        self.data = data
        self.cache: dict[str, Any] = {}
        self.tables: list[MTable] = []
        self.headings: list[MHeading] = []
        self.units: list[MUnit] = []
        self.controls: list[MControl] = []
        self.pictures = 0
        self.glyphs = 0
        self._order = 0
        self._cells = 0
        try:
            if fmt == "html":
                _Html(self).read()
            else:
                zf = _open_zip(data)
                if fmt == "docx":
                    _Docx(self).read()
                elif fmt == "pptx":
                    _Pptx(self).read()
                else:
                    _Xlsx(self, zf).read()
        except SourceError:
            raise
        except Exception:  # noqa: BLE001 - a parser raises its own types; the code says enough, and no text leaves
            raise SourceError(_UNREADABLE) from None
        self.glyphs = sum(1 for u in self.units for ch in u.text if ch in GLYPHS)

    def close(self) -> None:
        """Nothing is open: the file was read in the constructor. ``evidence.run`` closes every source."""
        self.cache.clear()

    # -- recording, used by the readers --------------------------------------------------------------------

    def _tick(self) -> int:
        self._order += 1
        return self._order

    def _budget(self, n: int) -> None:
        self._cells += n
        if self._cells > MAX_CELLS:
            raise SourceError(_TOO_LARGE)

    def _unit(self, text: str, kind: str) -> int | None:
        text = norm(text)
        if not text:
            return None
        order = self._tick()
        self.units.append(MUnit(text, kind, order))
        return order

    def _heading(self, text: str, level: int, kind: str = "paragraph") -> None:
        text = norm(text)
        order = self._unit(text, kind)
        if order is not None:
            self.headings.append(MHeading(text, level, order))

    def _control(self, kind: str, state: str, hidden: bool = False) -> None:
        self.controls.append(MControl(kind, state, hidden, self._tick()))


def _open_zip(data: bytes) -> zipfile.ZipFile:
    """Open a zip and enforce the limits on what it really decompresses to, not on what its directory says."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
        infos = zf.infolist()
    except Exception:  # noqa: BLE001
        raise SourceError(_UNREADABLE) from None
    if len(infos) > MAX_MEMBERS:
        raise SourceError(_TOO_LARGE)
    total = 0
    for info in infos:
        if info.is_dir():
            continue
        if info.file_size > MAX_MEMBER_BYTES:
            raise SourceError(_TOO_LARGE)
        seen = 0
        try:
            with zf.open(info) as handle:
                while chunk := handle.read(1 << 20):
                    seen += len(chunk)
                    total += len(chunk)
                    if seen > MAX_MEMBER_BYTES or total > MAX_TOTAL_BYTES:
                        raise SourceError(_TOO_LARGE)
        except SourceError:
            raise
        except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError, OSError):
            raise SourceError(_UNREADABLE) from None
    return zf


def _member(zf: zipfile.ZipFile, name: str) -> bytes:
    with zf.open(name) as handle:
        blob = handle.read(MAX_MEMBER_BYTES + 1)
    if len(blob) > MAX_MEMBER_BYTES:
        raise SourceError(_TOO_LARGE)
    return blob


# -- DOCX --------------------------------------------------------------------------------------------------

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_W14 = "{http://schemas.microsoft.com/office/word/2010/wordml}"
_MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
_TRUE_OFF = {"0", "false", "off"}
_FIELDS = {"FORMCHECKBOX": "checkbox", "FORMTEXT": "text", "FORMDROPDOWN": "choice"}


def _on(el: Any) -> bool:
    """A boolean property element: present without ``val`` means true."""
    val = el.get(_W + "val")
    return val is None or val.lower() not in _TRUE_OFF


class _Docx:
    def __init__(self, src: MarkupSource) -> None:
        self.s = src
        self.ff: list[bool] = []
        self.styles: dict[str, Any] = {}

    def read(self) -> None:
        from docx import Document

        doc = Document(io.BytesIO(self.s.data))
        for style in doc.styles.element.findall(_W + "style"):
            sid = style.get(_W + "styleId")
            if sid:
                self.styles[sid] = style
        self.s.pictures = sum(1 for rel in doc.part.rels.values() if rel.reltype.endswith("/image"))
        self.walk(doc.element.body, "paragraph")

    # body -----------------------------------------------------------------------------------------------

    def walk(self, container: Any, kind: str) -> None:
        for child in container:
            if child.tag == _W + "p":
                self.paragraph(child, kind)
            elif child.tag == _W + "tbl":
                self.table(child)
            elif child.tag == _W + "sdt":
                self.sdt_control(child)
                content = child.find(_W + "sdtContent")
                if content is not None:
                    self.walk(content, kind)

    def paragraph(self, p: Any, kind: str) -> None:
        text, controls, boxes = self.scan(p)
        if kind == "paragraph":
            level = self.heading_level(p)
            unit_kind = "list_item" if self.is_list(p) else "paragraph"
            if level is not None:
                self.s._heading(text, level)
            else:
                self.s._unit(text, unit_kind)
        else:
            self.s._unit(text, kind)
        for ctl in controls:
            self.s._control(*ctl)
        for box in boxes:
            self.walk(box, "text_box")

    def scan(self, p: Any) -> tuple[str, list[tuple[str, str]], list[Any]]:
        parts: list[str] = []
        controls: list[tuple[str, str]] = []
        boxes: list[Any] = []
        self.visit(p, parts, controls, boxes)
        return "".join(parts), controls, boxes

    def visit(self, el: Any, parts: list[str], controls: list[Any], boxes: list[Any]) -> None:
        for ch in el:
            tag = ch.tag
            if tag == _W + "t":
                parts.append(ch.text or "")
            elif tag in (_W + "tab", _W + "br", _W + "cr"):
                parts.append(" ")
            elif tag == _W + "txbxContent":
                boxes.append(ch)
            elif tag == _MC + "Fallback":
                continue
            elif tag == _W + "sdtPr":
                found = self.sdt_kind(ch)
                if found:
                    controls.append(found)
            elif tag == _W + "fldSimple":
                token = _field_token(ch.get(_W + "instr") or "")
                if token and ch.find(".//" + _W + "ffData") is None:
                    controls.append((_FIELDS[token], "unknown"))
                self.visit(ch, parts, controls, boxes)
            elif tag == _W + "fldChar":
                kind = ch.get(_W + "fldCharType")
                if kind == "begin":
                    self.ff.append(ch.find(_W + "ffData") is not None)
                elif kind == "end" and self.ff:
                    self.ff.pop()
                self.visit(ch, parts, controls, boxes)
            elif tag == _W + "instrText":
                token = _field_token(ch.text or "")
                if token and not (self.ff and self.ff[-1]):
                    controls.append((_FIELDS[token], "unknown"))
            elif tag == _W + "ffData":
                controls.append(self.ff_data(ch))
            else:
                self.visit(ch, parts, controls, boxes)

    def ff_data(self, ff: Any) -> tuple[str, str]:
        box = ff.find(_W + "checkBox")
        if box is not None:
            checked = box.find(_W + "checked")
            if checked is not None:
                return "checkbox", "selected" if _on(checked) else "unselected"
            default = box.find(_W + "default")
            return "checkbox", "selected" if default is not None and _on(default) else "unselected"
        if ff.find(_W + "ddList") is not None:
            dd = ff.find(_W + "ddList")
            chosen = dd.find(_W + "result") is not None or dd.find(_W + "default") is not None
            return "choice", "selected" if chosen else "unanswered"
        text = ff.find(_W + "textInput")
        if text is not None:
            default = text.find(_W + "default")
            return "text", "selected" if default is not None and default.get(_W + "val") else "unanswered"
        return "other", "unknown"

    def sdt_kind(self, pr: Any) -> tuple[str, str] | None:
        box = pr.find(_W14 + "checkbox")
        if box is not None:
            checked = box.find(_W14 + "checked")
            val = (checked.get(_W14 + "val") if checked is not None else "0") or "0"
            return "checkbox", "unselected" if val.lower() in _TRUE_OFF else "selected"
        placeholder = pr.find(_W + "showingPlcHdr") is not None
        kinds = (("dropDownList", "choice"), ("comboBox", "choice"), ("text", "text"), ("date", "text"))
        for name, kind in kinds:
            if pr.find(_W + name) is not None:
                return kind, "unanswered" if placeholder else "selected"
        return None

    def sdt_control(self, sdt: Any) -> None:
        pr = sdt.find(_W + "sdtPr")
        found = self.sdt_kind(pr) if pr is not None else None
        if found:
            self.s._control(*found)

    # headings ---------------------------------------------------------------------------------------------

    def style_chain(self, p: Any) -> list[Any]:
        ppr = p.find(_W + "pPr")
        sid = None
        if ppr is not None and ppr.find(_W + "pStyle") is not None:
            sid = ppr.find(_W + "pStyle").get(_W + "val")
        chain: list[Any] = []
        while sid and sid in self.styles and len(chain) < 20:
            style = self.styles[sid]
            chain.append(style)
            based = style.find(_W + "basedOn")
            sid = based.get(_W + "val") if based is not None else None
        return chain

    def heading_level(self, p: Any) -> int | None:
        ppr = p.find(_W + "pPr")
        chain = self.style_chain(p)
        for style in chain:
            name = style.find(_W + "name")
            label = (name.get(_W + "val") if name is not None else "").lower()
            if label == "title":
                return 0
            if label.startswith("heading ") and label[8:].isdigit():
                return int(label[8:])
        for holder in [ppr] + [st.find(_W + "pPr") for st in chain]:
            if holder is None:
                continue
            lvl = holder.find(_W + "outlineLvl")
            if lvl is not None and (lvl.get(_W + "val") or "9").isdigit() and int(lvl.get(_W + "val")) < 9:
                return int(lvl.get(_W + "val")) + 1
        return None

    def is_list(self, p: Any) -> bool:
        ppr = p.find(_W + "pPr")
        if ppr is not None and ppr.find(_W + "numPr") is not None:
            return True
        for style in self.style_chain(p):
            name = style.find(_W + "name")
            if name is not None and (name.get(_W + "val") or "").lower().startswith("list"):
                return True
        return False

    # tables -----------------------------------------------------------------------------------------------

    def table(self, tbl: Any) -> None:
        s = self.s
        index = len(s.tables)
        s.tables.append(None)  # type: ignore[arg-type]  # the parent comes first, nested tables after it
        raw: list[list[Any]] = []
        header: set[int] = set()
        origin: dict[int, list[Any]] = {}
        trs = tbl.findall(_W + "tr")
        nested: list[Any] = []
        for r, tr in enumerate(trs):
            pr = tr.find(_W + "trPr")
            col = 0
            if pr is not None:
                mark = pr.find(_W + "tblHeader")
                if mark is not None and _on(mark):
                    header.add(r)
                before = pr.find(_W + "gridBefore")
                if before is not None and (before.get(_W + "val") or "").isdigit():
                    col = min(int(before.get(_W + "val")), MAX_SPAN)
            for tc in tr.findall(_W + "tc"):
                tcpr = tc.find(_W + "tcPr")
                span = 1
                merge = None
                if tcpr is not None:
                    gs = tcpr.find(_W + "gridSpan")
                    if gs is not None and (gs.get(_W + "val") or "").isdigit():
                        span = max(1, min(int(gs.get(_W + "val")), MAX_SPAN))
                    merge = tcpr.find(_W + "vMerge")
                s._budget(1)
                if merge is not None and merge.get(_W + "val") in (None, "continue") and col in origin:
                    origin[col][3] += 1
                    col += span
                    continue
                text, controls, boxes, inner = self.cell(tc)
                s._unit(text, "cell")
                for ctl in controls:
                    s._control(*ctl)
                for box in boxes:
                    self.walk(box, "text_box")
                nested.extend(inner)
                rec: list[Any] = [r, col, norm(text), 1, span]
                raw.append(rec)
                if merge is not None and merge.get(_W + "val") == "restart":
                    origin[col] = rec
                else:
                    origin.pop(col, None)
                col += span
            for inner_table in nested:
                self.table(inner_table)
            nested = []
        rows = _grid([tuple(x) for x in raw], len(trs), s._budget)  # type: ignore[misc]
        s.tables[index] = MTable(index, rows, frozenset(header) or None, None)

    def cell(self, tc: Any) -> tuple[str, list[tuple[str, str]], list[Any], list[Any]]:
        texts: list[str] = []
        controls: list[tuple[str, str]] = []
        boxes: list[Any] = []
        inner: list[Any] = []

        def go(container: Any) -> None:
            for child in container:
                if child.tag == _W + "p":
                    text, ctl, bx = self.scan(child)
                    texts.append(text)
                    controls.extend(ctl)
                    boxes.extend(bx)
                elif child.tag == _W + "tbl":
                    inner.append(child)
                elif child.tag == _W + "sdt":
                    pr = child.find(_W + "sdtPr")
                    found = self.sdt_kind(pr) if pr is not None else None
                    if found:
                        controls.append(found)
                    content = child.find(_W + "sdtContent")
                    if content is not None:
                        go(content)

        go(tc)
        return " ".join(texts), controls, boxes, inner


def _field_token(instr: str) -> str | None:
    for word in instr.split():
        if word.upper() in _FIELDS:
            return word.upper()
    return None


# -- PPTX --------------------------------------------------------------------------------------------------

_P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"


class _Pptx:
    def __init__(self, src: MarkupSource) -> None:
        self.s = src

    def read(self) -> None:
        from pptx import Presentation

        prs = Presentation(io.BytesIO(self.s.data))
        for slide in prs.slides:
            self.shapes(slide.shapes)
            for el in slide.element.iter():
                if el.tag == _P + "control":
                    self.s._control("other", "unknown")

    def shapes(self, shapes: Any) -> None:
        from pptx.enum.shapes import PP_PLACEHOLDER

        for shape in shapes:
            tag = shape._element.tag
            if tag == _P + "grpSp":
                self.shapes(shape.shapes)
            elif tag == _P + "pic":
                self.s.pictures += 1
            elif shape.has_table:
                self.table(shape.table)
            elif shape.has_text_frame:
                text = shape.text_frame.text
                title = shape.is_placeholder and shape.placeholder_format.type in (
                    PP_PLACEHOLDER.TITLE,
                    PP_PLACEHOLDER.CENTER_TITLE,
                )
                if title:
                    self.s._heading(text, 1, "slide_text")
                else:
                    self.s._unit(text, "slide_text")

    def table(self, table: Any) -> None:
        s = self.s
        index = len(s.tables)
        s.tables.append(None)  # type: ignore[arg-type]
        trs = table._tbl.findall(_A + "tr")
        raw: list[tuple[int, int, str, int, int]] = []
        for r, tr in enumerate(trs):
            for c, tc in enumerate(tr.findall(_A + "tc")):
                s._budget(1)
                if tc.get("hMerge") in ("1", "true") or tc.get("vMerge") in ("1", "true"):
                    continue
                cs = _span(tc.get("gridSpan"))
                rs = _span(tc.get("rowSpan"))
                paras = ("".join(t.text or "" for t in p.iter(_A + "t")) for p in tc.iter(_A + "p"))
                text = norm(" ".join(paras))
                s._unit(text, "cell")
                raw.append((r, c, text, rs, cs))
        rows = _grid(raw, len(trs), s._budget)
        first = table._tbl.find(_A + "tblPr")
        flagged = first is not None and first.get("firstRow") in ("1", "true") and bool(trs)
        s.tables[index] = MTable(index, rows, frozenset({0}) if flagged else None, None)


def _span(value: str | None) -> int:
    if value and value.isdigit():
        return max(1, min(int(value), MAX_SPAN))
    return 1


# -- XLSX --------------------------------------------------------------------------------------------------

_S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_PKG = "{http://schemas.openxmlformats.org/package/2006/relationships}"


class _Xlsx:
    def __init__(self, src: MarkupSource, zf: zipfile.ZipFile) -> None:
        self.s = src
        self.zf = zf

    def read(self) -> None:
        from openpyxl import load_workbook

        wb = load_workbook(io.BytesIO(self.s.data), data_only=True)
        for ws in wb.worksheets:
            if ws.sheet_state == "visible":
                self.sheet(ws)
        self.controls()
        self.s.pictures = sum(
            1 for i in self.zf.infolist() if not i.is_dir() and i.filename.startswith("xl/media/")
        )

    def sheet(self, ws: Any) -> None:
        from openpyxl.utils import range_boundaries

        s = self.s
        name = norm(str(ws.title))
        if name:
            s.headings.append(MHeading(name, 1, s._tick()))
        merged = [range_boundaries(str(rng)) for rng in ws.merged_cells.ranges]
        cells: dict[tuple[int, int], str] = {}
        if ws.max_row and ws.max_column:
            if ws.max_row * ws.max_column > MAX_CELLS:
                raise SourceError(_TOO_LARGE)
            for row in ws.iter_rows():
                for cell in row:
                    value = cell.value
                    if value is None or cell.__class__.__name__ == "MergedCell":
                        continue
                    text = value.isoformat() if hasattr(value, "isoformat") else str(value)
                    text = norm(text)
                    if text:
                        cells[(cell.row, cell.column)] = text
        if not cells:
            return
        rows_ = [r for r, _ in cells] + [m[1] for m in merged] + [m[3] for m in merged]
        cols_ = [c for _, c in cells] + [m[0] for m in merged] + [m[2] for m in merged]
        top, bottom, left, right = min(rows_), max(rows_), min(cols_), max(cols_)
        nrows = bottom - top + 1
        s._budget(nrows * (right - left + 1))
        spans = {(m[1], m[0]): (m[3] - m[1] + 1, m[2] - m[0] + 1) for m in merged}
        covered = {
            (r, c)
            for (r0, c0), (rs, cs) in spans.items()
            for r in range(r0, r0 + rs)
            for c in range(c0, c0 + cs)
            if (r, c) != (r0, c0)
        }
        raw: list[tuple[int, int, str, int, int]] = []
        for (r, c), text in sorted(cells.items()):
            s._unit(text, "sheet_cell")
            if (r, c) in covered:
                continue
            rs, cs = spans.get((r, c), (1, 1))
            raw.append((r - top, c - left, text, rs, cs))
        for (r, c), (rs, cs) in spans.items():
            if (r, c) not in cells and (rs, cs) != (1, 1):
                raw.append((r - top, c - left, "", rs, cs))
        raw.sort()
        rows = _grid(raw, nrows, lambda n: None)
        header: set[int] = set()
        for table in ws.tables.values():
            count = table.headerRowCount if table.headerRowCount is not None else 1
            c0, r0, _, _ = range_boundaries(str(table.ref))
            header.update(r0 - top + k for k in range(int(count)) if 0 <= r0 - top + k < nrows)
        s.tables.append(MTable(len(s.tables), rows, frozenset(header) or None, name))

    def controls(self) -> None:
        from defusedxml import ElementTree as DET

        s = self.s
        names = [i.filename for i in self.zf.infolist() if not i.is_dir()]
        for name in sorted(n for n in names if n.startswith("xl/ctrlProps/") and n.endswith(".xml")):
            root = DET.fromstring(_member(self.zf, name))
            kind, state = "other", "unknown"
            if root.get("objectType") == "CheckBox":
                kind = "checkbox"
                states = {"Checked": "selected", "Mixed": "unknown"}
                state = states.get(root.get("checked") or "", "unselected")
            s._control(kind, state)
        for name in sorted(n for n in names if n.startswith("xl/worksheets/") and n.endswith(".xml")):
            prop_ids = self.prop_ids(name)
            fallback = 0
            for event, el in DET.iterparse(io.BytesIO(_member(self.zf, name)), events=("start", "end")):
                if el.tag == _MC + "Fallback":
                    fallback += 1 if event == "start" else -1
                elif event == "start" and el.tag == _S + "control" and not fallback:
                    # a control that points to a ctrlProps member is counted with the member above
                    if el.get(_R + "id") not in prop_ids:
                        s._control("other", "unknown")

    def prop_ids(self, sheet: str) -> set[str]:
        from defusedxml import ElementTree as DET

        base, leaf = sheet.rsplit("/", 1)
        rels = f"{base}/_rels/{leaf}.rels"
        if rels not in self.zf.namelist():
            return set()
        root = DET.fromstring(_member(self.zf, rels))
        rels_ = root.iter(_PKG + "Relationship")
        return {rel.get("Id", "") for rel in rels_ if "ctrlProps" in (rel.get("Target") or "")}


# -- HTML --------------------------------------------------------------------------------------------------

_BLOCKS = frozenset(
    "address article aside blockquote body caption dd details dialog div dl dt fieldset figcaption figure "
    "footer form h1 h2 h3 h4 h5 h6 header hgroup hr li main menu nav ol p pre section summary table "
    "ul".split()
)
_INERT = frozenset({"script", "style", "template", "noscript", "head"})
_CONTROLS = frozenset({"input", "select", "textarea"})
_PICTURES = frozenset({"img", "svg", "canvas", "object", "embed"})
_HEADINGS = {f"h{n}": n for n in range(1, 7)}
_BUTTONS = frozenset({"submit", "button", "reset", "image", "file", "color", "range"})


class _Html:
    def __init__(self, src: MarkupSource) -> None:
        self.s = src

    def read(self) -> None:
        from bs4 import BeautifulSoup

        if len(self.s.data) > MAX_HTML_BYTES:
            raise SourceError(_TOO_LARGE)
        try:
            page: str | bytes = self.s.data.decode("utf-8-sig")  # a page without a charset is UTF-8
        except UnicodeDecodeError:
            page = self.s.data  # bs4 follows the declared charset
        soup = BeautifulSoup(page, "html.parser")
        root = soup.body or soup
        ctx = _Ctx()
        self.flow(root, ctx)
        self.flush(ctx, "html_block")

    # text flow --------------------------------------------------------------------------------------------

    def flow(self, parent: Any, ctx: _Ctx) -> None:
        from bs4 import NavigableString

        for ch in parent.children:
            if isinstance(ch, NavigableString):
                if type(ch) is NavigableString:
                    ctx.buf.append(str(ch))
                continue
            name = (ch.name or "").lower()
            if name in _INERT:
                continue
            if ch.has_attr("hidden"):
                self.hidden_controls(ch)
                continue
            if name == "br":
                ctx.buf.append(" ")
            elif name in _PICTURES:
                self.s.pictures += 1
            elif name in _CONTROLS:
                ctl = self.control(ch, False)
                if ctx.pending or "".join(ctx.buf).strip():
                    ctx.pending.append(ctl)  # it follows the unit of the text it stands in
                else:
                    ctx.buf.clear()
                    self.s._control(*ctl)
            elif name in _BLOCKS:
                self.flush(ctx, "html_block")
                self.block(ch, name)
            else:
                self.flow(ch, ctx)

    def flush(self, ctx: _Ctx, kind: str) -> None:
        self.s._unit(" ".join(ctx.buf), kind)
        for ctl in ctx.pending:
            self.s._control(*ctl)
        ctx.buf.clear()
        ctx.pending.clear()

    def block(self, el: Any, name: str) -> None:
        if name == "table":
            self.table(el)
        elif name in _HEADINGS:
            ctx = _Ctx()
            self.flow(el, ctx)
            self.s._heading(" ".join(ctx.buf), _HEADINGS[name], "html_block")
            for ctl in ctx.pending:
                self.s._control(*ctl)
        else:
            ctx = _Ctx()
            self.flow(el, ctx)
            self.flush(ctx, "html_block")

    def hidden_controls(self, node: Any) -> None:
        name = (node.name or "").lower()
        if name in _INERT:
            return
        if name in _CONTROLS:
            kind, state, _ = self.control(node, True)
            self.s._control(kind, state, True)
        for ch in getattr(node, "children", ()):
            if getattr(ch, "name", None):
                self.hidden_controls(ch)

    def control(self, el: Any, hidden: bool) -> tuple[str, str, bool]:
        name = el.name.lower()
        if name == "select":
            chosen = el.find("option", selected=True) is not None
            return "choice", "selected" if chosen else "unanswered", hidden
        if name == "textarea":
            return "text", "selected" if el.get_text().strip() else "unanswered", hidden
        kind = str(el.get("type") or "text").lower()
        if kind == "hidden":  # its value is never read
            return "other", "unknown", True
        if kind in ("checkbox", "radio"):
            return kind, "selected" if el.has_attr("checked") else "unselected", hidden
        if kind in _BUTTONS:
            return "other", "unknown", hidden
        return "text", "selected" if str(el.get("value") or "").strip() else "unanswered", hidden

    # tables -----------------------------------------------------------------------------------------------

    def cell_text(self, cell: Any) -> tuple[str, list[tuple[str, str, bool]], list[Any]]:
        parts: list[str] = []
        controls: list[tuple[str, str, bool]] = []
        nested: list[Any] = []

        def go(node: Any) -> None:
            from bs4 import NavigableString

            for ch in node.children:
                if isinstance(ch, NavigableString):
                    if type(ch) is NavigableString:
                        parts.append(str(ch))
                    continue
                name = (ch.name or "").lower()
                if name in _INERT:
                    continue
                if ch.has_attr("hidden"):
                    self.hidden_controls(ch)
                elif name == "table":
                    nested.append(ch)
                elif name in _CONTROLS:
                    controls.append(self.control(ch, False))
                elif name in _PICTURES:
                    self.s.pictures += 1
                elif name == "br":
                    parts.append(" ")
                else:
                    go(ch)

        go(cell)
        return " ".join(parts), controls, nested

    def table(self, t: Any) -> None:
        s = self.s
        index = len(s.tables)
        s.tables.append(None)  # type: ignore[arg-type]
        caption = t.find("caption")
        if caption is not None and caption.find_parent("table") is t:
            ctx = _Ctx()
            self.flow(caption, ctx)
            self.flush(ctx, "html_block")
        trs = [tr for tr in t.find_all("tr") if tr.find_parent("table") is t]
        raw: list[tuple[int, int, str, int, int]] = []
        header: set[int] = set()
        occupied: set[tuple[int, int]] = set()
        for r, tr in enumerate(trs):
            cells = tr.find_all(["td", "th"], recursive=False)
            section = tr.find_parent(["thead", "tbody", "tfoot", "table"])
            if cells and (
                (section is not None and section.name == "thead") or all(c.name == "th" for c in cells)
            ):
                header.add(r)
            col = 0
            for cell in cells:
                while (r, col) in occupied:
                    col += 1
                cs = _span(cell.get("colspan"))
                rs = min(_span(cell.get("rowspan")), len(trs) - r)
                s._budget(rs * cs)
                for rr in range(r, r + rs):
                    for cc in range(col, col + cs):
                        occupied.add((rr, cc))
                text, controls, nested = self.cell_text(cell)
                s._unit(text, "cell")
                for ctl in controls:
                    s._control(*ctl)
                for inner in nested:
                    if inner.find_parent("table") is t:
                        self.table(inner)
                raw.append((r, col, norm(text), rs, cs))
                col += cs
        rows = _grid(raw, len(trs), lambda n: None)
        s.tables[index] = MTable(index, rows, frozenset(header) or None, None)


class _Ctx:
    """The inline text and the controls of the block being read."""

    def __init__(self) -> None:
        self.buf: list[str] = []
        self.pending: list[tuple[str, str, bool]] = []
