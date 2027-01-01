"""The seven non-PDF content types and the two further conditions, end to end (plan 163, p38, 3.17 and 3.18).

``stage_app.StageApp`` is the converter of contract v2 with its real derive and evidence stages behind the
routes.
The recognition is that of ``raster_docs`` (pictures, with the TSV of a fake Tesseract) and of ``markup_docs``
(Word, PowerPoint, Excel and HTML, read by Docling's own backends), so the hub stores the assessment of the
real checks and the real source facts, and the answers are read raw through the MCP tools ``search`` and
``get_doc``. A right fixture is ``clear`` unless it is listed in ``KNOWN_LIMITS``; a limit is asserted as
*not* clear, with its reason, and never as passing. A wrong fixture says ``uncertain`` with a reason on
its passage (on every passage for a format without pages); a wrong value never stands without a mark.
"""

from __future__ import annotations

import io
import re
from typing import Any

import pytest

from knowledge_hub.embed.base import FakeEmbedder
from knowledge_hub.enhancement import auto
from knowledge_hub.enhancement import route as r
from knowledge_hub.enhancement.worker import EnhancementLane
from knowledge_hub.indexer.worker import Worker
from knowledge_hub.mcp.server import Deps
from knowledge_hub.processing import assessment as verdicts
from knowledge_hub.processing.profiles import ProfilesConfig
from tests.integration.test_enhancement_route_jobs import automatic, client, put_probe, ready_lane
from tests.integration.test_enhancement_worker import KH, PLAIN, PROFILES
from tests.integration.test_process_revision import admin as _admin
from tests.integration.test_process_revision import drain
from tests.integration.test_processing_repeat import kh
from tests.integration.test_processing_repeat import kh_yaml as _kh_yaml
from tests.integration.test_processing_stages import WriteOnceBlobs
from tests.integration.test_rendition_definers import policies as _policies
from tests.support import form_truth, layout_truth, markup_docs, native_docs, raster_docs
from tests.support.bearer import TestBearerResolver
from tests.support.principals import KH_CONFIG, alice_all
from tests.support.stage_app import (
    CONTENT_TYPES,
    NATIVE,
    StageApp,
    allow_types,
    install_pdf_ocr,
    submit_original,
)

pytestmark = pytest.mark.integration
admin = _admin
kh_yaml = _kh_yaml
policies = _policies

PICTURE_TYPES = {"png": "image/png", "jpeg": "image/jpeg", "tiff": "image/tiff"}
PAGELESS = tuple(markup_docs.NAMES)  # a Word, PowerPoint, Excel or HTML finding has no page and no box

