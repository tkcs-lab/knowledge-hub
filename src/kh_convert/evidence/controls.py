"""Evidence for controls and labels (plan 163, 3.9): ``control_state`` and ``label_value``, each version 1.

``control_state`` looks at what the page itself shows of a control and compares it with the recognized one.
The page shows a control in one of three ways: a form field (value, appearance state and a mark drawn over it
are three separate facts, read with pdfium), a drawn square with or without a mark in it, or a typed sign
(``[x]``, ``( )``). From the facts one state follows: ``selected``, ``unselected``, ``unanswered`` (a field
without value and with the appearance off) or ``conflict`` (the facts disagree: nobody can say). The
controls of a page and the recognized ones are both in reading order and are aligned by that order with the
states as a guide, so that one that is missing does not shift the others. Findings: a state that differs, a
control that the page has and the reading lacks or gave up on, a recognized control with no mark on the
page (an empty cell reported as a check box), evidence that disagrees with itself where the reading has
chosen a state, and a field whose value differs from the reading. Hidden fields are counted and never named:
the only finding about them is a recognized text that holds a hidden value, and it says how many hidden
fields the page has and nothing else. A page without a text layer and without form fields that the reading
gives controls is an item too: its controls cannot be checked.

``label_value`` finds a value, an amount or a period without a label: a label-value pair that has no label,
a period with no label, a body row of a table whose only texts are numbers.

Items hold codes, pages, boxes and numbers; never a word, a label or a value.
"""

from __future__ import annotations

import ctypes
import re
from dataclasses import dataclass
from typing import Any

from kh_convert.evidence import Item, Measurement, finish, not_run
from kh_convert.evidence.source import Box, Source, SourcePage
from kh_convert.evidence.text import find_line, find_number, lines, norm, read, union

VERSION = 1
KINDS = ("pdf", "raster")
MAX_PAGES = 2000
SQUARE = (6.0, 20.0)  # points; the side of a drawn check box
SQUARE_ASPECT = 1.2
TYPED = re.compile(r"^[\[(]\s*([xX✓✔✗×]?)\s*[\])]$")
SIGNS = {"☐": "unselected", "☑": "selected", "☒": "selected", "✓": "selected", "✔": "selected"}
NUMERIC = re.compile(r"^[-+(]?\d[\d\s.,]*\)?\s*%?$")
UNRESOLVED = frozenset({"unresolved", "unknown", ""})
HIDDEN_FLAGS = 2 | 32  # hidden, no view
# The findings of ``control_state`` whose box is a control that the page itself shows and whose state the
# reading does not give: ``table_text_coverage`` marks the table cell that holds such a control (fix-5)
DOUBTED_CONTROL = frozenset(
    {
        "control_without_result",
        "control_state_differs",
        "control_evidence_inconsistent",
        "control_conflict_not_in_evidence",
        "control_not_recognized",
        "mark_unreadable",
    }
)
MIN_HIDDEN_VALUE = 3


@dataclass
class Mark:
    box: Box
    state: str  # selected | unselected | unanswered | conflict


@dataclass
class PageEvidence:
    controls: list[Mark]
    fields: list[tuple[Box, str]]  # visible text fields with a value
    hidden: list[str]  # the values of hidden fields; they never leave this module's comparison


# --- what the page shows ---


