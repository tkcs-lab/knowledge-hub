# Plan #162: PDF tables and forms never lose or misplace a value without saying so

> Historical record once merged: read it only to understand why a change was made.

## Summary

**Use it:** After #161 is merged, upgrade the hub, then the converter, and run `kh reprocess --doc` for the affected documents. Headings, separate tables and checkbox states are recovered where the page shows them. A doubtful number reads `[not confirmed: 79 or 7%]`. A result with lost content or a doubtful association is held for an approver, and the old text stays. Answers get `form_uncertain` next to `table_uncertain`.

**Scope:** All ten defect classes, in PDF tables and forms, built on the form evidence of #161. Eight are reproduced on synthetic pages; D5 and the exact shape of D6 are not. No migration, setting, dependency, model, cloud call or architecture change.

**Security:** More pixels of an untrusted PDF are read, with libraries already in the image. Work is capped, and a limit is said in the text. Figures hold counts and page numbers, never text.

**Performance:** A patterned scan page took 0.8 to 2.0 seconds more, and a second reading of numbers about 5 to 10 seconds on a page of 150 cells, on a base of about 5 seconds. Memory is measured in the acceptance phase.

**Review focus:**
- What holds a rendition and what only marks it (3.8). A number with two readings passes with both shown; a doubtful row holds.
- Numbers behind dense patterns mostly stay unread; they are not recovered.
- A misreading that every reading repeats, without a confusable letter or a stray mark, stays silent.
- The held document keeps the old text, which has no flag for these errors.
- Nothing from a marked result counts as accepted.

## Goal

A reader of the stored text, or a model that gets a part of it from search, never gets a wrong pairing of value and heading, a missing value or a reversed option without a sign that it is doubtful. Issue: https://github.com/tkcs-lab/knowledge-hub/issues/162 (follow-up of https://github.com/tkcs-lab/knowledge-hub/issues/154).

## Current state

Measured on 2026-12-29 with the released converter 0.4.0 image, on invented pages, as text and as a 200 dpi scan. The confidential originals were not seen, so a reproduction here is of the shape and not of the private case.

| ID | Where it is lost | What was seen |
|---|---|---|
| D1, D2 | OCR, scans | With dots or cross-hatch behind headings and group rows, those rows are never read and are missing from Docling's grid (6x4 for 9x4). Diagonal lines give garbage headings without a flag. Plain grey is read well. A pattern behind a whole table gives a table of 0x0 cells |
| D1, D4 | Layout, native PDFs | On dense dots or cross-hatch the table is taken for a picture and every word of the file's own text is lost, without a flag |
| D3 | Table model | Two ruled tables of four columns 0 or 6 points apart become one grid; the second heading row is data; no flag. At 14 points they stay two |
| D4 | OCR and grid, scans | Cells and a whole column are missing on patterns ("10 years", "96 000"); only the heading note is given |
| D5 | `table_marks.py` | Not reproduced. `frames()` counts every shape against `MAX_SHAPES` before it looks at the size, so the dots of a pattern end the search and give the checkbox note. Rotated pages, tables with more than one page and a square between two cells give it too |
| D6 | Table model | Ruled offers are right. In tight rows without rules, with amounts 4 points higher than the labels, two rows become one: `Optional product C ... Group subtotal`, empty, `350`, no flag. At 7 points: a table of 1x1 empty cells. The exact shape of the issue (value one row up, own cell empty) was not reproduced. Docling's cell boxes keep the true place of each text |
| D7 | Table model, OCR | A vertical label of the file is glued to one row (`Life Death`); on a scan it spans the right rows but reads `gy 5` |
| D8 | Page picture | docling-parse does not draw form fields. A selected checkbox field is seen as the empty box under it and stored as `- [ ]`. `table_marks` has the same gap |
| D9 | Layout, OCR | Drawn boxes are recognised, with OCR noise beside the label (`L]`, `RX]`); captions move away from their options |
| D10 | Reading order | `Payment method:` and `Transfer` are stored apart, native and scan |

Positive controls on the same image: 75 percentage pairs side by side, a 4x4 matrix under two heading levels with dashes, and a side-by-side list of codes, names and classes are all right as text. As scans the pairs are right; one matrix cell reads `79` for `7%`, and codes read `Boo1` for `B001`.

Baseline, four pages, one process: text 23.7 s and 1.75 GB, scan 25.1 s and 1.78 GB.

## Design

### 3.0 Shared contract with plan #161

Agreed with the session that plans https://github.com/tkcs-lab/knowledge-hub/issues/161 (its plan: https://github.com/tkcs-lab/knowledge-hub/blob/claude/bold-wright-ory3n9/docs/plans/161/plan.md).

1. #161 merges first and owns the foundation: `src/kh_convert/form_evidence.py`, the only code that reads widget annotations. As in commit 3917d485 of its branch: `read(page, form) -> list[Shown(box, hidden, checked, export, valued)]` raises on a PDFium error; `judge(parsed, boxes, shown) -> one Widget(box, kind, hidden, state) per parser widget`, never a partial list; `SIGN_OF` maps `selected|empty|unclear` to `[x]`, `[ ]`, `[unclear mark]`. The caller is `PageBackend._buttons`, which also holds the widget cap. Hidden widgets are listed with `hidden`. Boxes are from the top left of the page as shown, and a button without a PDFium widget at its place is `unclear`. PDFium takes a button's state from `/AS` alone and ignores `/V`, so its checked flag is no evidence by itself; `judge` compares it with `/V`, and an unreadable `/V`, an appearance with one drawing or an unnamed group give `unclear`. The evidence of the file is final: no step that looks at the picture changes it. `table_marks.read_marks(data, document, views, buttons)` takes `buttons` (page to the boxes of the buttons that wrote a sign, `backend.button_boxes`), skips a drawn square there, keeps a sign a cell already holds and marks the table unread when the cell has another square. #161 also owns symbol decoding, `init_forms()`, the completeness of OCR recovery and the reason `numbers_lost`.
2. #162 owns control placement, label and value association, option association, table reconstruction and structural uncertainty. A field that is `unclear` is never overridden by a drawn box or a typed sign.
3. #162 replaces #161's interim sign placement in `pdf_backend.py` and `worker.py` with its one settle step and removes the old code. Both use the text `[unclear mark]`.
4. #162 is rebased on `main` after #161 is merged and edits #161's code; it adds no parallel code.
5. #161 sets converter version 0.5.0, #162 sets 0.6.0. Nothing is released between the two merges. One release follows the combined regression run: both self-tests and the whole suite.
6. #161's acceptance of field-to-label association is incomplete until #162 is in.

### 3.1 The flow

```text
PDF -> page backend (3.3: patterns cleaned, their words added) -> Docling -> raw document -> stored as it is
raw document + page facts -> edits (3.4, 3.5, 3.6, 3.7) -> repaired copy -> views, marks, Markdown, chunks as today
```

**Page facts** and **edits** are plain data of a new module without imports of Docling, so every rule is tested without it. All boxes are in points from the top left corner of the page.

### 3.2 Interfaces: `src/kh_convert/layout.py` (new, standard library only) and `src/kh_convert/repairs.py` (new, Docling side)

```python
# layout.py
class Box(NamedTuple): l: float; t: float; r: float; b: float
@dataclass
class Word: text: str; box: Box; ocr: bool; shaded: bool = False; vertical: bool = False
@dataclass
class Control: box: Box; state: str; source: str   # state "selected"|"empty"|"unclear"; source "field"|"typed"|"drawn"
@dataclass
class Page:
    number: int; width: float; height: float
    words: list[Word]
    lines_in: Callable[[Box], int]  # printed lines of words inside a box
    across: list[Box]            # horizontal ruled lines
    down: list[Box]              # vertical ruled lines
    unread: list[Box]            # patterned areas whose text could not be read
    controls: list[Control]
    ink: Callable[[Box], float]  # share of dark pixels in a box of the cleaned picture
    limited: bool = False        # a limit stopped the reading of this page
@dataclass
class Cell: row: int; row_end: int; col: int; col_end: int; text: str; box: Box | None; heading: bool = False
@dataclass
class Table: ref: str; page: int; box: Box; rows: int; cols: int; cells: list[Cell]
@dataclass
class Item: ref: str; page: int; box: Box; label: str; text: str   # text holds a list marker too
@dataclass
class Piece: rows: int; cols: int; cells: list[Cell]; box: Box; notes: list[str] = field(default_factory=list)
@dataclass
class Added: page: int; box: Box; text: str; ref: str | None; before: bool = False; table_like: bool = False
@dataclass
class Edits:                     # every field has an empty default
    tables: dict[str, list[Piece]]        # ref -> the pieces that replace the table; one piece is a repair
    texts: dict[str, tuple[str, str]]     # ref -> (text, label); label "" keeps the item's label
    removed: set[str]                     # refs whose text now stands in another item
    added: list[Added]                    # put after (or before) the item ref; None: at the end of its page
    table_notes: dict[str, list[str]]     # notes for a table that is not replaced
    form_items: set[str]                  # refs that hold form content
    form_unclear: set[str]                # those of them that are not confirmed
    counts: Counter[str]                  # the figures of 3.8
    pages: set[int]                       # pages with a finding
    def taken(self) -> set[str]: ...      # the refs in tables, texts and removed
def merge(parts: Iterable[Edits]) -> Edits   # a ref taken twice raises ValueError
```

`layout.py` also holds `strip_notes(text) -> str` (the text without these notes and signs; a value inside a sign stays) and the note texts, once. How signs survive cuts is section 3.2a.

| Name | Text |
|---|---|
| `NOTE_SHADED` | `[Some text of this table was read through a patterned background; compare it with the original]` |
| `NOTE_LOST` | `[Some text of this table could not be read; compare it with the original]` |
| `NOTE_ROWS` | `[Some rows of this table may be joined or shifted; compare it with the original]` |
| `NOTE_JOINED` | `[This may be two tables read as one; compare it with the original]` |
| `NOTE_GROUPS` | `[The group labels of this table are not confirmed]` |
| `NOTE_AREA` | `[This area was not recognised as a table; its lines are as printed]` |
| `NOTE_PICTURE` | `[Text in a picture; its lines are as printed]` |
| `NOTE_OUTSIDE` | `[Text outside the recognised blocks; its lines are as printed]` |
| `NOTE_PAGE` | `[A part of page {page} could not be read]` |
| `NOTE_FORM` | `[Some options or labels of this form are not confirmed; compare them with the original]` |
| `NOTE_UNCHECKED` | `[Numbers of this table were not checked by a second reading]` |
| `ROW_DOUBT` | `[row not confirmed: {v}]` (holds the value) |
| `BINDING_DOUBT` | `[binding not confirmed: {v}]` (holds the value; its group, table or label is in doubt) |
| `UNCHECKED` | `[not checked: {v}]` (holds the value; a limit stopped the second reading) |
| `VALUE_DOUBT` | `[not confirmed: {a} or {b}]` (instead of the value; one reading: `[not confirmed: {a}]`) |
| `NOT_READ` | `[not read]` (inside a cell, alone) |