# The right fixtures that are not clear, with the reason codes that the answer must carry (each is asserted as
# not clear). Sources: deviations p22d (a unit line stands outside the table of the correct Word and HTML
# tables), p22f (pictures stay uncertain in the real image: Tesseract is not independent of itself; some Word
# and Excel check boxes are unread), p28d (HTML with scripts or hidden content cannot confirm that it has no
# control).
KNOWN_LIMITS: dict[str, set[str]] = {
    "docx_table": {"unit_line_outside_table"},
    "html_table": {"unit_line_outside_table"},
    "docx_form": {"control_not_recognized"},
    "xlsx_form": {"control_unreadable", "control_not_recognized"},
    "html_form": {"control_unreadable", "hidden_controls"},
    **dict.fromkeys(PICTURE_TYPES, {"incomplete_checks"}),
}
# the reason code that is stored with the check that did not run (kh.assessments), for the pictures
LIMIT_CHECK = {"text_agreement": "ocr_not_independent"}
CLEAR = [n for n in markup_docs.NAMES if n not in KNOWN_LIMITS]
# the source facts (3.17) of the right fixtures: (state, reason) per fact
FACTS = {
    "docx_table": {
        "source_text_layer": ("not_applicable", "no_pages"),
        "no_form_controls": ("confirmed", None),
    },
    "docx_form": {"no_form_controls": ("disproven", "form_field")},
    "docx_picture": {"no_form_controls": ("unknown", "pictures_present")},
    "pptx_table": {"no_form_controls": ("confirmed", None)},
    "xlsx_table": {"no_form_controls": ("confirmed", None)},
    "xlsx_form": {"no_form_controls": ("disproven", "form_field")},
    "html_table": {"no_form_controls": ("unknown", "unread_content")},
    "html_form": {"no_form_controls": ("disproven", "form_field")},
    "png": {
        "source_text_layer": ("disproven", "raster_source"),
        "no_form_controls": ("disproven", "drawn_box"),
    },
}
# Wrong pictures whose fault the checks cannot show on the passage (listed, and asserted as not clear: the
# passage is uncertain only because the text check cannot run on a picture read by Tesseract itself). A
# deleted control has no place that a chunk covers; a changed digit needs an OCR that is not the reading's.
PICTURE_LIMITS = {
    "control_missing": "no chunk covers a control that the reading lacks",
    "digit_changed": "ocr_not_independent",
}
PICTURE_FAULT_REASON = {
    "cell_lost": "ink_in_empty_cell",
    "header_lost": "no_header",
    "tables_joined": "blank_band_between_rules",
    "subtotal_moved": "rows_on_one_line",
    "control_flipped": "control_state_differs",
    "heading_in_table": "heading_in_table",
}
# a wrong Word table of two tables joined makes a document that docling-core itself refuses: the derive stage
# answers document_invalid, and no text is published (nothing to mark, nothing wrong to read)
REFUSED = {("docx_table", "tables_joined")}


@pytest.fixture
def blobs() -> WriteOnceBlobs:
    return WriteOnceBlobs()


@pytest.fixture
def deps(app_settings, kh_config, app_pool, indexer_pool, blobs) -> Deps:
    return Deps(
        settings=app_settings,
        config=kh_config,
        app_pool=app_pool,
        indexer_pool=indexer_pool,
        bearer=TestBearerResolver(kh_config),
        blobs=blobs,
        embedder=FakeEmbedder(1024),
    )


def content_type_of(name: str) -> str:
    return PICTURE_TYPES[name] if name in PICTURE_TYPES else markup_docs.content_type(name)


def native_worker(indexer_pool, blobs, app: StageApp, tmp_path) -> Worker:
    kinds = ("process_revision", "validate_profiles", "build_index")
    return Worker(
        indexer_pool,
        None,
        FakeEmbedder(1024),
        KH_CONFIG,
        blobs,
        chunker_version=1,
        kinds=kinds,
        stage_client=app.client(tmp_path),
        profiles=ProfilesConfig(defaults=dict.fromkeys(CONTENT_TYPES, NATIVE)),
    )


async def publish(
    admin, fresh_db, indexer_pool, blobs, tmp_path, *, name: str, reading
) -> tuple[str, StageApp]:
    """Upload the original of fixture ``name`` with the given recognized document; return the document id."""
    allow_types(admin, "auto")
    app = StageApp(tmp_path)
    if name in PICTURE_TYPES:
        data = raster_docs.picture(name)
        app.read(data, reading, None, raster_docs.tsv(name))
    else:
        data = markup_docs.original(name)
        app.read(data, reading)
    got = submit_original(admin, fresh_db, data, content_type_of(name))
    await drain(native_worker(indexer_pool, blobs, app, tmp_path))
    return got["document_id"], app


def words(text: str) -> list[str]:
    return [w for w in re.findall(r"[^\W\d_]{4,}", text)][:5]


async def whole(mcp_client, doc: str) -> dict[str, Any]:
    res = await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{doc}"})
    assert not res.is_error, res.text
    return res.data