def _string(raw: Any, annot: Any, key: str) -> str | None:
    n = raw.FPDFAnnot_GetStringValue(annot, key.encode(), None, 0)
    if n <= 2:
        return "" if raw.FPDFAnnot_HasKey(annot, key.encode()) else None
    buffer = (ctypes.c_ushort * (n // 2 + 1))()
    raw.FPDFAnnot_GetStringValue(annot, key.encode(), buffer, n)
    return bytes(buffer)[: n - 2].decode("utf-16le", "replace")


def _field_value(raw: Any, env: Any, annot: Any) -> str:
    n = raw.FPDFAnnot_GetFormFieldValue(env, annot, None, 0)
    if n <= 2:
        return ""
    buffer = (ctypes.c_ushort * (n // 2 + 1))()
    raw.FPDFAnnot_GetFormFieldValue(env, annot, buffer, n)
    return bytes(buffer)[: n - 2].decode("utf-16le", "replace")


def _paths(page: Any) -> list[tuple[Box, bool, bool, int]]:
    """Path objects as ``(bounds, filled, stroked, segments)``; bounds are left, bottom, right, top."""
    import pypdfium2.raw as raw

    found: list[tuple[Box, bool, bool, int]] = []
    for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_PATH], max_depth=4):
        fill, stroke = ctypes.c_int(), ctypes.c_int()
        if not raw.FPDFPath_GetDrawMode(obj.raw, fill, stroke):
            continue
        found.append(
            (
                tuple(float(v) for v in obj.get_bounds()),
                bool(fill.value),
                bool(stroke.value),
                int(raw.FPDFPath_CountSegments(obj.raw)),
            )
        )  # type: ignore[arg-type]
        if len(found) >= 20000:
            break
    return found


def _marked(paths: list[tuple[Box, bool, bool, int]], box: Box) -> bool:
    """A path inside ``box`` (left, bottom, right, top in page space) that is not the outline of the box."""
    left, bottom, right, top = box
    width, height = right - left, top - bottom
    for (x0, b, r, t), filled, stroked, segments in paths:
        cx, cy = (x0 + r) / 2, (b + t) / 2
        if not (left - 1.5 <= cx <= right + 1.5 and bottom - 1.5 <= cy <= top + 1.5):
            continue
        size_w, size_h = r - x0, t - b
        if size_w > width * 1.4 or size_h > height * 1.4:
            continue
        outline = (
            stroked and not filled and segments >= 4 and size_w >= 0.8 * width and size_h >= 0.8 * height
        )
        if not outline:
            return True
    return False


def _widgets(
    source: Source, number: int, page: SourcePage, paths: list[tuple[Box, bool, bool, int]]
) -> PageEvidence:
    import pypdfium2 as pdfium
    import pypdfium2.raw as raw

    marks: list[Mark] = []
    fields: list[tuple[Box, str]] = []
    hidden: list[str] = []
    document = pdfium.PdfDocument(source.data)
    try:
        document.init_forms()
        env = document.formenv.raw if document.formenv else None
        if env is None:
            return PageEvidence([], [], [])
        sized = document[number - 1]
        try:
            for index in range(raw.FPDFPage_GetAnnotCount(sized.raw)):
                annot = raw.FPDFPage_GetAnnot(sized.raw, index)
                try:
                    if raw.FPDFAnnot_GetSubtype(annot) != raw.FPDF_ANNOT_WIDGET:
                        continue
                    kind = raw.FPDFAnnot_GetFormFieldType(env, annot)
                    rect = raw.FS_RECTF()
                    if not raw.FPDFAnnot_GetRect(annot, rect):
                        continue
                    page_box = (float(rect.left), float(rect.bottom), float(rect.right), float(rect.top))
                    box = (page_box[0], page.height - page_box[3], page_box[2], page.height - page_box[1])
                    hides = bool(raw.FPDFAnnot_GetFlags(annot) & HIDDEN_FLAGS)
                    if kind in (raw.FPDF_FORMFIELD_TEXTFIELD, raw.FPDF_FORMFIELD_COMBOBOX):
                        value = _field_value(raw, env, annot)
                        if hides:
                            hidden.append(value)
                        elif value:
                            fields.append((box, value))
                    elif kind in (raw.FPDF_FORMFIELD_CHECKBOX, raw.FPDF_FORMFIELD_RADIOBUTTON):
                        if hides:
                            hidden.append("")
                            continue
                        marks.append(Mark(box, _control_state(raw, env, annot, kind, page_box, paths)))
                finally:
                    raw.FPDFPage_CloseAnnot(annot)
        finally:
            sized.close()
    finally:
        document.close()
    return PageEvidence(marks, fields, hidden)


def _control_state(raw: Any, env: Any, annot: Any, kind: int, page_box: Box, paths: Any) -> str:
    """One state from the three facts: the value, the appearance state and a mark drawn on the page."""
    appearance_on = bool(raw.FPDFAnnot_IsChecked(env, annot))
    stored = _string(raw, annot, "V")  # None: no value on this widget (a radio button has it on its parent)
    drawn = _marked(paths, page_box)
    value_on = stored is not None and stored.strip("/") not in ("", "Off")
    if kind == raw.FPDF_FORMFIELD_CHECKBOX and stored is not None and value_on != appearance_on:
        return "conflict"
    if drawn and not appearance_on:
        return "conflict"
    if appearance_on:
        return "selected"
    if stored is None and kind == raw.FPDF_FORMFIELD_CHECKBOX:
        return "unanswered"
    return "unselected"


def _squares(
    source: Source, number: int, page: SourcePage, paths: list[tuple[Box, bool, bool, int]]
) -> list[Mark]:
    found: list[Mark] = []
    for (x0, b, r, t), filled, stroked, segments in paths:
        w, h = r - x0, t - b
        # a stroke widens the bounds a little: a drawn square is stroked with four or five segments
        if not (
            stroked
            and not filled
            and segments >= 4
            and SQUARE[0] <= w <= SQUARE[1]
            and SQUARE[0] <= h <= SQUARE[1]
        ):
            continue
        if max(w, h) > SQUARE_ASPECT * min(w, h):
            continue
        inside = _marked(paths, (x0, b, r, t))
        top_left = (x0, page.height - t, r, page.height - b)
        typed = any(
            top_left[0] <= word.centre[0] <= top_left[2] and top_left[1] <= word.centre[1] <= top_left[3]
            for word in page.words
        )
        found.append(Mark(top_left, "selected" if inside or typed else "unselected"))
    return found


def _typed(page: SourcePage) -> list[Mark]:
    found: list[Mark] = []
    for line in lines(page):
        words = [page.words[i] for i in line]
        k = 0
        while k < len(words):
            text = words[k].text.strip()
            sign = SIGNS.get(text)
            hit = TYPED.match(text)
            if sign:
                found.append(Mark(words[k].box, sign))
            elif hit:
                found.append(Mark(words[k].box, "selected" if hit.group(1) else "unselected"))
            elif text in ("[", "(") and k + 1 < len(words):
                closing = words[k + 1].text.strip()
                inner = "" if closing in ("]", ")") else closing[:-1] if closing[-1:] in ("]", ")") else None
                if inner is not None and (closing in ("]", ")") or len(inner) == 1):
                    found.append(
                        Mark(union([words[k].box, words[k + 1].box]), "selected" if inner else "unselected")
                    )
                    k += 1
            k += 1
    return found


def _page_paths(source: Source, number: int) -> list[tuple[Box, bool, bool, int]]:
    """The path objects of page ``number``, read once and kept on the source."""
    key = ("paths", number)
    if key not in source.cache:
        import pypdfium2 as pdfium

        document = pdfium.PdfDocument(source.data)
        try:
            sized = document[number - 1]
            try:
                source.cache[key] = _paths(sized)
            finally:
                sized.close()
        finally:
            document.close()
    return source.cache[key]  # type: ignore[no-any-return]


def drawn_boxes(source: Any, number: int) -> int:
    """The squares of control size that ``control_state`` finds on page ``number`` (drawn boxes of a
    picture: the boxes its reading found); 0 for a page that cannot be read."""
    page = source.page(number)
    if page is None:
        return 0
    if getattr(source, "kind", "pdf") == "raster":
        return len(page.marks)
    return len(_squares(source, number, page, _page_paths(source, number)))


@dataclass(frozen=True)
class FormInventory:
    """The form of a PDF as pdfium reads it: form fields, widget annotations and the hidden ones among
    them; ``readable`` is False when the form could not be read, and then the counts prove nothing.
    ``doubt`` names a form whose fields the counts may miss (``FORM_DOUBTS``); None when there is none."""

    fields: int
    widgets: int
    hidden: int
    readable: bool
    doubt: str | None = None


# the reasons why the widgets of a readable form prove no absence of fields (IR06)
XFA_FORM = "xfa_form"  # an XFA form: its fields are in the XFA packets, which this pdfium does not read
FORM_WITHOUT_WIDGETS = "form_without_widgets"  # an AcroForm and no widget: a field may have no widget
FORM_DOUBTS = (XFA_FORM, FORM_WITHOUT_WIDGETS)


def form_pages(source: Source) -> dict[int, tuple[int, int, int]] | None:
    """``(fields, widgets, hidden)`` of every page, from the same pypdfium2 reading as ``evidence``; None
    when the form cannot be read or was not read in full. A widget is an annotation of the widget subtype; a
    field is a widget that pdfium gives a form field type (which needs the form environment).

    Not read in full, so None: an exception of pdfium, an annotation that cannot be opened or counted, a
    document whose page count is not the source's, and a document with a form whose form environment cannot
    be made (its field types are unknown). A form that is read but can hide fields is ``form_doubt``."""
    key = "form_pages"
    if key in source.cache:
        return source.cache[key]  # type: ignore[no-any-return]
    import pypdfium2 as pdfium
    import pypdfium2.raw as raw

    found: dict[int, tuple[int, int, int]] | None = {}
    doubt: str | None = None
    try:
        document = pdfium.PdfDocument(source.data)
        try:
            formtype = document.get_formtype()
            document.init_forms()
            env = document.formenv.raw if document.formenv else None
            if formtype != raw.FORMTYPE_NONE and env is None:
                raise ValueError("form environment")
            if len(document) != source.pages:
                raise ValueError("page count")
            for number in range(1, source.pages + 1):
                sized = document[number - 1]
                try:
                    fields = widgets = hidden = 0
                    count = raw.FPDFPage_GetAnnotCount(sized.raw)
                    if count < 0:
                        raise ValueError("annotation count")
                    for index in range(count):
                        annot = raw.FPDFPage_GetAnnot(sized.raw, index)
                        if not annot:
                            raise ValueError("annotation")
                        try:
                            if raw.FPDFAnnot_GetSubtype(annot) != raw.FPDF_ANNOT_WIDGET:
                                continue
                            widgets += 1
                            hidden += bool(raw.FPDFAnnot_GetFlags(annot) & HIDDEN_FLAGS)
                            if env is not None and raw.FPDFAnnot_GetFormFieldType(env, annot) != (
                                raw.FPDF_FORMFIELD_UNKNOWN
                            ):
                                fields += 1
                        finally:
                            raw.FPDFPage_CloseAnnot(annot)
                    assert found is not None
                    found[number] = (fields, widgets, hidden)
                finally:
                    sized.close()
            if formtype in (raw.FORMTYPE_XFA_FULL, raw.FORMTYPE_XFA_FOREGROUND):
                doubt = XFA_FORM
            elif formtype == raw.FORMTYPE_ACRO_FORM and not any(p[1] for p in (found or {}).values()):
                doubt = FORM_WITHOUT_WIDGETS
        finally:
            document.close()
    except Exception:  # noqa: BLE001 - pdfium raises its own types; an unreadable form is said, not named
        found, doubt = None, None
    source.cache[key] = found
    source.cache["form_doubt"] = doubt
    return found


def form_doubt(source: Source) -> str | None:
    """Why the form that ``form_pages`` read may hold fields that no widget shows (``FORM_DOUBTS``): an XFA
    form, or an AcroForm without any widget. None for a form without doubt and for an unread one (which
    ``form_pages`` gives as None)."""
    form_pages(source)
    return source.cache.get("form_doubt")  # type: ignore[no-any-return]


def form_inventory(source: Source) -> FormInventory:
    pages = form_pages(source)
    if pages is None:
        return FormInventory(0, 0, 0, False)
    return FormInventory(
        sum(p[0] for p in pages.values()),
        sum(p[1] for p in pages.values()),
        sum(p[2] for p in pages.values()),
        True,
        form_doubt(source),
    )


def evidence(source: Source, number: int) -> PageEvidence | None:
    """What page ``number`` shows of its controls, kept on the source; None for a page that cannot be read."""
    key = ("controls", number)
    if key in source.cache:
        return source.cache[key]  # type: ignore[no-any-return]
    page = source.page(number)
    if page is None:
        return None
    paths = _page_paths(source, number)
    shown = _widgets(source, number, page, paths)
    shown.controls += _squares(source, number, page, paths) + _typed(page)
    shown.controls.sort(key=lambda m: (round(m.box[1] / 4), m.box[0]))
    shown.fields.sort(key=lambda f: (round(f[0][1] / 4), f[0][0]))
    source.cache[key] = shown
    return shown


# --- aligning ---


def align(have: list[str], want: list[str]) -> list[tuple[int | None, int | None]]:
    """Pairs of indexes of two ordered lists of states; equal states attract, a gap costs a little.

    Needleman-Wunsch with the score +2 for equal, 0 for different and -1 for a gap: one control that is
    missing on a side does not move the states of those after it, and a state that differs stays a pair.
    """
    n, m = len(have), len(want)
    score = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        score[i][0] = -i
    for j in range(1, m + 1):
        score[0][j] = -j
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            same = 2 if have[i - 1] == want[j - 1] else 0
            score[i][j] = max(score[i - 1][j - 1] + same, score[i - 1][j] - 1, score[i][j - 1] - 1)
    out: list[tuple[int | None, int | None]] = []
    i, j = n, m
    while i > 0 or j > 0:
        if i > 0 and j > 0 and score[i][j] == score[i - 1][j - 1] + (2 if have[i - 1] == want[j - 1] else 0):
            out.append((i - 1, j - 1))
            i, j = i - 1, j - 1
        elif i > 0 and score[i][j] == score[i - 1][j] - 1:
            out.append((i - 1, None))
            i -= 1
        else:
            out.append((None, j - 1))
            j -= 1
    out.reverse()
    return out


# --- control_state ---


def _label_box(page: SourcePage, label: str) -> Box | None:
    return find_line(page, label) if label else None


INK_SELECTED, INK_UNSELECTED = 0.15, 0.03  # the share of dark pixels inside a drawn box of a picture


def _overlap(a: Box, b: Box) -> float:
    return max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))


