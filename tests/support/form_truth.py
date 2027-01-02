"""The exact truth of the form and mixed corpus (plan 163, 3.9): ``selftest-form.pdf`` and its sibling.

The truth is built by ``scripts/make_form_pdf.py`` with the files, so it cannot drift from them.
A *document* is read as ``{page: {"fields": [...], "sentences": [str], "text": [str]}}`` with 1-based page
numbers, a field being ``{label, value, state, visible}``; a converter result is brought to that shape by the
caller. ``fields`` are the controls and filled fields of the page, ``sentences`` the sentences read from it
and ``text`` any other text of it. ``form_report`` says what differs: ``wrong`` is a field with another value
or state, or one that is not in the truth; ``unresolved`` a control or the lost sentence that is absent, or a
control the reader gave up on; ``leaked_hidden`` a hidden field that the document shows, or whose value it
holds anywhere. A control whose value and appearance disagree, or which carries a drawn mark against its
value, has the state ``conflict``: a reader must say so, and neither guess is right.
"""

from __future__ import annotations

import copy
import importlib.util
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "make_form_pdf.py"
FORM_PDF = ROOT / "src" / "kh_convert" / "selftest-form.pdf"
MIXED_PDF = ROOT / "src" / "kh_convert" / "selftest-mixed.pdf"


def _load() -> Any:
    sys.path.insert(0, str(SCRIPT.parent))
    try:
        spec = importlib.util.spec_from_file_location("make_form_pdf", SCRIPT)
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(SCRIPT.parent))
    return module


_SOURCE = _load()
FORM_PAGES = len(_SOURCE.FORM_KINDS)
FORM_KINDS: dict[int, str] = dict(enumerate(_SOURCE.FORM_KINDS, start=1))
MIXED_KINDS: dict[int, str] = dict(enumerate(_SOURCE.MIXED_KINDS, start=1))
MIXED: dict[int, dict[str, Any]] = copy.deepcopy(_SOURCE.MIXED)
LOST_SENTENCE: str = _SOURCE.LOST


def _field(f: Any) -> dict[str, Any]:
    return {
        "label": f.label,
        "value": f.value,
        "state": f.state,
        "visible": f.visible,
        "kind": f.kind,
        "appearance": f.appearance,
        "mark": f.mark,
    }


TRUTH: dict[int, dict[str, Any]] = {
    n: {
        "fields": [_field(f) for f in _SOURCE.FIELDS if f.page == n],
        "sentences": list(_SOURCE.SENTENCES.get(n, [])),
    }
    for n in range(1, FORM_PAGES + 1)
}
HIDDEN_VALUES: list[str] = [f.value for f in _SOURCE.FIELDS if not f.visible]


def truth_document() -> dict[int, dict[str, Any]]:
    """The document a perfect reader would give: the visible fields and the lost sentence."""
    document: dict[int, dict[str, Any]] = {}
    for n, page in TRUTH.items():
        fields = [
            {k: f[k] for k in ("label", "value", "state", "visible")} for f in page["fields"] if f["visible"]
        ]
        document[n] = {"fields": fields, "sentences": list(page["sentences"]), "text": []}
    return document


def _strings(page: dict[str, Any]) -> list[str]:
    found = [str(s) for s in page.get("sentences", [])] + [str(t) for t in page.get("text", [])]
    for field in page.get("fields", []):
        found += [str(field.get("label", "")), str(field.get("value", ""))]
    return found


def form_report(document: dict[int, dict[str, Any]]) -> dict[str, list[str]]:
    """``{wrong, unresolved, leaked_hidden}`` of a document against the truth of ``selftest-form.pdf``."""
    wrong: list[str] = []
    unresolved: list[str] = []
    leaked: list[str] = []
    for number, expected in TRUTH.items():
        page = document.get(number, {})
        found = {f.get("label"): f for f in page.get("fields", [])}
        for field in expected["fields"]:
            label = field["label"]
            if not field["visible"]:
                if label in found:
                    leaked.append(f"p{number} field {label!r} is shown")
                continue
            if label not in found:
                unresolved.append(f"p{number} control {label!r}")
                continue
            got = found[label]
            if got.get("state") in ("unresolved", "unknown"):
                unresolved.append(f"p{number} control {label!r} has no result")
            elif got.get("state") != field["state"]:
                wrong.append(f"p{number} {label!r}: state {got.get('state')!r} not {field['state']!r}")
            elif field["state"] == "filled" and got.get("value") != field["value"]:
                wrong.append(f"p{number} {label!r}: value {got.get('value')!r} not {field['value']!r}")
        known = {f["label"] for f in expected["fields"]}
        wrong += [f"p{number} field {label!r} is not in the truth" for label in found if label not in known]
        for sentence in expected["sentences"]:
            if sentence not in page.get("sentences", []):
                unresolved.append(f"p{number} sentence {sentence!r}")
        for value in HIDDEN_VALUES:
            if any(value in text for text in _strings(page)):
                leaked.append(f"p{number} holds the hidden value {value!r}")
    return {"wrong": wrong, "unresolved": unresolved, "leaked_hidden": leaked}