async def passages(mcp_client, admin, doc: str) -> list[dict[str, Any]]:
    """The hit of every stored passage of the document, as search answers it raw (one per chunk)."""
    rows = admin.execute(
        "SELECT text FROM kh.chunks WHERE document_id = %s ORDER BY ordinal", (doc,)
    ).fetchall()
    assert rows, "the document has no passage"
    found: dict[tuple, dict[str, Any]] = {}
    for (text,) in rows:
        query = " ".join(words(text)) or "table"
        res = await mcp_client.call(alice_all, "search", {"query": query, "limit": 50})
        assert not res.is_error, res.text
        for hit in res.data["hits"]:
            if hit["id"] == f"doc:{doc}":
                found[(hit["snippet"], hit["page_from"], hit["page_to"])] = hit
    # search answers two passages of identical text once
    assert len(found) >= len({text for (text,) in rows}), (len(found), len(rows))
    return list(found.values())


def checks_of(admin, doc: str) -> dict[str, dict[str, Any]]:
    (checks,) = admin.execute(
        "SELECT a.checks FROM kh.assessments a JOIN kh.renditions r ON r.id = a.rendition_id"
        " WHERE r.document_id = %s ORDER BY a.created_at DESC LIMIT 1",
        (doc,),
    ).fetchone()
    return {c["check"]: c for c in checks}


def facts_of(admin, doc: str) -> dict[str, tuple[str, str | None]]:
    rows = admin.execute("SELECT fact, state, reason FROM kh.source_facts WHERE document_id = %s", (doc,))
    return {fact: (state, reason) for fact, state, reason in rows.fetchall()}


def reasons(answer: dict[str, Any]) -> set[str]:
    return set(answer["assessment_reasons"])


# --- the right fixtures ----------------------------------------


RIGHT = [*markup_docs.NAMES, *PICTURE_TYPES]


@pytest.mark.parametrize("name", RIGHT)
async def test_a_right_fixture_is_clear_or_a_listed_limit_that_is_not(
    name, admin, fresh_db, policies, blobs, indexer_pool, tmp_path, mcp_client
):
    reading = raster_docs.right(name) if name in PICTURE_TYPES else markup_docs.right(name)
    doc, _ = await publish(admin, fresh_db, indexer_pool, blobs, tmp_path, name=name, reading=reading)
    answers = [await whole(mcp_client, doc), *await passages(mcp_client, admin, doc)]
    for answer in answers:
        assert answer["recognition"] == "native" and answer["provisional"] is False
        assert answer["content_type"] == content_type_of(name)
    if name in KNOWN_LIMITS:
        for answer in answers:
            assert answer["assessment"] == "uncertain", (name, answer["assessment_reasons"])
            assert KNOWN_LIMITS[name] <= reasons(answer) or len(reasons(answer)) == 5, (name, reasons(answer))
        if name in PICTURE_TYPES:  # the one check that cannot run, and why
            assert checks_of(admin, doc)["text_agreement"]["reason"] == "ocr_not_independent"
    else:
        assert name in CLEAR
        for answer in answers:
            assert (answer["assessment"], answer["assessment_reasons"]) == ("clear", []), name
    for fact, (state, reason) in FACTS.get("png" if name in PICTURE_TYPES else name, {}).items():
        assert facts_of(admin, doc)[fact] == (state, reason), (name, fact)


# --- the wrong fixtures ----------------------------------------

MARKUP_WRONG = [(n, f) for n in markup_docs.NAMES for f in markup_docs.faults_of(n)]


