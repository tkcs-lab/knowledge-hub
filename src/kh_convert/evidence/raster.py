"""A picture as the checks see it: OCR words, ruled lines and drawn boxes (plan 163, 3.18).

``RasterSource`` reads a PNG, JPEG or TIFF with Pillow; every frame of a TIFF is a page. Boxes are
``(left, top, right, bottom)`` in the points of the page size of the reading, origin top left, scaled from
the pixels of the reduced picture. A page is read when a check asks for it, once. The words come from one
call of Tesseract with TSV output per page and stay inside these objects; a measurement never holds one. A
Tesseract that cannot be started leaves the page without words and sets ``cache["ocr"] = "unavailable"``.
"""

from __future__ import annotations

import io
import subprocess
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from kh_convert.evidence.source import MAX_RULES, MAX_WORDS, Mark, Rule, SourceError, SourcePage, Word

MAX_PIXELS = 100_000_000
MAX_PAGES = 50
MAX_MARKS = 2000
LONG_SIDE = 3000  # pixels; a larger picture is reduced
DARK = 128  # a pixel below this grey value is ink
MIN_RULE_PX = 40
RULE_SHARE = 0.04  # of the width (or height) of the picture
JOIN = 4  # pixels; rule rows this close are one line
MARK_MIN, MARK_MAX = 6.0, 24.0  # points; the side of a drawn box of control size
SIDE_SHARE = 0.8
INSET = 2  # pixels
OCR_TIMEOUT = 60
DEFAULT_POINTS_PER_PIXEL = 72 / 150


def _open(data: bytes) -> Any:
    from PIL import Image, UnidentifiedImageError

    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    try:
        image = Image.open(io.BytesIO(data))
        # Pillow refuses only beyond twice the limit (and warns between one and two); the size is in the
        # header, so the check comes before any pixel is decoded
        if image.size[0] * image.size[1] > MAX_PIXELS:
            image.close()
            raise SourceError("source_too_large")
        image.load()  # the first frame must decode; a later one that does not fails when its page is read
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as exc:
        raise SourceError("source_unreadable") from exc
    except Image.DecompressionBombError as exc:
        raise SourceError("source_too_large") from exc
    return image


def _runs(ink: Any, need: int) -> list[tuple[int, int, int]]:
    """``(row, start, end)`` of every horizontal run of ``ink`` (a boolean array) at least ``need`` long."""
    import numpy as np

    out: list[tuple[int, int, int]] = []
    for row in range(ink.shape[0]):
        line = ink[row]
        if line.sum() < need:
            continue
        edges = np.diff(np.concatenate(([0], line.astype(np.int8), [0])))
        starts, ends = np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)
        out += [(row, int(a), int(b)) for a, b in zip(starts, ends, strict=True) if b - a >= need]
    return out


def _join(runs: list[tuple[int, int, int]]) -> list[tuple[float, int, int]]:
    """Runs on rows within ``JOIN`` pixels of each other that overlap in extent are one line."""
    groups: list[list[Any]] = []  # [sum of rows, count, last row, start, end]
    for row, a, b in runs:
        joined = False
        for g in reversed(groups):
            if row - g[2] > JOIN:
                continue  # a group further back may still be near enough: groups are in order of first row
            if min(b, g[4]) - max(a, g[3]) > 0:
                g[0] += row
                g[1] += 1
                g[2] = row
                g[3], g[4] = min(a, g[3]), max(b, g[4])
                joined = True
                break
        if not joined:
            groups.append([row, 1, row, a, b])
    return [(g[0] / g[1], g[3], g[4]) for g in groups]


