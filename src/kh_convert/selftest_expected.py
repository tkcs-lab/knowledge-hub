"""What the tables of selftest-tables.pdf hold, table by table in document order (plan 154, 3.7; pure).

Cells are written without blanks. A pair is (text layer, scan). The converter self-test and the hub's
integration test check against this one list.
"""

from __future__ import annotations

import re

# a pattern stands where OCR noise may sit beside what matters; a box is never read as something else
Cell = str | re.Pattern[str] | tuple["str | re.Pattern[str]", "str | re.Pattern[str]"]
_DOT = re.compile(r".{0,4}\[unclearmark\]")
_WORD = re.compile(r".{0,3}Yes.{0,3}\[\]")
_FULL = re.compile(r".{0,12}\[unclearmark\]")  # solid: could be white signs on a dark field
# a scan can read a digit in an empty box: then the box is unclear, never selected
_O_SCAN = re.compile(r".{0,12}\[(unclearmark)?\]")
_X = re.compile(r".{0,4}\[x\]")
_O = re.compile(r".{0,4}\[\]")
# (first page, headings, rows, uncertain)
Table = tuple[int, list[Cell], list[list[Cell]], bool]

_FEE_HEAD = ["Code", "Procedure", "Annualfee", "Monthlyfee"]
_FEES: list[list[Cell]] = [
    [f"C{i:03d}", f"Procedurenumber{i}", str(1000 + i * 7), "" if i % 5 == 0 else str(80 + i)]
    for i in range(1, 61)
]
_WORDS = ["Knee", "Hip", "Wrist", "Ankle", "Elbow", "Shoulder", "Finger", "Heel", "Neck", "Back"]
_LIST: list[list[Cell]] = [[f"{w}{k}", f"{w}group"] for k in ("repair", "scan", "brace") for w in _WORDS] * 2


def _group(text: str, width: int) -> list[Cell]:
    return ["[group]" + text, *[""] * (width - 1)]


TABLES: list[Table] = [
    (
        1,
        ["Item", "Prioramount(EUR)", "Newamount(EUR)", "Effective"],
        [
            ["Basefee", "1200", "1350", "2026-01-01"],
            ["Servicefee", "", "85", "2026-02-01"],
            ["Discount", "40", "", ""],
            ["Total", "1160", "1435", "2026-02-01"],
        ],
        False,
    ),
    (
        2,
        ["Policy", ("Annualpremium", "Annualpremium_&#124;"), "Monthlyinstalment", "Startdate", "Firstdue"],
        [
            ["Alpha", "2400", "200", "2026-03-01", "2026-03-15"],
            ["Beta", "3600", "300", "2026-04-01", "2026-04-15"],
            ["Gamma", "1800", "150", "2026-05-01", "2026-05-15"],
        ],
        False,
    ),
    (
        3,
        [("Policy", re.compile(r".{2,8}")), "Prior-Annual", "Prior-Monthly", "New-Annual", "New-Monthly"],
        [["Alpha", "2400", "200", "2520", "210"], ["Beta", "3600", "300", "3780", "315"]],
        False,
    ),
    (
        4,
        ["Option", "Selected", "Suminsured", "Premium"],
        [
            ["Dentalbasic", "[X]", "500000", "12"],
            ["Dentalplus", "[]", "", ""],
            ["Travel", "[]", "900000", "20"],
            ["Accident", "[X]", "750000", "15"],
            ["Vision", "", "", ""],
        ],
        False,
    ),
    (
        5,
        ["Option", "Selected", "Suminsured", "Premium"],
        [
            ["Dentalbasic", _X, "500000", "12"],
            ["Dentalplus", _O, "", ""],
            ["Travel", _O, "900000", "20"],
            ["Accident", _X, "750000", "15"],
        ],
        False,
    ),
    (
        6,
        ["Code", "Procedure", "Class"],
        [
            _group("GroupA:surgery", 3),
            ["A10", "Kneerepair", "3"],
            ["A11", "Hiprepair", "4"],
            _group("GroupB:dental", 3),
            ["B20", "Crown", "2"],
            ["B21", "Bridge", "2"],
        ],
        False,
    ),
    (
        7,
        ["Group", "Code", "Procedure"],
        [
            ["Surgery", "A10", "Kneerepair"],
            ["", "A11", "Hiprepair"],
            ["Dental", "B20", "Crown"],
            ["", "B21", "Bridge"],
        ],
        False,
    ),
    (8, ["Code", "Procedure"], [["A10", "Kneerepair"], ["A11", "Hiprepair"], ["A12", "Wristrepair"]], False),
    (8, ["Code", "Procedure"], [["B20", "Crown"], ["B21", "Bridge"], ["B22", "Implant"]], False),
    (
        9,
        ["Substance", "Measured", "Limit"],
        [["Lead", "&lt;LOQ", "5"], ["Zinc", "7", ">10"], ["Iron", "12", "40"]],
        False,
    ),
    (10, _FEE_HEAD, _FEES[:29], False),
    (11, _FEE_HEAD, _FEES[29:], False),
    (12, _FEE_HEAD, _FEES[:29], False),
    (13, ["", "", "", ""], _FEES[29:], True),
    (14, ["Procedure", "Class"], _LIST[:29], False),
    (15, ["", ""], _LIST[29:59], True),
    (16, ["Band", "100", "200"], [["Low", "1", "2"], ["High", "3", "4"]], True),
    (17, ["", "", ""], [["Region", "300", "400"], ["North", "7", "8"], ["South", "9", "10"]], True),
    (
        18,
        ["Item", "First", "Second"],
        [
            ["Pair", _X, (_O, _O_SCAN)],
            ["Boxednumber", ("7", re.compile(r"7?\[unclearmark\]")), ""],
            ["Dottedbox", _DOT, ""],
            ["Boxwithword", _WORD, ""],
            ["Fullbox", _FULL, ""],
            ["Farbox", "", ""],
        ],
        True,
    ),
]

# selftest-wide.pdf, converted with the smallest chunk budget (selftest.wide_problem)
WIDE_TOKENS = 128
_SIDE = [("A", "Knee"), ("B", "Hip"), ("C", "Wrist")]
_WORK = ["ligament repair", "joint replacement", "tendon surgery", "bone fixation", "cast removal"]
# pages 1 and 3: five rows of three lists side by side, a code and a procedure each
WIDE_SIDE = [
    [cell for code, part in _SIDE for cell in (f"{code}{i + 10}", f"{part}{work}".replace(" ", ""))]
    for i, work in enumerate(_WORK)
]
# page 2: the second heading is too long for a chunk; page 5: no heading row is detected
WIDE_CODES = (
    "K7Q9-Z2X4 V8J3-W5P1 M6R2-T9B8 H4N7-C3D5 F1G6-Y8L2 S9A3-E7U4 Q2W8-R5I6 B1D9-K3J7".replace(" ", "")
)
WIDE_TERMS = [["T1", "standard"], ["T2", "extended"], ["T3", "reduced"], ["T4", "waived"]]
# page 4: one cell of 60 words; the scan may misread a digit of a word
WIDE_WORD = re.compile(r"condition\w\w")
WIDE_WORDS = 60