@pytest.mark.parametrize(("name", "fault"), MARKUP_WRONG, ids=[f"{n}-{f}" for n, f in MARKUP_WRONG])
async def test_a_wrong_office_or_html_fixture_is_marked_on_every_passage(
    name, fault, admin, fresh_db, policies, blobs, indexer_pool, tmp_path, mcp_client
):
    doc, _ = await publish(
        admin, fresh_db, indexer_pool, blobs, tmp_path, name=name, reading=markup_docs.wrong(name, fault)
    )
    if (name, fault) in REFUSED:
        assert admin.execute(
            "SELECT state, quality->'reasons' FROM kh.renditions WHERE document_id = %s", (doc,)
        ).fetchone() == ("failed", ["document_invalid"])
        assert (
            admin.execute("SELECT count(*) FROM kh.chunks WHERE document_id = %s", (doc,)).fetchone()[0] == 0
        )
        assert (await mcp_client.call(alice_all, "get_doc", {"id": f"doc:{doc}"})).is_error
        return
    limit = KNOWN_LIMITS.get(name, set())
    for answer in [await whole(mcp_client, doc), *await passages(mcp_client, admin, doc)]:
        assert answer["assessment"] in ("uncertain", "failed")
        # a reason that the right fixture does not have, on the whole text and on every passage
        assert reasons(answer) - limit, (name, fault, answer["assessment_reasons"])
        assert answer["recognition"] == "native"
    found = {c for c, v in checks_of(admin, doc).items() if v["outcome"] not in ("pass", "not_applicable")}
    assert found - {"derived_doubt"}, (name, fault)


# --- the wrong pictures ----------------------------------------

PICTURE_WRONG = [(n, f) for n in PICTURE_TYPES for f in raster_docs.FAULTS]


@pytest.mark.parametrize(("name", "fault"), PICTURE_WRONG, ids=[f"{n}-{f}" for n, f in PICTURE_WRONG])
async def test_a_wrong_picture_is_marked_on_its_passage_and_never_clear(
    name, fault, admin, fresh_db, policies, blobs, indexer_pool, tmp_path, mcp_client
):
    doc, _ = await publish(
        admin, fresh_db, indexer_pool, blobs, tmp_path, name=name, reading=raster_docs.wrong(name, fault)
    )
    whole_answer = await whole(mcp_client, doc)
    every = await passages(mcp_client, admin, doc)
    for answer in [whole_answer, *every]:
        assert answer["assessment"] == "uncertain"  # never clear: the OCR is not independent of the reading
        assert "incomplete_checks" in reasons(answer) or len(reasons(answer)) == 5
    first = [h for h in every if h["page_from"] <= 1 <= h["page_to"]]
    assert first, "the fault is made on the first page"
    if fault in PICTURE_LIMITS:  # a listed limit: marked only as incomplete, and asserted as such
        assert all(reasons(h) == {"incomplete_checks"} for h in first), (name, fault)
        return
    expected = PICTURE_FAULT_REASON[fault]
    assert any(expected in reasons(h) for h in first), (name, fault, [reasons(h) for h in first])
    for hit in every:  # the second frame of a TIFF is right and carries no reason of the fault
        if hit["page_from"] > 1:
            assert expected not in reasons(hit)


# --- the two further conditions of an automatic promotion (3.9, 3.17) ------------------------------------
# A policy that enhances automatically and promotes by rule, with auto_requires source_text_layer and
# no_form_controls. The enhancement reads the same original with the real evidence stage behind it: native0 is
# the enhanced reading, native1 the native one, and the two source facts are measured from the original.

BOTH = ["source_text_layer", "no_form_controls"]


def scan_pdf() -> bytes:
    """A PDF that holds only the picture of ``raster_docs`` (150 dpi, 612 x 792 points): no text layer."""
    from PIL import Image

    image = Image.open(io.BytesIO(raster_docs.picture("png"))).convert("RGB")
    out = io.BytesIO()
    image.save(out, format="PDF", resolution=150)
    return out.getvalue()


# the layout corpus without its two pages of check boxes (11, 12) and the page whose text layer lies (20): a
# PDF without controls whose text layer the fake OCR confirms on every page
KEPT = [n for n in sorted(layout_truth.TRUTH) if n not in (11, 12, 20)]


def layout_without_controls() -> bytes:
    import pypdfium2 as pdfium

    original = pdfium.PdfDocument(layout_truth.PDF.read_bytes())
    new = pdfium.PdfDocument.new()
    new.import_pages(original, pages=[n - 1 for n in KEPT])
    out = io.BytesIO()
    new.save(out)
    original.close()
    new.close()
    return out.getvalue()