`repairs.py`:

- `facts(result, document, backend) -> tuple[list[Page], list[Table], list[Item]]` reads Docling's result. Docling drops `page.parsed_page` after assembly unless `generate_parsed_pages=True`, so the converter sets that option (3.9), and `facts` raises when a page has none. A page's words are the `word_cells` of `parsed_page`, plus every `from_ocr` cell of `page.cells` that no word covers by half (Docling puts its own OCR result there only). Items and tables are those of `document.iterate_items()` with the body and furniture layers. Text that hangs under a picture or under a 1x1 table is not exported, so it never counts as an item. `vertical` is a word of three characters or more whose box is at least twice as high as wide.
- `apply(document, edits) -> Applied` works on `document.model_copy(deep=True)`. `Applied` holds `document` (the copy), `raw_refs` (each new ref to the raw ref it came from), `notes` (table ref to its notes), `table_like`, `form_items` and `form_unclear` (sets of refs of the copy). The first piece replaces the data of its table; later pieces go in with `insert_table(sibling=..., after=True)`; added text with `insert_text(sibling=..., label=DocItemLabel.TEXT, after=not before)`. An added text without a ref goes after the last item of its page, or of the nearest earlier page that has one, or first in the body. Removed items go out with `delete_items`, last, and `raw_refs` follows the refs that this shifts. The result is the same for the same input, so `apply` can be run again on the described document.
- The prototype of a split ran in the released image: the raw document was unchanged, and views, marks, Markdown and chunks came out right for both pieces with no other change:

```python
def piece(cells, lo, hi):                     # rows lo..hi of the grid as a table of their own
    for c in (c.model_copy(deep=True) for c in cells if lo <= c.start_row_offset_idx < hi):
        c.start_row_offset_idx -= lo; c.end_row_offset_idx -= lo
        if lo: c.column_header = c.start_row_offset_idx == 0   # the first piece keeps its flags
        yield c
new = copy.insert_table(sibling=table, data=TableData(table_cells=[*piece(cells, at, n)], num_rows=n - at, num_cols=cols), prov=prov, after=True)
table.data, table.prov = first_piece, [first_prov]     # prov boxes: the outer box of the piece's cells
```

An overlay of texts beside an unchanged document was the alternative. It needs changes in the chunker, the marks and the Markdown writer, which today read one table for each item; the copy needs none.

`tables.View` gets `notes: list[str]` (default empty): `note` appends them after its own, and `uncertain` is true when there is one. The chunker already repeats `View.note` in every piece.

### 3.2a Qualified units: a doubt never leaves its value

A doubtful numerical value or selection state is written as one **unit** that holds its own qualifier. A document or table flag never stands in for it.

- A value is doubtful when a reading is in doubt or was not made, or when its row, group, table or label is in doubt. It is written as `VALUE_DOUBT`, `UNCHECKED`, `ROW_DOUBT` or `BINDING_DOUBT`. A value of at most 40 characters is wrapped whole; in a longer text each number is wrapped by itself.
- A selection state that is unclear, or whose option is in doubt, is written `[unclear mark]` and states no `[x]` or `[ ]`. This says nothing about the evidence of #161, which stays as read; the state is not asserted beside a text it may not belong to.
- `NOTE_JOINED` wraps every number of the table, `NOTE_GROUPS` every number of the rows of a doubted group, `NOTE_FORM` every value and state whose pairing is in doubt. `readings.check` also reads the numbers of the lines that `lost_text` and the pattern areas add. A line stored as printed asserts no binding beyond the line.
- **Every cut keeps a unit whole or leaves it out whole**, with `…`; never a part of it, never the value alone. The cutters are: `tables.pack`, `_split`, `_fitted`, `by_lines` and `_within`; the converter's split of prose (`RowChunker._split_using_plain_text` uses `by_lines` when the text holds a unit); `snippet` (the first 400 characters, `_cut` and the table snippet); `tools/docs.py:_cut` (the body limit). Processed text is indexed from the converter's chunks, so the hub's own Markdown chunker does not cut it.
- The hub matches units with one pattern in `search/units.py`, the converter with the constants of `layout.py`; a test compares the two lists.

### 3.3 Patterned backgrounds: `src/kh_convert/shading.py` (new; numpy, scipy, Tesseract, all in the image)

`read(picture, native: bool, deadline) -> Shading(picture | None, words, unread, areas, limited)` works on the greyscale page at 3 pixels a point. The prototype, which the phase starts from:

```python
S = 3.0
def shaded(a):                                # areas where ink and paper alternate within 3 points
    ink = a < 215; r = int(1.5 * S)
    near = nd.minimum_filter(nd.maximum_filter(ink, 2 * r + 1), 2 * r + 1) | ink
    near &= nd.uniform_filter(ink.astype(np.float32), int(8 * S) | 1) < 0.9
    size = (int(12 * S), int(24 * S))         # at least 12 points high and 24 wide
    return nd.find_objects(nd.label(nd.maximum_filter(nd.minimum_filter(near, size=size), size=size))[0])
def blur(a, s=0.45):
    b = nd.gaussian_filter(a.astype(np.float32), s * S)
    bg = np.repeat(np.repeat(nd.percentile_filter(b[::3, ::3], 75, size=9), 3, 0), 3, 1)[:a.shape[0], :a.shape[1]]
    return (np.clip((np.clip(b / np.maximum(bg, 1), 0, 1) - 0.55) / 0.37, 0, 1) * 255).astype(np.uint8)
def speck(a):                                 # drop marks of 1.3 points or less
    labels, n = nd.label(a < 200, np.ones((3, 3))); keep = np.zeros(n + 1, bool)
    for i, (y, x) in enumerate(nd.find_objects(labels), 1): keep[i] = max(y.stop - y.start, x.stop - x.start) > int(1.3 * S)
    out = np.full_like(a, 255); k = nd.maximum_filter(keep[labels], 3); out[k] = a[k]; return out
```

(`np.repeat` can leave the result short by up to 2 pixels: pad `bg` with its edge value to the size of `a`.)

1. Join areas of one line: tops and bottoms within 4 points. Cut an area at every ruled line that crosses it (a dark run over 90% of its width), so a pattern behind a whole table is read row by row.
The picture is cleaned only inside areas that pass step 2.
2. An area is a **pattern** only when it repeats: at least 200 separate marks of 1.3 points or less per 1,000 square points, or lines whose autocorrelation along a row has a second peak of 0.5 or more within 6 points. A photograph is not, and is left alone.
3. `native` is decided for each area, not for the page: an area is native only when visible words of the file lie in it (not invisible text, not the words of a text layer that was replaced as broken). A native area is only `blur`red; no OCR, and no note.
4. Other areas: try `blur`, `speck` and `blur(speck(a), 0.3)`; read each with `tesseract - - -l <langs> --psm 6 tsv` and `OMP_THREAD_LIMIT=1`, at most 20 seconds a call. The score is the sum of `(confidence - 50) * letters and digits` over words. The best variant gives the words with confidence 50 or more that hold a letter or digit. No word, or a score under 100, makes the area `unread`.
5. **Never** remove a pattern by morphological opening: the experiment lost the commas and points of amounts with a high confidence.
6. `lines(picture) -> (across, down)`: runs of dark pixels at least 20 points long and at most 2.5 points thick. `read_vertical(picture, box) -> tuple[str, float]`: the strip turned by 90 degrees clockwise, 20 white pixels around it, `--psm 7`. In the experiment three labels that OCR had read as `gy 5`, `E 3 <` and `= 2` read `Life`, `Accident` and `Health` at 96 confidence.
7. Limits: 100 pages that hold a pattern, 60 areas a page and 60 seconds a document. A limit sets `limited` on a page where a pattern was found or a check was cut short.

The backend keeps, for `facts`, one bit a pixel of the cleaned picture: set where the pixel is darker than the median of the 15 points around it by 60 grey levels or more. `Page.ink` reads it, so a grey or dark cell background is not ink.

`PageBackend` keeps one `Shading` for each page. `get_segmented_page` adds the words as `PdfTextCell` to `word_cells` and `textline_cells` with `from_ocr=True`, dropping a word whose box is covered by half by a word that is already there. `get_page_image` returns the cleaned picture, scaled and cropped as asked, to every caller. It differs only inside pattern areas, so a description picture can show a cleaned pattern. The entry for the page is set before the picture is drawn, because `get_page_image` and `get_segmented_page` call each other.

Results of the prototype on scans: the headings and group rows are in the grid (9x4 and 8x4), and a native table that was taken for a picture is a table again. What remains and is caught by 3.4 and 3.5: a word that was read but has no cell, a table wholly on a pattern, and `Illness` read as `Hiness` (hence the note on every table with such words).

### 3.3a A second reading of numbers: `src/kh_convert/readings.py` (new)

A scan read `79` for `7%`, `44%` for `4.4%` and `Boo1` for `B001` without any sign. In a test on 311 cells, a second reading of each cell (300 and 400 dpi, `--psm 7`) disagreed with 19 of the 22 wrong ones and with 3 right ones.

`check(words, cells, picture_at, native, deadline) -> dict[key, Doubt]` looks at every table cell, every text item on a line with a label and every field value that was read by OCR and holds a digit, so it runs before the pairs are known. A doubtful item becomes an `Edits.texts` entry, paired or not; `pair` keeps its sign. It is doubtful when any of these is true:

1. A second reading differs from the stored text, spaces aside. On a plain area: 300 and 400 dpi of the cell, `--psm 7`, the border of 2 points left out. On a pattern area: the three cleaned pictures of 3.3. An empty reading differs.
2. A token holds a digit next to `o`, `O`, `l` or `I`.
3. A mark that belongs to no word lies within half a line height left or right of the number and is not a ruled line. This catches a sign that every reading drops: `-5` read as `5` on grey.

A doubtful value is stored as `VALUE_DOUBT` with the stored text and the first differing reading. The worker puts it into the `Table` cell or `Item` before the other checks; `table_repair` reads every cell through `strip_notes`, so a sign never changes the kind of a value, and gives a piece for each table with such a cell. The page picture at any scale comes from the backend, as `picture_at(page, scale)`. No reading is ever chosen. Text of the file itself is not checked. Limits: 2,000 cells and 180 seconds a document; past them the table gets `NOTE_UNCHECKED` and `values_unchecked` counts the cells. The same confident misreading by all readings stays silent.

