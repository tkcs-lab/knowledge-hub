"""The architecture model of the staged document processing (plan 163, 3.16): ``sysml/model/ingestion.sysml``.

The change touched six part definitions and added eleven dependencies; this names each of them, so a
removal or a rename fails a test and not only the generated architecture page.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

MODEL = Path(__file__).resolve().parents[2] / "sysml" / "model" / "ingestion.sysml"

TOUCHED = (
    "ProfileResolver",
    "Enhancement",
    "DocumentGate",
    "CandidateReview",
    "Converter",
    "DocumentProcessing",
)

# plan 163, 3.16: the dependencies the change added, as (from, to)
ADDED_DEPENDENCIES = {
    ("CandidateReview", "Adapters::Persistence"),
    ("CandidateReview", "HubRuntime::AuthOAuth"),
    ("CandidateReview", "HubRuntime::Governance"),
    ("Converter", "DocumentGate"),
    ("Converter", "ProfileResolver"),
    ("Enhancement", "Adapters::EmbedBlobs"),
    ("Enhancement", "Adapters::Observability"),
    ("Enhancement", "Adapters::Persistence"),
    ("Enhancement", "Converter"),
    ("Enhancement", "DocumentProcessing"),
    ("Indexer", "Enhancement"),
}

# what amendment 1 put into the descriptions of the two changed definitions and of CandidateReview
DESCRIBES = {
    "Converter": "source facts",
    "DocumentProcessing": "source facts",
    "CandidateReview": "source facts",
}


@pytest.fixture(scope="module")
def text() -> str:
    return MODEL.read_text(encoding="utf-8")


def part_defs(text: str) -> dict[str, str]:
    return {
        m.group(1): m.group(2)
        for m in re.finditer(r"part def (\w+) \{\s*doc /\*(.*?)\*/\s*\}", text, re.DOTALL)
    }


def dependencies(text: str) -> set[tuple[str, str]]:
    return set(re.findall(r"dependency from ([\w:]+) to ([\w:]+);", text))


@pytest.mark.parametrize("name", TOUCHED)
def test_every_part_def_the_change_touched_exists_with_a_description(text: str, name: str) -> None:
    defs = part_defs(text)
    assert name in defs
    assert len(defs[name].strip()) > 40


@pytest.mark.parametrize("name", sorted(DESCRIBES))
def test_the_changed_descriptions_name_the_source_facts(text: str, name: str) -> None:
    assert DESCRIBES[name] in part_defs(text)[name]


def test_the_converter_and_the_processing_part_name_the_stages_of_the_change(text: str) -> None:
    defs = part_defs(text)
    assert "derives Markdown and chunks from a stored recognition" in defs["Converter"]
    assert "recognition, derivation, assessment and index building" in defs["DocumentProcessing"]


def test_the_eleven_dependencies_of_the_change_are_in_the_model(text: str) -> None:
    assert len(ADDED_DEPENDENCIES) == 11
    assert ADDED_DEPENDENCIES <= dependencies(text)


def test_a_dependency_ends_in_a_part_the_model_defines(text: str) -> None:
    local = set(part_defs(text))
    for start, _ in dependencies(text):
        assert start in local