def layout_reading():
    truth = layout_truth.truth_document()
    return native_docs.build(
        list(range(1, len(KEPT) + 1)), truth={new: truth[old] for new, old in enumerate(KEPT, start=1)}
    )


class Enhanced:
    """A published native text of a policy that promotes by rule, and its enhancement lane."""

    def __init__(self, admin, indexer_pool, blobs, tmp_path, context, worker, doc) -> None:
        self.admin, self.indexer_pool, self.blobs, self.tmp_path = admin, indexer_pool, blobs, tmp_path
        self.context, self.worker, self.doc = context, worker, doc

    def lane(self) -> EnhancementLane:
        return EnhancementLane(
            self.indexer_pool,
            self.blobs,
            FakeEmbedder(1024),
            KH,
            self.context,
            profiles=PROFILES,
            heartbeat_seconds=0.05,
        )

    def active(self) -> str:
        return self.admin.execute(
            "SELECT r.origin FROM kh.documents d JOIN kh.renditions r ON r.id = d.active_rendition"
            " WHERE d.id = %s",
            (self.doc,),
        ).fetchone()[0]

    def candidate(self) -> str:
        (rendition,) = self.admin.execute(
            "SELECT id FROM kh.renditions WHERE document_id = %s AND origin = 'enhanced'", (self.doc,)
        ).fetchone()
        return str(rendition)

    def rules(self) -> list[tuple]:
        return self.admin.execute(
            "SELECT action, rule, person FROM kh.promotions WHERE document_id = %s ORDER BY created_at",
            (self.doc,),
        ).fetchall()


async def enhanced_world(
    admin, fresh_db, indexer_pool, blobs, tmp_path, *, data: bytes, reading, requires: list[str]
) -> Enhanced:
    native, enhance = StageApp.pair(tmp_path)
    native.read(data, reading, reading)
    automatic(admin)
    admin.execute(
        "UPDATE kh.policies SET promotion = 'auto', auto_requires = %s WHERE name = 'auto'", (requires,)
    )
    put_probe(admin, PLAIN)
    context = r.RouteContext(client=client(enhance, tmp_path, "enhance"), route=PLAIN)
    worker = await ready_lane(
        admin, indexer_pool, blobs, native, enhance, tmp_path, context=context, kh_config=KH
    )
    got = submit_original(admin, fresh_db, data)
    await drain(worker)
    return Enhanced(admin, indexer_pool, blobs, tmp_path, context, worker, got["document_id"])


async def test_a_pdf_without_controls_and_with_a_confirmed_text_layer_is_promoted_by_the_rule(
    admin, fresh_db, policies, blobs, indexer_pool, tmp_path, monkeypatch
):
    install_pdf_ocr(monkeypatch, None)
    world = await enhanced_world(
        admin,
        fresh_db,
        indexer_pool,
        blobs,
        tmp_path,
        data=layout_without_controls(),
        reading=layout_reading(),
        requires=BOTH,
    )
    assert world.active() == "native"
    assert await world.lane().run_once() is True
    candidate = world.candidate()
    assert world.active() == "enhanced"
    assert world.rules() == [("promote", "auto", None)]
    facts = facts_of(admin, world.doc)
    assert facts["source_text_layer"] == ("confirmed", None) and facts["no_form_controls"] == (
        "confirmed",
        None,
    )
    assert (await auto.try_promote(indexer_pool, candidate))["action"] == "none"  # it is the active text