def _pair_marks(marks: list[Any], controls: list[Any]) -> list[tuple[int | None, int | None]]:
    """Each mark with the recognized control whose box it overlaps, or that starts at most one mark width to
    its right; every mark and control is used once, the nearest first."""
    found: list[tuple[float, int, int]] = []
    for m, mark in enumerate(marks):
        width = mark.box[2] - mark.box[0]
        for c, control in enumerate(controls):
            if control.box is None:
                continue
            area = _overlap(mark.box, control.box)
            gap = control.box[0] - mark.box[2]
            same_line = control.box[1] < mark.box[3] and mark.box[1] < control.box[3]
            if area > 0:
                found.append((-area, m, c))
            elif same_line and 0 <= gap <= width:
                found.append((gap, m, c))
    used_m: set[int] = set()
    used_c: set[int] = set()
    pairs: list[tuple[int | None, int | None]] = []
    for _, m, c in sorted(found):
        if m not in used_m and c not in used_c:
            used_m.add(m)
            used_c.add(c)
            pairs.append((m, c))
    pairs += [(m, None) for m in range(len(marks)) if m not in used_m]
    pairs += [(None, c) for c in range(len(controls)) if c not in used_c]
    return pairs


def _place(marks: list[Any], controls: list[Any], pair: tuple[int | None, int | None]) -> tuple[float, float]:
    m, c = pair
    box = marks[m].box if m is not None else controls[c].box if c is not None else None
    return (box[1], box[0]) if box else (0.0, 0.0)