Behind dense patterns the readings rarely agree: in a test of 16 amounts on dots none did. Such values are stored as not confirmed and are not recovered.

### 3.4 Tables: `src/kh_convert/table_repair.py` (new, pure)

Every cell is read through `strip_notes`, so a sign never changes what a value is. A table with a doubtful cell always gives a piece, also when nothing else changed.

`repair(tables, pages, read_vertical) -> Edits`. The order for one table is 1 to 5; a table over 50,000 cells gets `NOTE_LOST` and nothing else.

1. **Separate.** Row `r` is a candidate when it is not the first or last row, every cell of it holds text of `tables.kind` "text", no cell spans, and at least one column whose cells above are "number", "date" or "year" (all filled ones, one is enough) is broken by it. A **second sign** is one of: a blank band of 2 points or more between two horizontal ruled lines above the row; vertical ruled lines at other places above than below (difference over 3 points); in two columns or more, another kind below than above, where both kinds are non-empty and each comes from two filled cells or more. Vertical lines are at other places only when each side has a line the other has not. Two signs: pieces `[0, r)` and `[r, n)`, `heading=True` on the row `r`. One sign: `NOTE_JOINED`. The blank band or the moved lines alone, below the heading rows and without a candidate row, also give `NOTE_JOINED`. On the recorded grids the first sign alone found every fused pair and nothing in the positive controls, but only with the rule on spanning cells; without it, group rows were found.
2. **Vertical labels.** The first column holds a `vertical` word, or on a scan a strip of at most 30 points between two vertical ruled lines whose cells span rows. The groups are the horizontal ruled lines that cross that strip. The label is the words inside a group's part of the strip that are vertical, joined in reading direction with any other word there, or `read_vertical` with confidence 80 or more. The label is removed from the cell it was glued to and written as one spanning cell over the rows whose middle lies in the group; when the label has no column of its own, a first column is added with an empty heading, and a cell that spanned the full width is widened to stay a group row. No ruled lines, or a label below 80: the text stays, OCR noise in the strip becomes `[not read]`, and the table gets `NOTE_GROUPS`.
3. **Values in the wrong row.** For each value cell (not in the first column, no row span) compare its box with the lines of the row labels (words of the first column that is not a group column of step 2, by their vertical extent). It is **shifted** when it overlaps the lines of its own row by less than 20% of its height and those of exactly one other row by 60% or more. Move it when all of these hold: its words are not OCR, a horizontal ruled line that crosses both the label column and the value's column lies between its middle and the lines of its own row, another such line bounds the target row on its far side, and the target cell is empty. A value inside the same band of ruled lines as its own row label is never shifted. Outside such a band, a value that overlaps another row's label lines more than its own, without meeting the rule above, gets `ROW_DOUBT`. Otherwise store it as `ROW_DOUBT` and put `NOTE_ROWS` on the table.
4. **Joined rows.** A label cell with two lines or more, of which exactly one is level with the value beside it, while the distance between its lines is not smaller than the smallest distance between neighbouring rows of one line, less 1 point: store its values as `ROW_DOUBT` and put `NOTE_ROWS` on the table. Rows are never cut apart here: a wrapped name and two names look the same.
4a. Steps 3 and 4 read their row labels from the same column.
5. **Cells and words.** An empty cell in which `ink` is over 2% inside the box of its row and column, shrunk by 2 points, and which holds no control, becomes `[not read]`, with `NOTE_LOST`. A word of the page that is inside the table's box and in no cell gives `NOTE_LOST` (its text goes to 3.5). A `limited` page without a table gets `NOTE_PAGE`. A table that holds or covers a `shaded` word gets `NOTE_SHADED`, one that covers an `unread` area or stands on a `limited` page gets `NOTE_LOST`.

Nothing here reads an amount as a number.

### 3.5 Lost text: `src/kh_convert/lost_text.py` (new, pure)

`find(pages, tables, items) -> Edits`. A word is **held** when its middle lies in the box of an item or cell whose text contains it. Both are compared as letters and digits only, after NFKC and casefold, so quotes, ligatures and punctuation do not matter; a word that ends in `-` is held when its stem is there. Words that are not held and hold a letter or digit are grouped into lines (middles within half a line height) and lines into areas (gaps up to 2 line heights).

- An area with 2 lines or more whose words stand in 2 columns or more (left or right edges within 4 points): `NOTE_AREA`, then one line for each printed line, with ` | ` where a gap is over 12 points. `table_like=True`.
- Other areas in a picture: `NOTE_PICTURE` and the lines, only for words of the file itself; OCR words there are counted as `picture_words` and not stored, as today. Other areas outside pictures: `NOTE_OUTSIDE` and the lines, OCR words too.
- Words inside a table's box go after that table as an area; words inside a picture after the picture. A word of a header, footer or watermark that Docling put in the furniture layer is held.
- An `unread` area outside every table: `NOTE_PAGE` after the item above it.
- `unplaced` counts a lost area that gets no item: over 200 areas or 20,000 characters in a document.

### 3.6 Form controls: `src/kh_convert/form_marks.py` (new) and `table_marks.py`

- Field evidence is the `Widget` list that #161's `read` and `judge` give for the page (3.0), kept by the backend. This plan reads no widget annotation itself. When reading raised or the cap was hit, every option of the page is unclear and the page counts in `failures`.
- `drawn(picture, page)`: the squares of `table_marks.frames`, outside tables too.
- `settle(items, controls) -> Edits`. On one line, a control takes the text to its right when the line starts with a control, and the text to its left when the line ends with one; otherwise, with text within 30 points on both sides, the option is unclear. It works on items labelled `checkbox_selected` or `checkbox_unselected`, and for text items on the line of a control that has no such item within 30 points to its right, or else to its left. The evidence for one option, in this order: field, typed sign (`☐☑☒✓✔✗✘❏❐□■` in the word at the box), drawn square. A field decides alone, and the square under it is ignored; a field that is `unclear` stays unclear.
- **Several controls on one line** (`Smoker [x] Yes [ ] No`, also inside one text run): when words follow the last control, each control takes the words up to the next one and the words before the first are the caption; when the line ends with a control, each takes the words before it. The result is written inline in one text item, not as separate checkbox labels.
- `settle` fills #161's `text_repair.buttons` (signs written for PDF buttons) and `text_repair.unplaced` (the same number as `controls_unplaced`), so #161's `signs_unplaced` hold and its `check_form` stay as they are. Without a field: unclear when the typed sign and the drawn square disagree, when the drawn square is empty and the layout model says selected, or when it is neither empty nor crossed and the model does not say selected. No control at all: unclear.
- Stored as: selected and empty as Docling's two labels, unclear as a text item `[unclear mark] <label>`. OCR words that lie in the square by 80% are taken out of the label, whatever they say; a digit there makes the option unclear. Typed words are never taken out.
- A control with no text beside it: `NOTE_FORM` after the item above it, and `controls_unplaced` counts it.
- `table_marks.read_marks` keeps #161's `buttons` argument and its three rules (3.0): the settle step fills `button_boxes` for every button whose sign it writes.
- **D5** in `frames`: components are filtered by size before they are counted against `MAX_SHAPES`; squares whose neighbourhood holds 20 squares or more of the same size within 40 points are dropped, and set `View.unread` unless the table stands on a pattern area of 3.3. A limit, a failure, a rotated page or a table on two pages keeps today's note; only a search that ran and saw no square of box size gives none.

### 3.7 Labels and values: `src/kh_convert/label_pairs.py` (new, pure)

`pair(pages, tables, items, options, taken) -> Edits` for text items outside tables. `Page.fields: list[Field]` (box, kind, hidden) comes from the same `Widget` list through `facts`. A visible filled text or choice widget marks the words inside its box as one value, even when the converter put several such values into one block; they are taken out of it by place. Such a value pairs with the only text on its line to its left (no colon needed), else with the only text directly above; otherwise it keeps its place under `NOTE_FORM`. Hidden fields are never paired. Only items of one printed line (`Page.lines_in`) are paired, and only over a gap of 200 points or less. A label item of several lines, a value item of several lines, or two labels in one item keep their order and get `NOTE_FORM` and `form_unclear`. `options` are the refs that 3.6 found to be options; an item in `taken` is never changed. A **label** is a line that ends in `:` and has at most 8 words. Its **value** is the only other line whose middle is within 3 points of the label's and which stands to its right with no other text or vertical ruled line between. When each is the other's only candidate, the label's item becomes `<label> <value>` and the value's item is removed. A run of two or more labels in items of their own, of which one or more has no pair and the next items hold as many lines: `NOTE_FORM` before the first and `form_unclear`; order unchanged. A line of units under a value (`EUR`) is not a value of its own: it joins the value on the same line. A caption of options (a label with an option on its line, or else with an option as the next item below it) is moved directly before its first option: the item is removed and added again before that option.

### 3.8 The hub: figures, flags and the hold

Contract v1 gets two optional parts, so an old converter still works with a new hub:

```python
class LayoutFigures(_Strict):   # ConvertResponse.layout: LayoutFigures | None = None
    # each int = Field(default=0, ge=0)
    shaded; shaded_unread; separated; joined; groups; groups_unclear; moved; rows_unclear; cells_unread
    lost_areas; picture_areas; picture_words; values_unconfirmed; values_unchecked; controls_unplaced; controls; controls_unclear; paired; pairs_unclear; unplaced; limited; failures
    seconds: float = Field(default=0, ge=0)
    pages: list[Annotated[int, Field(ge=1, le=MAX_PAGE)]] = Field(default=[], max_length=MAX_REPLACED_PAGES)
# ConvertChunk
form_uncertain: bool | None = None
```

- `quality.metrics.layout_check`: the figures, with `pages` cut to 20 and `page_count`.
- A finding is **safely qualified** when the stored text asserts nothing doubtful: `[unclear mark]`, `[not confirmed: ...]`, labels and values left in their order under `NOTE_FORM`, text read through a pattern, lines of a lost area stored as printed, a check stopped by a limit (`NOTE_LOST`, `NOTE_UNCHECKED`). It marks the rendition and does not hold it.
- A finding **holds** the rendition (degraded) when content is missing or an association may be wrong:

| Reason | Figures above 0 |
|---|---|
| `table_incomplete` | `unplaced`, `shaded_unread` (counts also a pattern found and left unread by a limit), `cells_unread`, `failures` |
| `table_unresolved` | `rows_unclear`, `joined`, `groups_unclear` |

  `controls_unplaced` holds through #161's `signs_unplaced` (3.6). `unplaced + failures`, the two kinds of loss with no place, are part of this. Both reasons come after `table_errors`. A held rendition never replaces the active one; an approver can accept it, as for every degraded one.