@pytest.mark.parametrize("kind", ["form", "scan"])
async def test_a_form_pdf_and_a_scan_are_not_promoted_and_the_answer_names_the_conditions(
    kind, admin, fresh_db, policies, blobs, indexer_pool, tmp_path, monkeypatch
):
    install_pdf_ocr(monkeypatch, None)
    if kind == "form":
        data, reading = form_truth.FORM_PDF.read_bytes(), native_docs.corpus("form")
    else:
        data, reading = scan_pdf(), raster_docs.right("png")
    world = await enhanced_world(
        admin, fresh_db, indexer_pool, blobs, tmp_path, data=data, reading=reading, requires=BOTH
    )
    assert await world.lane().run_once() is True
    candidate = world.candidate()
    assert world.active() == "native" and world.rules() == []  # nothing was promoted
    answer = await auto.try_promote(indexer_pool, candidate)
    assert answer["action"] == "held"
    assert "no_form_controls" in answer["unmet"], answer
    if kind == "scan":  # no text layer: a scan is never confirmed, whatever its reading says
        assert "source_text_layer" in answer["unmet"], answer
    facts = facts_of(admin, world.doc)
    assert facts["no_form_controls"][0] != "confirmed" and facts["source_text_layer"][0] != "confirmed"


async def stale_candidate(admin, fresh_db, indexer_pool, blobs, tmp_path, monkeypatch):
    """An enhancement whose candidate was assessed by a hub of quality version 1 (as before 0043)."""
    install_pdf_ocr(monkeypatch, None)
    world = await enhanced_world(
        admin,
        fresh_db,
        indexer_pool,
        blobs,
        tmp_path,
        data=layout_without_controls(),
        reading=layout_reading(),
        requires=BOTH,
    )
    with monkeypatch.context() as old:
        old.setattr(verdicts, "QUALITY_VERSION", 1)
        assert await world.lane().run_once() is True
    return world, world.candidate()


def quality_versions(admin, rendition: str) -> list[int]:
    rows = admin.execute(
        "SELECT quality_version FROM kh.assessments WHERE rendition_id = %s ORDER BY quality_version",
        (rendition,),
    )
    return [v for (v,) in rows.fetchall()]


async def test_a_candidate_assessed_before_0043_is_not_promoted(
    admin, fresh_db, policies, blobs, indexer_pool, tmp_path, monkeypatch
):
    world, candidate = await stale_candidate(admin, fresh_db, indexer_pool, blobs, tmp_path, monkeypatch)
    assert quality_versions(admin, candidate) == [1]
    assert world.active() == "native" and world.rules() == []
    held = await auto.try_promote(indexer_pool, candidate)
    assert held["action"] == "held" and held["unmet"] == ["evidence_stale"], held


async def test_a_candidate_assessed_before_0043_is_promoted_after_kh_processing_reassess(
    admin, fresh_db, policies, blobs, indexer_pool, tmp_path, monkeypatch, kh_yaml, capsys
):
    world, candidate = await stale_candidate(admin, fresh_db, indexer_pool, blobs, tmp_path, monkeypatch)
    # the command line adds the row of the current version (it converts nothing); the next decision of the
    # rule then meets every condition
    assert (await kh(capsys, "processing", "reassess", "--document", f"doc:{world.doc}"))[0] == 0
    await drain(world.worker)
    assert quality_versions(admin, candidate) == [1, verdicts.QUALITY_VERSION]
    assert (await auto.try_promote(indexer_pool, candidate))["action"] == "promoted"
    assert world.active() == "enhanced"


async def test_reassess_leaves_a_rejected_candidate_alone(
    admin, fresh_db, policies, blobs, indexer_pool, tmp_path, monkeypatch, kh_yaml, capsys
):
    """The rule of a full run holds for the command: a candidate that was rejected is not assessed again."""
    world, candidate = await stale_candidate(admin, fresh_db, indexer_pool, blobs, tmp_path, monkeypatch)
    admin.execute(
        "INSERT INTO kh.promotions (document_id, action, to_rendition, sha256, person)"
        " SELECT %s, 'reject', %s, sha256, 'approver@example.test' FROM kh.renditions WHERE id = %s",
        (world.doc, candidate, candidate),
    )
    assert (await kh(capsys, "processing", "reassess", "--document", f"doc:{world.doc}"))[0] == 0
    await drain(world.worker)
    assert quality_versions(admin, candidate) == [1]
    assert world.active() == "native"