def _raster_control_state(source: Any, document: Any) -> Measurement:
    """A picture: the recognized check boxes of a page against the drawn boxes of the page, by place."""
    reading = read(document)
    items: list[Item] = []
    for number in sorted(set(reading.controls) | set(reading.strings))[:MAX_PAGES]:
        page = source.page(number)
        if page is None:
            continue
        recognized = reading.controls.get(number, [])
        if not page.words and not page.marks:
            if recognized:
                items.append(Item("page_not_read", number, None, (float(len(recognized)),)))
            continue
        pairs = _pair_marks(page.marks, recognized)
        for m, c in sorted(pairs, key=lambda p: _place(page.marks, recognized, p)):
            if m is not None and c is not None:
                mark, control = page.marks[m], recognized[c]
                state = (
                    "selected"
                    if mark.ink >= INK_SELECTED
                    else "unselected"
                    if mark.ink <= INK_UNSELECTED
                    else None
                )
                if state is None:
                    items.append(Item("mark_unreadable", number, mark.box))
                elif control.state in UNRESOLVED:
                    items.append(Item("control_without_result", number, mark.box))
                elif control.state != state:
                    items.append(Item("control_state_differs", number, mark.box))
            elif m is not None:
                items.append(Item("control_not_recognized", number, page.marks[m].box))
            elif c is not None:
                items.append(Item("control_without_mark", number, recognized[c].box))
    return finish("control_state", VERSION, items)