- Reasons `form_unclear` (`controls_unclear + controls_unplaced + pairs_unclear > 0`; a doubtful paired or field value counts in `pairs_unclear`) and `table_unclear` (`tables.unclear > 0` or `lost_areas > 0`) are marks. The whole read is `table_uncertain: true` with `table_unclear` even without `metrics.table_structure`. The converter sets `table_uncertain: true` on the chunks of `table_like` text and of every table with a note or sign. `View.uncertain` is true for a note and for a cell with a sign.
- The rules of #154 for tables without confirmed headings are unchanged.
- `form_uncertain` goes the way of `table_uncertain`: normalisation, chunk locator, search row, hit, section read, whole read (`layout_check` in the metrics and at least one of `controls`, `controls_unclear`, `paired`, `pairs_unclear` above 0; true with the reason `form_unclear`), REST models, web. A field of its own, because `table_uncertain: null` means "no table".
- MCP instructions, added after the sentence on `table_uncertain`: `When form_uncertain is true, the state of an option or the value of a label in that text is not confirmed: never say that an option was or was not chosen on that basis. In a text, [unclear mark], a value inside [not confirmed: ...], [row not confirmed: ...], [binding not confirmed: ...] or [not checked: ...] is in doubt: never state it as a fact, and name the doubt when you quote it. [unclear mark] and [not read] mean that the state or value is not known.`
- Snippet: up to 8 notes are kept, not 4, and every cut follows section 3.2a. Cut bodies keep their flags, and every piece of a split table or area repeats its notes. A prose hit that holds `NOTE_AREA` gives that note and the lines that match the query; the chunker repeats the note in every piece of an area, and `ROOM` is 160 tokens. `NOTES` gets the first words of each new table note (`[Some text of this table`, `[Some rows of this table`, `[This may be two tables`, `[The group labels`, `[Numbers of this table`). A prose hit whose chunk holds `NOTE_FORM` past character 400 starts with that note, then the first 400 characters.

### 3.9 The worker

`PdfPipelineOptions` gets `generate_parsed_pages=True`, and the pages are released after `facts`. After Docling: `facts`, then `form_marks.settle`, `readings.check` (its values go into the facts), `table_repair.repair`, `lost_text.find` and `label_pairs.pair` in this order (the last gets `options` and `taken` from the first three), each in its own `try`, then `merge`, inside the `try` of `apply`. A check that raises is counted in `failures`, logged by exception type only, and its edits are dropped. `apply` in one more `try`: if it raises, the unrepaired document is used and `failures` is 1. The copy goes through `build_views`, whose views get `Applied.notes`, then `read_marks`, `export_markdown` and `chunk_document`; the **raw** document goes to `document_gz_b64`. `chars` and the pages without text are counted on the copy after `layout.strip_notes`, so a page that holds only a note is still a page without text and no note can pass the gates. `stats.tables` counts the raw document. `chunk["table"]` is mapped back to the raw ref. A document with no edits is not copied, so clean documents keep their Markdown byte for byte. For described documents the export is `lambda d: export_markdown(apply(d, edits).document, views)`.

Images (PNG, JPEG, TIFF) use another Docling backend: they get 3.4, 3.5 and 3.7 without ruled lines and ink, `form_marks.settle` without controls (so their options read as unclear), and no 3.3. The guide says so.

### 3.10 Synthetic pages and their truth

One new file, `selftest-layout.pdf`, from `scripts/make_layout_pdf.py` (standard library only, deterministic, built on `make_tables_pdf` and `make_selftest_pdf`). All text is invented. It is converted as text and as a scan.

| Page | Content |
|---|---|
| 1 | Indexation: four columns, headings and two group rows on dots (0.8 pt squares, 2 pt pitch, grey 0.55), 7 rows |
| 2 | The same on cross-hatch (0.4 pt lines, 3 pt pitch, grey 0.55) |
| 3 | The same on black cross-hatch 1 pt wide: unreadable as a scan |
| 4 | Two tables of four columns, 6 pt apart, headings on dots, values with a year, an amount and `April 1` |
| 5 | The same without shading and without a gap |
| 6 | A table of 12 rows on black dots (1.1 pt squares, 2.2 pt pitch) over its whole area, no checkbox (D5, picture) |
| 7 | An offer with ruled rows and a vertical group column: an empty option above a subtotal, twice, and a total |
| 8 | The offer in tight rows of 11 pt without rules, wrapped names, amounts 4 pt higher |
| 9 | Vertical labels over groups of 2, 3 and 2 rows, ruled |
| 10 | A monthly payment table with one truly blank cell |
| 11 | Interactive checkboxes, on, off, on, off, over drawn empty boxes, and a radio pair |
| 12 | Drawn boxes left of their labels: crossed, empty, ticked, one with a digit; a yes/no pair on one line; a line of boxes after their labels |
| 13 | Typed signs (ZapfDingbats `8` for a crossed and `o` for an empty box) in three captioned groups |
| 14 | Payment labels in one column, values in another, one label without a value |
| 15, 16 | A list over a page break with repeated headings, then a table of another schema at the same place |
| 17 | 75 percentage pairs in three side-by-side lists |
| 18 | A 4x4 percentage matrix under two heading levels, with dashes |
| 19 | Two side-by-side lists of code, name and class, 24 rows |
| 20 | A picture without words, a paragraph with a hyphenated word at a line end and curly quotes, a numbered list: nothing may be added |

`src/kh_convert/layout_expected.py` holds the truth as cells, options and pairs in page order, and `layout_report(result, scanned) -> Report(wrong, unresolved, diagnostics)`. Text is compared exactly, spaces aside. No character stands for another: `7%` is not `79`, `B001` is not `Boo1`.

- `wrong`: a value in another place without a sign or note, a value that is not in the truth stated plainly, a definite option state that is wrong, or a note on pages 17 to 20 or on page 7 as text. It must be empty.
- `unresolved`: every truth value that is not stored exactly and plainly, though the text says so. These are failures of extraction, not passes. `EXPECTED_UNRESOLVED` names each by page, mode and cell. The self-test fails when the set differs. Text mode has no other. Both modes may name the two joined rows of page 8, which are never cut apart. A scan may also name pages 3 and 6 (unreadable by design), the values behind the patterns of pages 1, 2 and 4, and single numeric cells stored as a unit on the other pages except 17 to 19.
- **Positive controls (pages 17, 18 and 19).** As text every heading, cell, dash and code is exact and plain: no unit, no sign, no note, and no entry in any list. As a scan an explicitly marked failure is listed apart, in `SCAN_CONTROL_FAILURES`, by page and cell; it is counted as a failure and never as exact. An unmarked difference is `wrong`.
- The report gives `exact`, `unresolved`, `control_failures` and `wrong` as separate counts. A marked value is never in `exact`.
- **The lists do not grow by themselves.** p10 writes each entry once with its stored text, and reports each in its phase report and in the pull request. p4's test rejects an entry outside the places above, and p11 pins the lists as literals. A later new entry stops the phase (status=blocked) until the owner approves it. The truth stays as p4 wrote it.
- `diagnostics`: OCR readings that differ, for the report only.

No expectation of the self-tests of #154 or #161 is changed.

### 3.11 Running the real converter

The repository's `.venv` has no Docling, numpy or scipy. The released image has the same pins, so a phase runs its own code in it:

```bash
docker info >/dev/null 2>&1 || (nohup dockerd >/tmp/dockerd.log 2>&1 &) ; sleep 5
```

```bash
docker run --rm --network none -v "$PWD/src/kh_convert:/app/kh_convert:ro" -v "$PWD/scripts:/scripts:ro" --entrypoint python ghcr.io/tkcs-lab/knowledge-hub-convert@sha256:e25286305088a35efb2574bd0fcd05b9ab2ac63035665d58d67da93dd8bfa927 -m kh_convert.selftest
```

For other code replace `-m kh_convert.selftest` with `-c '<python>'`. Run one converter at a time: four at once took 90 seconds a page and not 5. If the image cannot be pulled, the phase stops with `status=blocked`.

### 3.12 Rollback

`khctl rollback --yes` returns to the release before the last upgrade **and restores the backup taken before that upgrade** (`cmd_rollback` of `khctl`; runbook, "Upgrade"). Every write after the upgrade is lost: documents, revisions, approvals and the renditions of the new converter. The active texts are those of before the upgrade. Feeds such as n8n send their documents again. There is no rollback of one document or of the converter alone, and no reprocess is needed after it. The sentence in the processing guide that says renditions stay after a rollback is wrong and is corrected.

## Manual steps

### Before implementation

**mb1-161-merged: merge the pull request of #161 (about 10 minutes, after its review)**

1. Have plan 161 implemented (`/tld:implement` with its plan URL).
2. Open its pull request from https://github.com/tkcs-lab/knowledge-hub/pulls and merge it. Do not start a release.
3. Done when https://github.com/tkcs-lab/knowledge-hub/blob/main/src/kh_convert/form_evidence.py exists and no release holds it.

### After implementation

**ma1-private-documents: compare the affected documents with their originals (about 60 minutes)**

The originals must not leave their host. Do this on a test installation built from the feature branch, or after the release.