class RasterSource:
    """One picture; ``page(n)`` reads page ``n`` (1-based) once. ``pages`` is the number of frames."""

    kind = "raster"

    def __init__(self, data: bytes, sizes: Mapping[int, tuple[float, float]], settings: Any) -> None:
        self.data = data
        self._sizes = dict(sizes)
        self._settings = settings
        self._image = _open(data)
        self.pages = int(getattr(self._image, "n_frames", 1) or 1)
        for frame in range(min(self.pages, MAX_PAGES)):  # every frame is checked before any pixel is read
            try:
                self._image.seek(frame)
            except (EOFError, OSError, ValueError, SyntaxError) as exc:
                raise SourceError("source_unreadable") from exc
            width, height = self._image.size
            if width * height > MAX_PIXELS:
                raise SourceError("source_too_large")
        self._read: dict[int, SourcePage] = {}
        self._lock = threading.Lock()
        self.cache: dict[str, Any] = {}

    def close(self) -> None:
        self._image.close()

    def page(self, number: int) -> SourcePage | None:
        if not 1 <= number <= self.pages:
            return None
        if number not in self._read:
            self._read[number] = self._load(number)
        return self._read[number]

    def _load(self, number: int) -> SourcePage:
        size = self._sizes.get(number)
        if number > MAX_PAGES:
            width, height = size or (612.0, 792.0)
            return SourcePage(number, float(width), float(height), truncated=True, origin="ocr")
        with self._lock:
            try:
                self._image.seek(number - 1)
                grey = self._image.convert("L")
            except (EOFError, OSError, ValueError, SyntaxError) as exc:
                raise SourceError("source_unreadable") from exc
        return self._analyse(number, grey, size)

    def _analyse(self, number: int, grey: Any, size: tuple[float, float] | None) -> SourcePage:
        import numpy as np
        from PIL import Image

        columns, rows = grey.size
        width, height = size or (columns * DEFAULT_POINTS_PER_PIXEL, rows * DEFAULT_POINTS_PER_PIXEL)
        longer = max(columns, rows)
        if longer > LONG_SIDE:
            factor = LONG_SIDE / longer
            grey = grey.resize((max(1, round(columns * factor)), max(1, round(rows * factor))), Image.LANCZOS)
            columns, rows = grey.size
        sx, sy = float(width) / columns, float(height) / rows
        page = SourcePage(number, float(width), float(height), origin="ocr")
        ink = np.asarray(grey) < DARK
        self._words(page, grey, sx, sy)
        self._rules(page, ink, sx, sy)
        self._marks(page, ink, sx, sy)
        return page

    def _words(self, page: SourcePage, grey: Any, sx: float, sy: float) -> None:
        buffer = io.BytesIO()
        grey.save(buffer, format="PNG")
        settings = self._settings
        command = getattr(settings, "tesseract_cmd", None) or "tesseract"
        args = [command, "stdin", "stdout", "-l", getattr(settings, "ocr_lang", None) or "eng"]
        tessdata = getattr(settings, "tessdata_path", None)
        if tessdata and Path(tessdata).is_dir():
            args += ["--tessdata-dir", str(tessdata)]
        args.append("tsv")
        try:
            done = subprocess.run(  # noqa: S603 - the command is the administrator's setting
                args, input=buffer.getvalue(), capture_output=True, timeout=OCR_TIMEOUT, check=False
            )
        except (OSError, subprocess.SubprocessError):
            self.cache["ocr"] = "unavailable"
            return
        if done.returncode != 0:
            self.cache["ocr"] = "unavailable"
            return
        for line in done.stdout.decode("utf-8", errors="replace").splitlines()[1:]:
            cells = line.split("\t")
            if len(cells) < 12 or cells[0] != "5":
                continue
            try:
                left, top, w, h = (float(v) for v in cells[6:10])
                confidence = float(cells[10])
            except ValueError:
                continue
            word = "\t".join(cells[11:]).strip()
            if confidence < 0 or not word:
                continue
            if len(page.words) >= MAX_WORDS:
                page.truncated = True
                break
            page.words.append(Word(word, (left * sx, top * sy, (left + w) * sx, (top + h) * sy)))

    @staticmethod
    def _rules(page: SourcePage, ink: Any, sx: float, sy: float) -> None:
        rows, columns = ink.shape
        for line in _join(_runs(ink, max(MIN_RULE_PX, round(RULE_SHARE * columns)))):
            if len(page.rules) >= MAX_RULES:
                page.truncated = True
                return
            y, a, b = line
            page.rules.append(Rule(a * sx, y * sy, b * sx, y * sy))
        for line in _join(_runs(ink.T, max(MIN_RULE_PX, round(RULE_SHARE * rows)))):
            if len(page.rules) >= MAX_RULES:
                page.truncated = True
                return
            x, a, b = line
            page.rules.append(Rule(x * sx, a * sy, x * sx, b * sy))

    @staticmethod
    def _marks(page: SourcePage, ink: Any, sx: float, sy: float) -> None:
        import numpy as np
        from scipy import ndimage

        labels, count = ndimage.label(ink, structure=np.ones((3, 3)))
        if count > 200000:  # a photograph, not a form
            return
        for rows, cols in ndimage.find_objects(labels):
            height, width = rows.stop - rows.start, cols.stop - cols.start
            if not (MARK_MIN <= width * sx <= MARK_MAX and MARK_MIN <= height * sy <= MARK_MAX):
                continue
            if abs(width * sx - height * sy) > 0.2 * max(width * sx, height * sy):
                continue
            crop = ink[rows, cols]
            thick = max(2, round(0.2 * min(height, width)))
            if not all(
                _covers(band) for band in (crop[:thick], crop[-thick:], crop[:, :thick].T, crop[:, -thick:].T)
            ):
                continue
            inner = crop[INSET : height - INSET, INSET : width - INSET]
            share = float(inner.mean()) if inner.size else 0.0
            if len(page.marks) >= MAX_MARKS:
                page.truncated = True
                return
            box = (cols.start * sx, rows.start * sy, cols.stop * sx, rows.stop * sy)
            page.marks.append(Mark(box, round(share, 4)))


def _covers(band: Any) -> bool:
    """A side is drawn when one line of its band (lines by length) is dark over at least ``SIDE_SHARE``."""
    return bool(band.size and band.mean(axis=1).max() >= SIDE_SHARE)
