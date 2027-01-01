"""Evidence: the text layer against an independent reading, and the reading of a document (plan 163, 3.9).

``text_agreement`` (version 1) takes the text lines of the original, reads each by OCR (Tesseract, through the
command of the settings; at most ``MAX_AREAS`` areas per document, digit lines first) and compares three
things: the digits of the recognized document, the text layer and the OCR reading. The OCR reading is the
independent witness, so the question at each line is whether the recognized document agrees with it:

- a number of the OCR reading that the recognized page does not hold is ``ocr_number_not_in_reading``;
- a word of the text layer that the OCR reading does not hold, where the OCR reading is otherwise sound, is
  ``word_differs_from_ocr``;
- loss is judged by place: a number that the OCR reading of a line has and the recognized page lacks is one
  item at that line, with the figure of that line only, never a count of characters of the page;
- ``unreadable_characters`` is a text layer with replacement, control or private-use characters;
- ``areas_not_read`` says with its numbers how many areas were left out by the bound.

A text layer that differs from the OCR reading is *doubted* at that line, and the line is remembered with the
source (``line_readings``) so that ``cross_recognition`` can ask whether a text layer decides a difference.
Without a text layer on any page of the document, or with no OCR engine, the check answers ``not_run``.

This module also holds ``read``, the shape of a recognized document that the content checks share, and
``find_line``, which locates a text in the words of a page. Items never hold a word.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import unicodedata
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from kh_convert.evidence import MAX_NUMBERS, Item, Measurement, finish, not_run
from kh_convert.evidence.source import Box, Source, SourcePage

VERSION = 1
KINDS = ("pdf", "raster")
MAX_AREAS = 200  # OCR calls per document
MAX_SOURCE_PAGES = 2000  # pages of a picture that are looked at
OCR_SCALE = 3.0
OCR_TIMEOUT = 20
LINE_PAD = 2.0  # points around a line that is read
DIGITS = re.compile(r"\d+")
UNREADABLE = re.compile("[\ufffd\x00-\x08\x0b\x0c\x0e-\x1f\ue000-\uf8ff]")
WORD = re.compile(r"[^\W\d_]{4,}")


class OcrUnavailable(Exception):
    """No OCR engine can be started."""


# --- the recognized document in the shape the content checks use ---


@dataclass
class Control:
    label: str
    state: str  # selected | unselected | unanswered | conflict
    page: int
    box: Box | None = None  # top left origin, in the page size of the reading; None when the item has none


@dataclass
class Heading:
    text: str
    level: int
    page: int


@dataclass
class Pair:
    label: str | None
    value: str
    period: str | None
    page: int


@dataclass
class Cell:
    row: int
    col: int
    text: str
    header: bool
    rows: int  # row span


@dataclass
class Grid:
    page: int
    rows: int
    cols: int
    cells: list[Cell]


@dataclass
class Reading:
    strings: dict[int, list[str]] = field(default_factory=dict)  # every text of a page
    plain: dict[int, list[str]] = field(default_factory=dict)  # the texts that are no heading and no cell
    headings: list[Heading] = field(default_factory=list)
    controls: dict[int, list[Control]] = field(default_factory=dict)
    pairs: list[Pair] = field(default_factory=list)
    grids: list[Grid] = field(default_factory=list)

    @property
    def pages(self) -> list[int]:
        return sorted(self.strings)


def _box_of(document: Any, item: Any) -> Box | None:
    """The box of the first provenance of ``item`` with the origin at the top left, or None."""
    try:
        prov = item.prov[0]
        height = float(document.pages[prov.page_no].size.height)
        b = prov.bbox.to_top_left_origin(height)
        return (float(b.l), float(b.t), float(b.r), float(b.b))
    except (AttributeError, KeyError, IndexError, TypeError, ValueError):
        return None


def read(document: Any) -> Reading:
    """The texts, headings, controls, label-value pairs and tables of a document, by page."""
    from docling_core.types.doc import DocItemLabel, KeyValueItem, SectionHeaderItem, TableItem, TextItem
    from docling_core.types.doc.items.key_value import GraphCellLabel

    out = Reading()
    states = {DocItemLabel.CHECKBOX_SELECTED: "selected", DocItemLabel.CHECKBOX_UNSELECTED: "unselected"}
    for item, _ in document.iterate_items():
        if not getattr(item, "prov", None):
            continue
        page = int(item.prov[0].page_no)
        strings = out.strings.setdefault(page, [])
        plain = out.plain.setdefault(page, [])
        if isinstance(item, SectionHeaderItem):
            out.headings.append(Heading(item.text, int(item.level), page))
            strings.append(item.text)
        elif isinstance(item, TableItem):
            cells = [
                Cell(
                    c.start_row_offset_idx,
                    c.start_col_offset_idx,
                    c.text,
                    bool(c.column_header),
                    int(c.row_span),
                )
                for c in item.data.table_cells
            ]
            out.grids.append(Grid(page, item.data.num_rows, item.data.num_cols, cells))
            strings += [c.text for c in cells]
            captions = [ref.resolve(document).text for ref in item.captions]
            strings += captions
            plain += captions
        elif isinstance(item, KeyValueItem):
            by_label: dict[Any, str] = {}
            for cell in item.graph.cells:
                by_label.setdefault(cell.label, cell.text)
            key = by_label.get(GraphCellLabel.KEY)
            # the state word of a control is a state, not a text of the page
            shown = [c.text for c in item.graph.cells if c.label != GraphCellLabel.CHECKBOX]
            strings += shown
            plain += shown
            if GraphCellLabel.CHECKBOX in by_label:
                out.controls.setdefault(page, []).append(
                    Control(key or "", by_label[GraphCellLabel.CHECKBOX], page, _box_of(document, item))
                )
            elif GraphCellLabel.VALUE in by_label:
                out.pairs.append(
                    Pair(key, by_label[GraphCellLabel.VALUE], by_label.get(GraphCellLabel.UNSPECIFIED), page)
                )
        elif isinstance(item, TextItem):
            if item.label in states:
                out.controls.setdefault(page, []).append(
                    Control(item.text, states[item.label], page, _box_of(document, item))
                )
            strings.append(item.text)
            plain.append(item.text)
    return out


# --- words of the original ---


def norm(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def words_of(text: str) -> list[str]:
    return norm(text).split()


def numbers(text: str) -> list[str]:
    """The runs of digits of a text (a space inside a number is a boundary on both sides of a comparison)."""
    return DIGITS.findall(unicodedata.normalize("NFKC", text))


def lines(page: SourcePage) -> list[list[int]]:
    """Word indexes grouped into text lines, top to bottom, each line left to right."""
    order = sorted(range(len(page.words)), key=lambda i: page.words[i].centre[1])
    grouped: list[list[int]] = []
    for i in order:
        word = page.words[i]
        if grouped:
            last = page.words[grouped[-1][0]]
            if abs(word.centre[1] - last.centre[1]) < 0.5 * max(word.box[3] - word.box[1], 1.0):
                grouped[-1].append(i)
                continue
        grouped.append([i])
    return [sorted(line, key=lambda j: page.words[j].box[0]) for line in grouped]


def union(boxes: list[Box]) -> Box:
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def find_line(page: SourcePage, text: str) -> Box | None:
    """The box of the words of ``page`` that read ``text`` (a run of words in one line), or None."""
    wanted = words_of(text)
    if not wanted:
        return None
    for line in lines(page):
        tokens = [" ".join(words_of(page.words[i].text)) for i in line]
        for start in range(len(tokens) - len(wanted) + 1):
            if tokens[start : start + len(wanted)] == wanted:
                return union([page.words[i].box for i in line[start : start + len(wanted)]])
    return None


def find_number(page: SourcePage, digits: str) -> Box | None:
    """The box of the first word of ``page`` whose digits are ``digits``."""
    for word in page.words:
        runs = numbers(word.text)
        if digits in runs or "".join(runs) == digits:
            return word.box
    return None


# --- OCR ---


def _settings(source: Source) -> Any:
    return source.cache.get("settings")


def read_area(source: Source, number: int, box: Box) -> str | None:
    """The OCR reading of one area of page ``number`` (None when this area could not be read).

    Tesseract is started with the command of the settings (``tesseract_cmd``, default ``tesseract``) and the
    languages of ``ocr_lang`` (default ``eng``); an engine that cannot be started raises ``OcrUnavailable``.
    """
    import io

    from kh_convert.evidence import source as source_module

    settings = _settings(source)
    command = getattr(settings, "tesseract_cmd", None) or "tesseract"
    if shutil.which(command) is None:
        raise OcrUnavailable
    language = getattr(settings, "ocr_lang", None) or "eng"
    page = source.page(number)
    if page is None:
        return None
    left, top, right, bottom = box
    crop = (
        max(left - LINE_PAD, 0.0),
        max(page.height - bottom - LINE_PAD, 0.0),
        max(page.width - right - LINE_PAD, 0.0),
        max(top - LINE_PAD, 0.0),
    )
    with source_module._LOCK:  # noqa: SLF001 - pdfium is not thread safe
        sized = source._sizes[number - 1]  # noqa: SLF001
        try:
            image = sized.render(scale=OCR_SCALE, crop=crop).to_pil().convert("L")
        finally:
            sized.close()
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    try:
        done = subprocess.run(  # noqa: S603 - the command is the administrator's setting
            [command, "stdin", "stdout", "--psm", "7", "-l", language],
            input=buffer.getvalue(),
            capture_output=True,
            timeout=OCR_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None
    except OSError as exc:
        raise OcrUnavailable from exc
    if done.returncode != 0:
        return None
    return done.stdout.decode("utf-8", "replace").strip()


@dataclass
class LineRead:
    page: int
    box: Box
    text: str  # the text layer of the line
    ocr: str | None  # the OCR reading; None when the area was not read

    @property
    def state(self) -> str:
        """``unread``, ``doubted`` (the layer and the reading differ in a number or a word) or ``agreed``."""
        if self.ocr is None:
            return "unread"
        if numbers(self.text) != numbers(self.ocr):
            return "doubted"
        mine, theirs = set(WORD.findall(norm(self.text))), set(WORD.findall(norm(self.ocr)))
        if theirs and len(theirs & mine) * 2 >= len(theirs) and (mine - theirs):
            return "doubted"
        return "agreed"


@dataclass
class Readings:
    lines: dict[int, list[LineRead]]
    unread: int  # areas that were left out by the bound or could not be read
    total: int
    engine: bool  # False when no OCR engine could be started


def line_readings(source: Source, document: Any) -> Readings:
    """Every text line of the pages of ``document``, read by OCR up to the bound; kept on the source."""
    key = ("ocr", id(document))
    cached = source.cache.get(key)
    if cached is not None:
        return cached  # type: ignore[no-any-return]
    candidates: list[LineRead] = []
    for number in read(document).pages:
        page = source.page(number)
        if page is None or not page.has_text_layer:
            continue
        for line in lines(page):
            text = " ".join(page.words[i].text for i in line)
            box = union([page.words[i].box for i in line])
            if not any(ch.isalnum() for ch in text):
                continue
            candidates.append(LineRead(number, box, text, None))
    # digit lines first: the digits are what a text layer gets wrong without a trace
    order = sorted(range(len(candidates)), key=lambda i: (not DIGITS.search(candidates[i].text), i))
    engine = True
    unread = 0
    for rank, i in enumerate(order):
        item = candidates[i]
        if rank >= MAX_AREAS or not engine:
            unread += 1
            continue
        try:
            item.ocr = read_area(source, item.page, item.box)
        except OcrUnavailable:
            engine = False
            unread += 1
            continue
        if item.ocr is None:
            unread += 1
    by_page: dict[int, list[LineRead]] = {}
    for item in candidates:
        by_page.setdefault(item.page, []).append(item)
    result = Readings(by_page, unread, len(candidates), engine)
    source.cache[key] = result
    return result


# --- the check ---


def _independent(reading: Any) -> bool | None:
    """Whether ``reading`` (how the document was made) is independent of the OCR engine of the evidence;
    None when it is not known."""
    if not isinstance(reading, Mapping):
        return None
    if reading.get("pipeline") == "vlm":
        return True
    engine = reading.get("ocr_engine")
    return isinstance(engine, str) and engine != "tesseract"


def _ocr_lines(page: SourcePage) -> list[tuple[Box, list[str]]]:
    """The OCR words of a picture page grouped into lines (word centres within half a line height): the box
    of each line and its runs of digits."""
    found: list[tuple[Box, list[str]]] = []
    for line in lines(page):
        words = [page.words[i] for i in line]
        found.append((union([w.box for w in words]), numbers(" ".join(w.text for w in words))))
    return found


def _raster_text_agreement(source: Any, document: Any) -> Measurement:
    check = "text_agreement"
    independent = _independent(source.cache.get("reading"))
    if independent is None:
        return not_run(check, VERSION, "reading_unknown")
    if not independent:
        return not_run(check, VERSION, "ocr_not_independent")
    reading = read(document)
    for number in range(1, min(source.pages, MAX_SOURCE_PAGES) + 1):  # the words of every page, once
        source.page(number)
    if source.cache.get("ocr") == "unavailable":
        return not_run(check, VERSION, "ocr_unavailable")
    pages = [n for n in reading.pages if (p := source.page(n)) is not None and p.has_words]
    if not pages:
        return not_run(check, VERSION, "no_ocr_words")
    items: list[Item] = []
    for number in pages:
        page = source.page(number)
        assert page is not None
        held = Counter(n for text in reading.strings[number] for n in numbers(text))
        for box, runs in _ocr_lines(page):
            missing = 0
            for run in runs:
                if held[run] > 0:
                    held[run] -= 1
                else:
                    missing += 1
            if missing:
                items.append(Item("ocr_number_not_in_reading", number, box, (float(missing),)))
        items += [
            Item("unreadable_characters", number) for t in reading.strings[number] if UNREADABLE.search(t)
        ]
    unread = [
        float(n)
        for n in range(1, min(source.pages, MAX_SOURCE_PAGES) + 1)
        if (p := source.page(n)) is None or not p.has_words or p.truncated
    ]
    if unread:
        items.append(Item("areas_not_read", None, None, tuple(unread[:MAX_NUMBERS])))
    return finish(check, VERSION, items)


def text_agreement(source: Source, document: Any) -> Measurement:
    check = "text_agreement"
    if getattr(source, "kind", "pdf") == "raster":
        return _raster_text_agreement(source, document)
    reading = read(document)
    pages = [n for n in reading.pages if (p := source.page(n)) is not None and p.has_text_layer]
    if not pages:
        return not_run(check, VERSION, "no_text_layer")
    done = line_readings(source, document)
    if not done.engine:
        return not_run(check, VERSION, "ocr_unavailable")
    items: list[Item] = []
    for number in pages:
        page = source.page(number)
        assert page is not None
        held = Counter(n for text in reading.strings[number] for n in numbers(text))
        for line in done.lines.get(number, []):
            if UNREADABLE.search(line.text):
                items.append(Item("unreadable_characters", number, line.box))
            if line.ocr is None:
                continue
            missing = []
            for run in numbers(line.ocr):
                if held[run] > 0:
                    held[run] -= 1
                else:
                    missing.append(run)
            if missing:
                items.append(Item("ocr_number_not_in_reading", number, line.box, (float(len(missing)),)))
            theirs = set(WORD.findall(norm(line.ocr)))
            mine = WORD.findall(norm(line.text))
            sound = bool(theirs) and len(theirs & set(mine)) * 2 >= len(theirs)
            odd = [w for w in mine if w not in theirs]
            if sound and odd:
                items.append(Item("word_differs_from_ocr", number, line.box, (float(len(odd)),)))
    if done.unread:
        items.append(Item("areas_not_read", None, None, (float(done.unread), float(done.total))))
    return finish(check, VERSION, items)


def check(source: Source, document: Any) -> list[Measurement]:
    return [text_agreement(source, document)]