1. Upgrade as the [upgrade order](https://github.com/tkcs-lab/knowledge-hub/blob/claude/dazzling-knuth-ata4v8/docs/guides/document-processing.md#reprocessing-and-upgrades) says, hub first.
2. Run `kh reprocess --doc doc:<uuid>` for the indexation notice, the certificate, the offer, the product form, and one document each of general and special terms.
3. Run `kh renditions list --doc doc:<uuid>` until the newest row is done. `passed` replaces the text by itself. `degraded` with `table_incomplete` or `table_unresolved` waits, and the old text stays. Do not approve it to get through this check; read its text on the review page and report it.
4. Compare the tab "Stored text" with the original for D1 to D10, the 75 percentage pairs, the 4x4 matrix, a table over a page break and the T4 surgical classification, including a row far down.
5. Over MCP run `search` for one row of each, then `get_doc` whole and with the hit's section. Note `table_uncertain` and `form_uncertain`.
6. Only when every item of step 4 is `pass`: run the insurance reasoning tests again.
7. Report in the pull request, one line for each of D1 to D10 and each control: `pass` (exact and in its place), `marked` (not resolved: doubtful or not read, and says so) or `fail` (wrong or missing without a sign), with the counts of `layout_check`, seconds and peak memory. Report no text, value or file name. **Only `pass` satisfies the gate. One `marked` or `fail` leaves the issue open.**

## Risks

- **Two tables can stay joined without a note** when the second starts with a row that breaks no number or date column, and neither a gap between ruled lines nor moved vertical lines shows it. The guide lists this.
- **Scanned words inside a picture** that is not in rows and columns are counted, not stored, as today.
- **A misreading that every reading repeats stays silent**, unless a confusable letter or a stray mark gives it away. Codes of scanned classification lists still need a check against the original.
- **Numbers behind dense patterns are not recovered**; they read as not confirmed.
- **A held document keeps the old text**, which carries none of these flags. `kh renditions list --state degraded` shows them.
- **More documents are held**, also by false doubts; a plain page must give none (pages 7, 17 to 20).
- **Signs lengthen chunks and lower search quality** for the marked values.
- **The private cases may differ** from the invented pages. D6 was reproduced only as joined rows; ma1 decides.
- **Too many notes** make the flag worthless. Pages 7 and 17 to 20 fail the self-test when a note appears on them.
- **A false separation** would make data into headings. It needs two signs and keeps every cell.
- **Added words can push out OCR words** beside a pattern. The self-test checks that every true word appears once.
- **Time.** A scan with patterns on every page takes longer; the caps of 60 and 30 seconds bound it, and the document timeout stays.
- **#161 may change in review.** Phase p0 checks the contract of 3.0 on `main` and stops when it does not hold.
- **A docling-core update** can change `insert_table`; the self-test then fails.

## Review disposition

An architect's review of the design raised five blocking points; all are taken in:

| Point | Where |
|---|---|
| A second table piece would lose its headings in the chunker | The copy makes it a table of its own (3.2) |
| Text lost with a picture has no flag | `lost_areas`, `table_like` (3.5, 3.8) |
| Comparing words cannot find text that OCR never read | `unread` areas and ink in empty cells (3.3, 3.4) |
| Holding on every limit would keep worse text active | Limits only mark; missing content, a known unread pattern and a doubtful association hold (3.8) |
| Notes disappear from prose snippets | `form_uncertain` and the snippet rule (3.8) |

Its overlay of texts was not taken; the copy does the same with fewer changes (3.2).

## Architecture review (owner, 2026-12-29)

| Finding | Where |
|---|---|
| Shared contract, one evidence source, one settle step, #161 first | 3.0, mb1, p0, p10 |
| No OCR equivalence; exact failures apart from diagnostics | 3.10 |
| Hold what cannot be said safely | 3.8 |
| Marked is unresolved; the gate needs `pass` | 3.10, ma1 |
| Exact and adversarial fixtures for the subtotal | p7, p10 |
| Punctuation, percentages, signs and disagreeing readings | 3.3a, p6 |
| Uncertainty through index, snippet, section and cuts | 3.2a, p2, p5, p10, p11 |
| Rollback restores the pre-upgrade backup | 3.12 |

**Approved** by the owner on 2026-12-29 with two constraints, both written in: positive controls (3.10, p4, p10, p11) and qualified units (3.2a, p2, p5, p7, p8, p10, p11). No further plan review unless the implementation finds a material architectural deviation. Implementation starts only after #161 is merged and p0 passes against the merged code; all expectations of #154 and #161 stay; only the combined release is published; the private acceptance (ma1) stays an open gate.

This plan has no `code.patch`: the workers write the code from the design.

## Implementation manifest

```yaml
plan_slug: pdf-evidence
manifest_version: 2
feature_branch: claude/dazzling-knuth-ata4v8
tracking_issue: 162
spec_change: pdf-evidence
max_parallel: 3
manual_before:
  - id: mb1-161-merged
    title: Merge the pull request of issue 161 into main, without a release
    why: Phase p0 and every phase after it edit its code and read its form evidence
    done_when: src/kh_convert/form_evidence.py exists on main and no release holds it
manual_after:
  - id: ma1-private-documents
    title: Compare the affected confidential documents with their originals
    why: The originals must not leave their host, so no test can read them
verify_after_merge:
  - .venv/bin/python -m pytest -q -m unit
final_checks:
  - "`tld plan deviations check --file docs/plans/162/deviations.md --plan docs/plans/162/plan.md --all` exits 0"
  - "CHANGELOG.md has entries for plan 162 under ## [Unreleased] and no new version heading"
  - "`tld ops docs-index check --profile .tld/toolkit.yaml` exits 0"
  - "`tld ops spec validate --profile .tld/toolkit.yaml` exits 0 and `openspec/changes/pdf-evidence` does not exist"
phases:
  - id: p0-foundation
    title: The feature branch takes in issue 161 and checks the shared contract
    depends_on: []
    complexity: S
    touches:
      - docs/plans/162/foundation.md
    edit:
      - docs/plans/162/foundation.md
    read:
      - docs/plans/162/plan.md
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/plans/162/plan.md (sections 3.0 and 3.11)
      1. git fetch origin main; git merge --no-edit origin/main. A conflict outside docs/plans and openspec/changes: stop with status=blocked.
      2. src/kh_convert/form_evidence.py must exist. Check each sentence of section 3.0 point 1 against it and against PageBackend. A different name or signature that offers the same: note it in foundation.md, which later phases follow. A missing promise (partial lists, hidden widgets, shown-page boxes, /V compared): stop with status=blocked and quote it.
      3. Run both converter self-tests as section 3.11 says, before any change.
      4. Write docs/plans/162/foundation.md: the merged commit, the real signatures of read() and judge(), where the backend keeps their result, where the interim sign placement lives (file and function names) and the self-test result.
    acceptance:
      - "foundation.md names the signatures of read and judge and the functions of step 4"
      - "The worker report quotes selftest: ok; it is not a verify entry because the profile does not allow the command"
  - id: p1-hub-intake
    title: The hub accepts the layout figures and holds only a loss no text can show
    depends_on: [p0-foundation]
    complexity: M
    touches:
      - src/knowledge_hub/processing/contract.py
      - src/knowledge_hub/processing/quality.py
      - src/knowledge_hub/processing/normalize.py
      - src/knowledge_hub/indexer/index_document.py
      - src/knowledge_hub/review/service.py
      - src/knowledge_hub/admin/bench_cmd.py
      - tests/support/fake_converter.py
      - tests/unit/test_processing_contract.py
      - tests/unit/test_processing_quality.py
      - tests/unit/test_processing_normalize.py
      - tests/integration/test_process_revision.py
      - tests/integration/test_bench_cmd.py
      - tests/integration/test_rest_reviews.py
    edit:
      - src/knowledge_hub/processing/contract.py
      - src/knowledge_hub/processing/quality.py
      - src/knowledge_hub/processing/normalize.py
      - src/knowledge_hub/indexer/index_document.py
      - src/knowledge_hub/review/service.py
      - src/knowledge_hub/admin/bench_cmd.py
      - tests/support/fake_converter.py
      - tests/unit/test_processing_contract.py
      - tests/unit/test_processing_quality.py
      - tests/unit/test_processing_normalize.py
      - tests/integration/test_process_revision.py
      - tests/integration/test_bench_cmd.py
      - tests/integration/test_rest_reviews.py
    read: []
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/plans/162/plan.md (section 3.8)
      1. contract.py: add LayoutFigures with exactly the fields of section 3.8, ConvertResponse.layout and ConvertChunk.form_uncertain, both None by default.
      2. quality.py: metrics["layout_check"] from resp.layout (pages cut to 20, plus page_count); the reasons table_incomplete and table_unresolved (both degrade, directly after table_errors, by the table of section 3.8), table_unclear also for lost_areas > 0, form_unclear (a mark, directly after table_unclear). Without resp.layout nothing changes.
      3. normalize.py and index_document.py: carry form_uncertain beside table_uncertain, left out when None.
      4. review/service.py _FIGURE_KEYS and admin/bench_cmd.py: add "layout_check".
      5. fake_converter.py: the mode "layout" answers layout = {"controls": 2, "controls_unclear": 1, "pages": [2]} and one chunk with form_uncertain true; the mode "layout-lost" answers layout = {"unplaced": 1, "pages": [2]}. Name both in the docstring. Pattern: the mode "tables".
      6. Tests in the named files: figures alone give metrics and no reason; each reason on its own and in order, controls_unplaced alone gives form_unclear, one case for every figure of the table of 3.8; limited, values_unconfirmed, values_unchecked, controls_unclear and pairs_unclear never degrade; 30 pages are cut to 20 with the count 30; an answer without layout is as before. test_process_revision.py: the mode layout is active with the mark; with the mode layout-lost on a reprocess of a published document the new rendition is degraded and the old one stays active.
    acceptance:
      - "The tests of step 6 pass and prove the spec scenarios Missing content, Doubtful row and Doubt that asserts nothing"
      - "grep -n layout_check src/knowledge_hub/review/service.py src/knowledge_hub/admin/bench_cmd.py prints a line for each file"
  - id: p2-hub-answers
    title: Search and get_doc carry form_uncertain, and snippets keep the new notes
    depends_on: [p1-hub-intake]
    complexity: M
    touches:
      - src/knowledge_hub/search/sql.py
      - src/knowledge_hub/search/snippet.py
      - src/knowledge_hub/search/units.py
      - src/knowledge_hub/tools/search.py
      - src/knowledge_hub/tools/docs.py
      - src/knowledge_hub/api/models.py
      - src/knowledge_hub/mcp/server.py
      - web/openapi.json
      - web/src/shared/api/schema.d.ts
      - web/src/shared/mocks/hub/document.ts
      - web/src/shared/mocks/hub/search.ts
      - tests/unit/test_search_snippet.py
      - tests/unit/test_search_sql.py
      - tests/integration/test_get_doc_section.py
      - tests/integration/test_process_revision.py
    edit:
      - src/knowledge_hub/search/units.py
      - src/knowledge_hub/search/sql.py
      - src/knowledge_hub/search/snippet.py
      - src/knowledge_hub/tools/search.py
      - src/knowledge_hub/tools/docs.py
      - src/knowledge_hub/api/models.py
      - src/knowledge_hub/mcp/server.py
      - web/openapi.json
      - web/src/shared/api/schema.d.ts
      - web/src/shared/mocks/hub/document.ts
      - web/src/shared/mocks/hub/search.ts
      - tests/unit/test_search_snippet.py
      - tests/unit/test_search_sql.py
      - tests/integration/test_get_doc_section.py
      - tests/integration/test_process_revision.py
    read:
      - docs/architecture/ai-consumption.md
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      The form figures that are assessed include controls_unplaced; test that a document with only that one answers form_uncertain true.
      Read first: docs/plans/162/plan.md (section 3.8), docs/architecture/ai-consumption.md
      1. Follow every use of table_uncertain in the six source files and add form_uncertain in the same way: true if any chunk of a section is, null when none was assessed. tools/docs.py: the whole read is null without metrics.layout_check or when controls, controls_unclear, paired and pairs_unclear are all 0, else whether the reasons hold form_unclear. _table_uncertain also answers true for the reason table_unclear without metrics.table_structure.
      2. mcp/server.py: add the two sentences of section 3.8 word for word at the end of INSTRUCTIONS.
      3. snippet.py: the five prefixes of section 3.8 in NOTES; keep up to 8 notes; search/units.py holds the pattern of the units of section 3.2a, and snippet.py and tools/docs.py:_cut keep each unit whole or drop it whole; a prose text that holds NOTE_AREA gives the note and the matching lines; a prose text that holds a line starting with "[Some options or labels of this form" after character 400 gives that line, a newline and the first 400 characters.
      4. Run `.venv/bin/kh api openapi --which hub --out web/openapi.json`, `npm --prefix web ci`, `npm --prefix web run gen:api`; add form_uncertain null to the two mocks; `npm --prefix web run verify` exits 0.
      5. Tests: a snippet and a body cut at every limit around a unit show its number only inside the whole unit; a long cell and a too wide table keep the sign or say that the row is not shown; a body cut at KH_MCP_MAX_BODY_BYTES keeps the flag; snippet keeps each new note beside its rows and the form note of a long prose chunk; a section with one uncertain and one clean form chunk is true; the mode layout of the fake converter gives true in search and get_doc; an answer without layout gives the key with null.
    acceptance:
      - "The tests of step 5 pass and prove the spec scenarios Unclear option in an answer and Extraction from before the form check"
      - "npm --prefix web run verify exits 0"
  - id: p3-web
    title: The browser application shows uncertain forms and the layout figures
    depends_on: [p2-hub-answers]
    complexity: S
    touches:
      - web/src/reader/components/reasons.ts
      - web/src/reader/components/reasons.test.ts
      - web/src/reader/components/TextFigures.tsx
      - web/src/reader/components/TextFigures.test.tsx
      - web/src/reader/pages/Document.tsx
      - web/src/reader/pages/Document.test.tsx
      - web/src/reader/pages/Search.tsx
      - web/src/reader/pages/Search.test.tsx
    edit:
      - web/src/reader/components/reasons.ts
      - web/src/reader/components/reasons.test.ts
      - web/src/reader/components/TextFigures.tsx
      - web/src/reader/components/TextFigures.test.tsx
      - web/src/reader/pages/Document.tsx
      - web/src/reader/pages/Document.test.tsx
      - web/src/reader/pages/Search.tsx
      - web/src/reader/pages/Search.test.tsx
    read: []
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      The layout line has a part for every figure of section 3.8, including joined, groups_unclear, controls_unplaced, failures, values_unconfirmed, values_unchecked and limited; one test case for each figure that holds, so no held rendition shows an empty line.
      Read first: docs/plans/162/plan.md (section 3.8)
      1. reasons.ts: form_unclear "some options or labels of a form are not confirmed; compare them with the original"; table_incomplete "a part of the document was not read; compare it with the original before you accept it"; table_unresolved "some rows, groups or tables may be bound wrongly; compare them with the original before you accept the text".
      2. Document.tsx and Search.tsx: beside the table line, when form_uncertain === true, the line "Form options or labels not confirmed: check the original".
      3. TextFigures.tsx: when layout_check has a value above 0, a line "Layout check" with these parts, each only above 0: "<n> areas on patterns (<n> unread)", "<n> tables separated", "<n> values with a doubtful row", "<n> cells not read", "<n> areas of lost text stored", "<n> form options (<n> unclear)", "<n> losses without a place", and the pages as the table line shows them. The parts read shaded and shaded_unread, separated, rows_unclear, cells_unread, lost_areas, controls and controls_unclear, unplaced.
      4. Extend the four test files as the table_uncertain and table_structure cases do, for true, false and null.
    acceptance:
      - "npm --prefix web run verify exits 0 with the new cases"
  - id: p4-fixtures
    title: Twenty synthetic pages and their truth, checked cell by cell
    depends_on: [p0-foundation]
    complexity: M
    touches:
      - scripts/make_layout_pdf.py
      - src/kh_convert/selftest-layout.pdf
      - src/kh_convert/layout_expected.py
      - tests/unit/test_selftest_layout.py
    edit:
      - scripts/make_layout_pdf.py
      - src/kh_convert/selftest-layout.pdf
      - src/kh_convert/layout_expected.py
      - tests/unit/test_selftest_layout.py
    read:
      - scripts/make_tables_pdf.py
      - scripts/make_selftest_pdf.py
      - src/kh_convert/selftest.py
      - src/kh_convert/selftest_expected.py
      - tests/unit/test_selftest_pdf.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/plans/162/plan.md (section 3.10), scripts/make_tables_pdf.py
      1. make_layout_pdf.py: the 20 pages of section 3.10, standard library only, with the helpers title, table, square and rules of make_tables_pdf and text_op of make_selftest_pdf. Page 11 needs /AcroForm in the catalog and /Annots with widgets (/FT /Btn, /V and /AS, /AP with /Yes and /Off forms) over drawn empty squares.
      2. Commit the output as selftest-layout.pdf.
      3. layout_expected.py (no Docling import): the truth, EXPECTED_UNRESOLVED (empty) and layout_report(result, scanned) as section 3.10 defines them. The notes and signs it accepts are the literal strings of section 3.2, repeated in the file, so that it does not depend on the code it checks.
      4. test_selftest_layout.py: the committed file equals a fresh run; (page 7 has its vertical group, page 12 its boxes after labels, page 20 its hyphen, quotes and list) it has 20 pages; a hand-made right answer of pages 4, 7, 11 and 14 passes; each of these changes fails: 350 in the option row without a sign, a swapped heading, `[x]` for `[ ]`, a missing amount, a value that is not in the truth, a note on page 17. A stored 79 for 7% and Boo1 for B001 are wrong; the same as [not confirmed: 79 or 7%] is unresolved. EXPECTED_UNRESOLVED and SCAN_CONTROL_FAILURES start empty. A test rejects an entry outside the places of section 3.10 (none for pages 17 to 19 in EXPECTED_UNRESOLVED, none as text except page 8), and shows that a marked value is never counted exact. Give layout_report a parameter pages (default all) for this.
    acceptance:
      - "The layout_report tests prove the spec scenarios Native positive control, Marked scan failure and New unlisted failure on built results"
      - "test_selftest_layout.py passes with the refusals of step 4"
      - "python scripts/make_layout_pdf.py writes the committed file byte for byte"
  - id: p5-layout-core
    title: Page facts, edits and their application to a copy of the document
    depends_on: [p0-foundation]
    complexity: M
    touches:
      - src/kh_convert/layout.py
      - src/kh_convert/repairs.py
      - src/kh_convert/tables.py
      - tests/unit/test_kh_convert_layout.py
      - tests/unit/test_kh_convert_tables.py
    edit:
      - src/kh_convert/layout.py
      - src/kh_convert/repairs.py
      - src/kh_convert/tables.py
      - tests/unit/test_kh_convert_layout.py
      - tests/unit/test_kh_convert_tables.py
    read:
      - src/kh_convert/table_chunks.py
      - src/kh_convert/worker.py
      - src/kh_convert/pdf_backend.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/plans/162/plan.md (sections 3.1, 3.2 and 3.11)
      1. layout.py: exactly the classes, functions and constants of section 3.2. Standard library only.
      2a. layout.py: Page.fields as section 3.7 says.
      2. tables.py: View.notes as the end of section 3.2 says; pack, _split, _fitted, by_lines and _within treat a unit of section 3.2a as one word and drop it whole, with the ellipsis, when it does not fit.
      3. repairs.py: facts and apply as section 3.2 says; Docling is imported inside functions only. facts takes unread, shaded (boxes of words read through a pattern), controls, across, down, ink and limited from the backend attribute layout_pages (a dict of page number to an object with these names) when it exists, else empty lists, ink returning 0.0 and limited False.
      4. repairs.py, function problem() -> str | None: builds a small DoclingDocument with two pages, one 4x4 table, three texts and one picture, and checks: a split gives two tables in order with headings, an added text stands before or after its item, a removed item is gone, raw_refs is right for every changed ref, the raw document is unchanged (model_dump_json), text under a picture is not an item and a list marker is in the item's text, and two runs give the same result.
      5. Run problem() in the image: section 3.11 with -c 'from kh_convert import repairs; print(repairs.problem())'. It must print None. If the image of section 3.11 cannot be pulled or docker cannot be started, stop with status=blocked.
      5a. View.uncertain is true for a cell that holds a sign. tables.kind, column_kinds and looks_like_data read a cell without its signs (VALUE_DOUBT by its first reading); test that a heading decision is the same with and without signs.
      6. Tests that cut a text and a table with the unit [not confirmed: 93517 or 93511] at every budget and see 93517 only inside the whole unit; that pack at 128 tokens never cuts inside a unit and repeats the notes in every piece. Unit tests of merge (a ref taken twice raises), taken, the defaults, and View.notes in note, uncertain and every piece of pack.
    acceptance:
      - "test_kh_convert_layout.py and test_kh_convert_tables.py pass"
      - "repairs.problem() prints None in the released image; the report quotes the output"
      - "grep -n '^import\\|^from' src/kh_convert/layout.py shows the standard library only"
  - id: p6-shading
    title: Text on patterned backgrounds is read after the pattern is removed
    depends_on: [p5-layout-core, p4-fixtures]
    complexity: M
    worker_level: strong
    worker_level_reason: Image processing whose thresholds decide whether amounts survive
    touches:
      - src/kh_convert/shading.py
      - src/kh_convert/readings.py
      - src/kh_convert/selftest_shading.py
      - tests/unit/test_kh_convert_readings.py
    edit:
      - src/kh_convert/shading.py
      - src/kh_convert/readings.py
      - src/kh_convert/selftest_shading.py
      - tests/unit/test_kh_convert_readings.py
    read:
      - src/kh_convert/layout.py
      - src/kh_convert/pdf_backend.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/plans/162/plan.md (sections 3.3 and 3.11)
      1. shading.py: read, lines and read_vertical as section 3.3 says, starting from its code. numpy, scipy and PIL are imported inside functions.
      2. selftest_shading.py: problem() -> str | None draws pages of selftest-layout.pdf with pypdfium2 at 3 pixels a point and checks: pages 1, 2 and 4 give every heading and group word except at most one wrong letter in a word; page 3 gives an unread area and no word; page 6 gives areas cut row by row; pages 7, 17 to 20 give no area; a grey gradient and a noisy photograph made with numpy give no area; a comma and a point in 12.345,67 on dots survive; lines finds the group borders of page 9 within 1 point; read_vertical reads its three labels; a deadline in the past gives limited; a blank cell on grey 0.8 and in a dark heading row has no ink in the bit mask.
      2a. readings.py as section 3.3a. Its unit tests give it fake readings: all agree and right, two readings differ, an empty reading, a digit beside o, a stray mark, native text untouched, the 2,001st cell.
      2b. selftest_shading also draws rows of 12 345,67, -5, +3, 7%, 4.4%, 0.5, (1 200), 2026-03-01, -12,50, 1,234.56, -0,5%, B004, B001 and 100 000 on grey, dots, cross-hatch and diagonal lines, and runs readings.check: every value is either read exactly with no doubt or is doubtful. One wrong value without doubt fails it.
      2c. A pattern area that was found and not read because a limit was hit counts in shaded_unread; limited alone stays a mark only where no pattern is known to be unread. Test it.
      3. Run problem() in the image. If the image of section 3.11 cannot be pulled or docker cannot be started, stop with status=blocked.
      4. When a check of step 2 fails after three attempts at its cause, stop with status=blocked and quote it. Do not weaken it.
    acceptance:
      - "selftest_shading.problem() prints None in the released image; the report quotes the output and the seconds for each page"
      - "test_kh_convert_readings.py passes; no value of step 2b is wrong without a doubt (spec scenarios Readings that differ and Sign that every reading drops)"
      - "These checks prove the spec scenarios Headings on a pattern and Pattern that hides its text at the level of a page"
  - id: p7-table-repair
    title: Separate tables, group labels, doubtful rows and unread cells
    depends_on: [p5-layout-core]
    complexity: M
    worker_level: strong
    worker_level_reason: The rules decide whether a value is moved, so a mistake makes a wrong statement
    touches:
      - src/kh_convert/table_repair.py
      - tests/unit/test_kh_convert_table_repair.py
    edit:
      - src/kh_convert/table_repair.py
      - tests/unit/test_kh_convert_table_repair.py
    read:
      - src/kh_convert/layout.py
      - src/kh_convert/tables.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/plans/162/plan.md (section 3.4)
      1. table_repair.py: repair as section 3.4 says, one function for each of the five steps. Standard library, layout and tables only.
      2. Tests build Page and Table by hand. Separate: the two tables of page 4 with a gap, with other vertical lines, with other kinds; one sign only gives NOTE_JOINED; two filled cells below are needed for the third sign (rows 'Water / not insured / not insured' then one row give no split); a group row that spans, a row of words in a table of words, and the 75 pairs, matrix and code list of pages 17 to 19 give no edit.
      3. Vertical labels: three groups of 2, 3 and 2 rows; the label glued to a row; a reading at 60 confidence; no ruled lines.
      4. Rows: the issue's subtotal beside an empty option, moved with file words and a ruled line; the same as OCR words, the same without a line, a price centred over three rows with lines under the label column only, a vertical group column before the labels, and the same with a filled target are marked and not moved; two lines in a label cell with one value; a wrapped name with its value in the middle gives no edit.
      4a. The exact shape of the issue: rows Product A 100, Product B 250, Optional product C, Group subtotal, with 350 assigned to the option row, its box level with the subtotal label and ruled lines between: moved, and the option stays blank. The same without lines, with OCR words, or with the subtotal cell filled: ROW_DOUBT and rows_unclear. Legitimate rows that give no edit and no sign: a wrapped name with its value on the first line, on the last line and in the middle; a top-aligned label with a bottom-aligned value inside one ruled band; a price merged over three rows; a price of an unselected option printed level with it above an empty subtotal; a footnote mark raised beside a value.
      4b. Read section 3.3a. A clean table with one VALUE_DOUBT gives one piece that keeps the sign and is uncertain.
      4c. A 10 pt value raised 4, 5, 6 and 7 pt in 11 pt rows without lines is either left in its row, moved, or marked; never plain in two places of doubt: when it overlaps the other row more than its own it is moved or marked.
      4d. Section 3.2a: rows_unclear, joined and groups_unclear write ROW_DOUBT or BINDING_DOUBT around each affected number; test that no affected number stands outside a unit.
      5. Cells: a blank cell is unchanged; ink of 5% gives [not read]; ink under a control does not; a shaded word, an unread area, a limited page and 50,001 cells give their notes.
      6. A test that every text of the input table is in the output or its count is in cells_unread, for all cases above.
    acceptance:
      - "test_kh_convert_table_repair.py passes and proves the spec scenarios Two tables of one width, Row of words in one table, Three vertical groups, Subtotal beside an empty option, Rows read as one, Blank cell and Cell with ink and no text"
      - "grep -n '^import\\|^from' src/kh_convert/table_repair.py shows the standard library and kh_convert only"
  - id: p8-lost-text-pairs
    title: Lost text is stored, and labels stand with their values
    depends_on: [p5-layout-core]
    complexity: M
    touches:
      - src/kh_convert/lost_text.py
      - src/kh_convert/label_pairs.py
      - tests/unit/test_kh_convert_lost_text.py
      - tests/unit/test_kh_convert_label_pairs.py
    edit:
      - src/kh_convert/lost_text.py
      - src/kh_convert/label_pairs.py
      - tests/unit/test_kh_convert_lost_text.py
      - tests/unit/test_kh_convert_label_pairs.py
    read:
      - src/kh_convert/layout.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Section 3.2a: under NOTE_FORM every value and state whose pairing is in doubt is a unit ([binding not confirmed: v], [unclear mark]).
      Widget values (section 3.7): pair(...) reads Page.fields. Test the five fields of #161's scripts/make_form_pdf.py (labels without colon, for example "Name of the insured person"), with the five values given as one merged block, and a hidden field.
      Read first: docs/plans/162/plan.md (sections 3.5 and 3.7)
      1. lost_text.py: find as section 3.5 says. label_pairs.py: pair as section 3.7 says. Standard library and layout only.
      2. Tests of find: a table of words inside a picture gives one area with a line for each row and " | " between columns, table_like; three words of the file in a diagram give NOTE_PICTURE and no flag; the same as OCR words are only counted; a word in a table's box and in no cell follows the table; a held word gives nothing; an unread area outside tables gives NOTE_PAGE; the 201st area counts in unplaced; a stem with '-', a curly quote, a ligature and a list marker are held; OCR words outside a picture give NOTE_OUTSIDE.
      3. Tests of pair: the four labels and values of page 14; two values on one line are not paired; a value left of the label is not; a text or a vertical line between them prevents it; a value item of two lines, two labels in one item and a gap over 200 points keep the order; "EUR" joins its amount; a run of labels and then values without shared lines gives NOTE_FORM and keeps the order; a caption moves before its first option; an item in taken is unchanged; prose that ends in a colon before a paragraph is unchanged.
    acceptance:
      - "Both test files pass and prove the spec scenarios Table taken for a picture, Clean document and Label and value at the level of the rules"
  - id: p9-form-controls
    title: Options take their state from the form field, the typed sign or the drawn box
    depends_on: [p5-layout-core, p4-fixtures]
    complexity: M
    touches:
      - src/kh_convert/form_marks.py
      - src/kh_convert/table_marks.py
      - src/kh_convert/selftest_controls.py
      - tests/unit/test_kh_convert_form_marks.py
      - tests/unit/test_kh_convert_table_marks.py
    edit:
      - src/kh_convert/form_marks.py
      - src/kh_convert/table_marks.py
      - src/kh_convert/selftest_controls.py
      - tests/unit/test_kh_convert_form_marks.py
      - tests/unit/test_kh_convert_table_marks.py
    read:
      - src/kh_convert/layout.py
      - src/kh_convert/selftest.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/plans/162/plan.md (sections 3.6 and 3.11)
      1. form_marks.py: drawn and settle as section 3.6 says; field evidence is the Widget list of form_evidence (section 3.0, foundation.md), never read from pdfium here. settle uses the standard library and layout only.
      2. table_marks.py: the two changes under D5 only; read_marks keeps #161's signature (with buttons), its button rules and its tests.
      2a. Tests of the inline lines of #161's selftest-form.pdf: Smoker [x] Yes [ ] No, Pays by transfer [ ] Yes [x] No, Has another policy [x] Yes [ ] No, and both line-end forms.
      3. test_kh_convert_form_marks.py for settle (with a field unclear under a crossed box and under a typed sign: unclear): a selected field over a drawn empty box is selected; typed sign against drawn box, unclear; drawn empty against a selected label, unclear; boxes after their labels on one line; each kind of evidence alone; no evidence is unclear and never empty; "L]" and "DX]" inside the square leave the label; a digit inside makes it unclear; a typed word stays; a control without text gives NOTE_FORM; two controls on one line go to the labels right of them.
      4. selftest_controls.py: problem() -> str | None reads selftest-layout.pdf with pypdfium2: form_evidence read and judge with settle give the six states of page 11, with a crop box of [36 36 559 806] added too, and unclear or a raise with /Rotate 90; a widget with /V /Off and /AS /Yes is unclear and stays unclear under a drawn cross; drawn gives the squares of page 12; a picture of 25,000 dots gives no square and no Incomplete; a table on that picture without a box has unread False; the same with an OCR sign "☐" in a cell and a deadline in the past has unread True.
      5. Run problem() and box_rules_problem() of selftest.py in the image; both print None. If the image of section 3.11 cannot be pulled or docker cannot be started, stop with status=blocked.
    acceptance:
      - "test_kh_convert_form_marks.py and test_kh_convert_table_marks.py pass and prove the spec scenarios Interactive checkbox and Option without evidence"
      - "selftest_controls.problem() and selftest.box_rules_problem() print None in the released image; this proves the scenarios Pattern without a box, Drawn boxes, Box that cannot be judged and Box between two cells"
  - id: p10-wiring
    title: The converter runs the checks and answers their figures
    depends_on: [p0-foundation, p1-hub-intake, p6-shading, p7-table-repair, p8-lost-text-pairs, p9-form-controls]
    complexity: M
    worker_level: strong
    worker_level_reason: Brings five modules together inside Docling's threads and has to find the stage of any wrong value
    touches:
      - src/kh_convert/readings.py
      - src/kh_convert/text_repair.py
      - src/kh_convert/layout_expected.py
      - tests/unit/test_pdf_backend_repair.py
      - src/kh_convert/shading.py
      - src/kh_convert/table_repair.py
      - src/kh_convert/lost_text.py
      - src/kh_convert/label_pairs.py
      - src/kh_convert/form_marks.py
      - src/kh_convert/table_marks.py
      - src/kh_convert/pdf_backend.py
      - src/kh_convert/worker.py
      - src/kh_convert/table_chunks.py
      - src/kh_convert/chunks.py
      - src/kh_convert/__init__.py
      - src/kh_convert/selftest.py
      - tests/unit/test_kh_convert_pages.py
      - tests/unit/test_kh_convert_requirements.py
    edit:
      - src/kh_convert/layout_expected.py
      - src/kh_convert/readings.py
      - src/kh_convert/text_repair.py
      - tests/unit/test_pdf_backend_repair.py
      - src/kh_convert/shading.py
      - src/kh_convert/table_repair.py
      - src/kh_convert/lost_text.py
      - src/kh_convert/label_pairs.py
      - src/kh_convert/form_marks.py
      - src/kh_convert/table_marks.py
      - src/kh_convert/pdf_backend.py
      - src/kh_convert/worker.py
      - src/kh_convert/table_chunks.py
      - src/kh_convert/chunks.py
      - src/kh_convert/__init__.py
      - src/kh_convert/selftest.py
      - tests/unit/test_kh_convert_pages.py
      - tests/unit/test_kh_convert_requirements.py
    read:
      - src/kh_convert/layout.py
      - src/kh_convert/repairs.py
      - src/kh_convert/layout_expected.py
      - src/kh_convert/describe.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/plans/162/plan.md (sections 3.3 end, 3.8, 3.9 and 3.11)
      1. pdf_backend.py: the last paragraph of 3.3; PdfBackend.layout_pages as repairs.facts reads it, filled from shading (areas, lines, ink), the backend's Widget list and form_marks (drawn). Keep filling backend.button_boxes for read_marks. tests/unit/test_form_evidence.py and tests/integration/test_form_retrieval.py of #161 stay unchanged and pass. Remove #161's interim sign placement and checkbox settling that foundation.md names, keeping its OCR handling; the signs now come from the settle step only. A failure of either leaves the page as Docling had it and counts in layout_failures.
      2. worker.py: section 3.9, with generate_parsed_pages=True, the answer's "layout" with the figures of 3.8 when the document is a PDF or an image; seconds is the time of these checks.
      3. table_chunks.py and chunks.py: View.notes from Applied.notes; table_uncertain true on chunks of table_like text; _split_using_plain_text uses tables.by_lines for a text that holds a unit (section 3.2a); form_uncertain on chunks that hold a form item; the raw ref in chunk["table"].
      4. __init__.py: version 0.6.0.
      5. selftest.py: check_layout(artifacts) converts selftest-layout.pdf as text and as a scan and calls layout_report and fails on any wrong entry, or when the unresolved or control failures differ from EXPECTED_UNRESOLVED and SCAN_CONTROL_FAILURES; run() calls it, selftest_shading.problem and selftest_controls.problem. clean_markdown_problem and the older files stay as they are.
      6. Run the whole self-test in the image. For a page that fails, find the stage with facts and the edits, and fix the module at fault only when the change is under 20 lines and keeps its unit tests; report each such file as a deviation. A page that still fails after that: stop with status=blocked, naming page, mode and the stored text. In layout_expected.py change only EXPECTED_UNRESOLVED and SCAN_CONTROL_FAILURES, never the truth or the comparison; report every entry with its stored text. Never loosen it or a self-test of #154 or #161, and never add an EXPECTED_UNRESOLVED entry outside the places section 3.10 allows.
      6a. Fault injection in selftest.py: take Docling's own result for page 7, move the subtotal text to the option row above (its box unchanged), run facts, repair and apply, and require the subtotal back in its row with the option blank. Do the same without the ruled lines in the page facts and require the sign and rows_unclear.
      6b. Run the converter on selftest-form.pdf and require the five label and value pairs and the lines check_form expects.
      7. test_kh_convert_pages.py: a page whose only text was added counts as a page with text; a page that holds only a note is in without_text and adds nothing to chars.
    acceptance:
      - "The self-test compares the Markdown of page 20 with Docling's own export byte for byte (scenario Clean document)"
      - "The worker report proves the self-test output; it is not a verify entry because the profile does not allow the command"
      - "The self-test prints 'selftest: ok' in the released image with src/kh_convert mounted; the report quotes it"
      - "On selftest-layout.pdf the raw document of the answer has as many tables as Docling found (page 4 one table), and the chunks have more"
      - "grep -n '0.6.0' src/kh_convert/__init__.py prints one line"
  - id: p11-end-to-end
    title: Recorded answers go through the hub to search and get_doc, with time and memory
    depends_on: [p2-hub-answers, p10-wiring]
    complexity: M
    touches:
      - tests/fixtures/layout/text.json
      - tests/fixtures/layout/scan.json
      - tests/fixtures/layout/small.json
      - tests/integration/test_layout_evidence.py
      - tests/unit/test_selftest_layout.py
      - docs/plans/162/measurements.md
    edit:
      - tests/fixtures/layout/text.json
      - tests/fixtures/layout/scan.json
      - tests/fixtures/layout/small.json
      - tests/integration/test_layout_evidence.py
      - tests/unit/test_selftest_layout.py
      - docs/plans/162/measurements.md
    read:
      - src/kh_convert/layout_expected.py
      - tests/integration/test_table_structure.py
      - tests/unit/test_selftest_tables.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/plans/162/plan.md (sections 3.8, 3.10 and 3.11), tests/integration/test_table_structure.py
      1. Record the converter's answers for selftest-layout.pdf, text and scan, in the image, as tests/fixtures/table_structure was made: the whole answer as the converter gave it, as json.
      2. test_selftest_layout.py: both recorded answers have no wrong entry and exactly the expected lists, pinned here as literals; the text answer has no control failure and nothing of pages 17 to 19 unresolved.
      3. test_layout_evidence.py, for text and scan, through processing, storage and indexing to MCP search and get_doc (whole and section) and the REST answers: the heading and value of a row of pages 1 and 4; the payment table never under the contract headings; the subtotal of page 7 not on the option; page 8 with its sign in snippet and section; the group of each row of page 9; the options of page 11, and form_uncertain true, false and null; the lines of page 6 found by search with table_uncertain true; the row A023 of page 19 far down with its name and class; pages 17 to 19 as text exact and with table_uncertain false; as a scan each of their values exact or listed in SCAN_CONTROL_FAILURES and shown as a unit.
      4. Record pages 4, 8 and 9 converted with max_tokens 128 as tests/fixtures/layout/small.json and assert that every piece repeats the note.
      4a0. The lines of page 6 are required in text mode only; in scan mode require NOTE_LOST or the lines, and the flag.
      4a. For every sign and note of section 3.2: the MCP search snippet, the section read, the whole read, a body cut at the size limit and the small-token pieces hold each doubtful number or state only inside its whole unit, or not at all; a true flag alone does not pass. Sweep the snippet, the section read, the body limit and max_tokens values so that cuts fall before, inside and after a unit, with numbers that occur nowhere else. A held candidate (page 9 without its ruled lines, as a fake converter answer) leaves the active text in place.
      4b. For each filled field of #161's selftest-form.pdf: its value stands beside its own label with its page number in search and get_doc, and a hidden field's value is nowhere.
      5. measurements.md: seconds and peak_rss_bytes of three runs, one after another, of 0.4.0 (the image as it is) and of this tree on selftest-layout.pdf and selftest-tables.pdf, text and scan. When a median grows by more than 50% in seconds or 25% in memory, stop with status=blocked.
    acceptance:
      - "test_layout_evidence.py proves the spec scenario Cut at any place"
      - "test_layout_evidence.py proves the spec scenarios Filled field and Long cell and small pieces"
      - "test_layout_evidence.py passes for text and scan"
      - "docs/plans/162/measurements.md has the medians of both versions for four inputs"
  - id: p12-retirement
    title: Guide, instructions, changelog, index and specs describe what was built
    depends_on: [p3-web, p11-end-to-end]
    complexity: M
    touches:
      - docs/guides/document-processing.md
      - docs/guides/runbook.md
      - docs/guides/governance.md
      - docs/reference/configuration.md
      - docs/architecture/design.md
      - docs/architecture/ai-consumption.md
      - docs/README.md
      - CHANGELOG.md
      - openspec/**
    edit:
      - docs/guides/document-processing.md
      - docs/guides/runbook.md
      - docs/guides/governance.md
      - docs/reference/configuration.md
      - docs/architecture/design.md
      - docs/architecture/ai-consumption.md
      - docs/README.md
      - CHANGELOG.md
      - openspec/changes/pdf-evidence/proposal.md
      - openspec/changes/pdf-evidence/specs/document-indexing/spec.md
      - openspec/changes/pdf-evidence/specs/mcp-search-and-read/spec.md
      - openspec/specs/document-indexing/spec.md
      - openspec/specs/mcp-search-and-read/spec.md
    read:
      - docs/plans/162/measurements.md
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/plans/162/plan.md, docs/README.md, docs/guides/document-processing.md
      1. document-processing.md: the quality table gets table_incomplete and table_unresolved; the second reading of numbers and its limits; "Tables" gets the notes and signs of section 3.2, separate tables, group labels, doubtful rows and lost text; "Drawn boxes" becomes "Checkboxes and form options"; a section "The flag form_uncertain"; "Figures" gets layout_check with the meaning of each count and that they hold no text; "Limits" and "Known limitations" get the caps of 3.3 to 3.6, wrong characters that OCR reads with confidence, images, joined rows and dense black patterns; "Upgrade order" gets converter 0.6.0, a targeted reprocess and the rollback of section 3.12, which replaces the wrong sentence about renditions. Remove statements this change made untrue.
      2. ai-consumption.md: form_uncertain, the signs and the new instructions. governance.md, runbook.md, configuration.md and design.md: the reasons, figures and converter facts where they list table_unclear, table_structure or 0.4.0.
      3. CHANGELOG.md under ## [Unreleased]: Added (form_uncertain, layout_check, form_unclear, table_incomplete, table_unresolved), Changed (converter 0.6.0 converts every document again, hub first), Fixed (one line for D1 to D10), each with "(plan 162, issue #162)".
      4. docs/README.md: the row of document-processing.md names forms and patterned backgrounds. measurements.md is part of the plan and gets no row.
      5. Reconcile openspec/changes/pdf-evidence/ with docs/plans/162/deviations.md.
      6. `git diff --quiet $(git merge-base HEAD origin/main) origin/main -- openspec/specs` must exit 0, otherwise stop with status=blocked.
      7. `tld ops spec archive --profile .tld/toolkit.yaml pdf-evidence`, then `tld ops spec validate --profile .tld/toolkit.yaml` exits 0 and `grep -rn "TBD" openspec/specs` prints nothing.
      8. `tld ops docs-index check --profile .tld/toolkit.yaml` exits 0. Commit the moved change and the specs.
    acceptance:
      - "openspec/changes/pdf-evidence does not exist and `tld ops spec validate --profile .tld/toolkit.yaml` exits 0"
      - "`tld ops docs-index check --profile .tld/toolkit.yaml` exits 0"
      - "grep -c 'plan 162' CHANGELOG.md is 3 or more"
      - "grep -n 'form_uncertain' docs/guides/document-processing.md docs/architecture/ai-consumption.md prints a line for each file"
```