def control_state(source: Source, document: Any) -> Measurement:
    """The check, kept on the source: ``table_text_coverage`` reads its findings (``doubted_controls``)."""
    cached = source.cache.get("control_state")
    if cached is not None and cached[0] is document:
        return cached[1]
    result = _measure_control_state(source, document)
    source.cache["control_state"] = (document, result)
    return result


def doubted_controls(source: Source, document: Any) -> dict[int, list[Box]]:
    """Per page, the boxes of the controls that the page shows and whose state ``control_state`` doubts."""
    found: dict[int, list[Box]] = {}
    for item in control_state(source, document).items:
        if item.reason in DOUBTED_CONTROL and item.page is not None and item.box is not None:
            found.setdefault(item.page, []).append(item.box)
    return found


def _measure_control_state(source: Source, document: Any) -> Measurement:
    check = "control_state"
    if getattr(source, "kind", "pdf") == "raster":
        return _raster_control_state(source, document)
    reading = read(document)
    items: list[Item] = []
    pages = sorted(set(reading.controls) | set(reading.strings))[:MAX_PAGES]
    for number in pages:
        page = source.page(number)
        if page is None:
            continue
        recognized = reading.controls.get(number, [])
        shown = evidence(source, number)
        assert shown is not None
        if shown.hidden:
            held = [norm(s) for s in reading.strings.get(number, [])]
            leaks = any(
                len(norm(v)) >= MIN_HIDDEN_VALUE and any(norm(v) in text for text in held)
                for v in shown.hidden
            )
            if leaks:
                items.append(Item("hidden_field_shown", number, None, (float(len(shown.hidden)),)))
        if not shown.controls and not shown.fields and not page.has_text_layer and recognized:
            items.append(Item("control_evidence_unavailable", number, None, (float(len(recognized)),)))
            continue
        for ev, rd in (
            align([m.state for m in shown.controls], [c.state for c in recognized])
            if (shown.controls or recognized)
            else []
        ):
            if ev is not None and rd is not None:
                have, got = shown.controls[ev], recognized[rd]
                if got.state in UNRESOLVED:
                    items.append(Item("control_without_result", number, have.box))
                elif have.state != got.state:
                    reason = (
                        "control_evidence_inconsistent"
                        if have.state == "conflict"
                        else "control_conflict_not_in_evidence"
                        if got.state == "conflict"
                        else "control_state_differs"
                    )
                    items.append(Item(reason, number, have.box))
            elif ev is not None:
                items.append(Item("control_without_result", number, shown.controls[ev].box))
            elif rd is not None:
                box = _label_box(page, recognized[rd].label)
                items.append(Item("control_without_mark", number, box))
        if shown.fields:
            pairs = [p for p in reading.pairs if p.page == number]
            for ev, rd in align([norm(v) for _, v in shown.fields], [norm(p.value) for p in pairs]):
                if ev is not None and rd is not None:
                    if norm(shown.fields[ev][1]) != norm(pairs[rd].value):
                        items.append(Item("field_value_differs", number, shown.fields[ev][0]))
                elif ev is not None:
                    items.append(Item("field_without_result", number, shown.fields[ev][0]))
                elif rd is not None:
                    items.append(Item("field_not_on_page", number))
    return finish(check, VERSION, items)


# --- label_value ---


def label_value(source: Source, document: Any) -> Measurement:
    check = "label_value"
    reading = read(document)
    items: list[Item] = []
    for pair in reading.pairs:
        page = source.page(pair.page)
        label = (pair.label or "").strip()
        if label:
            continue
        box = None
        if page is not None and page.has_words:
            digits = "".join(re.findall(r"\d+", pair.value))
            box = (find_number(page, digits) if digits else None) or find_line(page, pair.value)
        items.append(
            Item("value_without_label" if pair.value.strip() else "period_without_label", pair.page, box)
        )
    for grid in reading.grids:
        page = source.page(grid.page)
        body = sorted({c.row for c in grid.cells if not c.header})
        lettered = {
            r: {c.col for c in grid.cells if c.row == r and re.search(r"[^\W\d_]", c.text)} for r in body
        }
        # a label column: most rows say something in it; a table of numbers only has none
        label_columns = {
            col
            for col in range(grid.cols)
            if body and sum(col in lettered[r] for r in body) >= 0.6 * len(body)
        }
        for row in body if label_columns else []:
            if any(c.row < row < c.row + c.rows for c in grid.cells):
                continue  # a vertical label covers the row
            texts = [c.text.strip() for c in grid.cells if c.row == row and c.text.strip()]
            if any(NUMERIC.match(t) for t in texts) and not any(re.search(r"[^\W\d_]", t) for t in texts):
                box = None
                if page is not None and page.has_words:
                    digits = "".join(re.findall(r"\d+", next(t for t in texts if NUMERIC.match(t))))
                    box = find_number(page, digits)
                items.append(Item("row_value_without_label", grid.page, box, (float(row),)))
    return finish(check, VERSION, items)


def check(source: Source, document: Any) -> list[Measurement]:
    if not source.pages:
        return [not_run("control_state", VERSION, "no_pages"), not_run("label_value", VERSION, "no_pages")]
    return [control_state(source, document), label_value(source, document)]
