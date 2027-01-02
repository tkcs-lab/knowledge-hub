"""kh processing: output, exit codes and the rules of validate (plan 163, 3.6, 3.7, 3.8)."""

from __future__ import annotations

import json
import os
import re
import uuid
from typing import Any

import pytest
import yaml

from knowledge_hub import cli
from knowledge_hub.admin import processing_cmd
from knowledge_hub.config import load_config
from knowledge_hub.processing.contract_v2 import InfoV2, ResolvedV2

pytestmark = pytest.mark.unit

PDF = "application/pdf"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PNG = "image/png"
DOC = f"doc:{uuid.UUID(int=1)}"


class StubStages:
    """The resolver's answers by (profile, content type); anything else resolves."""

    def __init__(self, formats: list[str] | None = None) -> None:
        self.formats = formats or [PDF]
        self.problems: dict[tuple[str, str], list[dict[str, str]]] = {}
        self.sends: set[str] = set()
        self.asked: list[tuple[str, str]] = []

    async def info(self) -> InfoV2:
        return InfoV2(contract=2, stages=["recognize", "derive"], formats=self.formats, versions={},
                      models=[], catalog_hash="a" * 64, limits={})

    async def catalog(self) -> dict[str, Any]:
        return {"versions": {"docling": "x"}, "closed": {"A.url": "address"},
                "content_types": {PDF: {"pipelines": {"standard": {"available": True},
                                                      "vlm": {"available": False}}}}}

    async def resolve(self, request: dict[str, Any]) -> ResolvedV2:
        key = (request["profile"], request["content_type"])
        self.asked.append(key)
        if key in self.problems:
            return ResolvedV2(ok=False, errors=self.problems[key])
        return ResolvedV2(
            ok=True, effective={"profile": key[0]}, recognition_input={"p": key[0], "t": key[1]},
            derived_input={"token_budget": 512}, sends_pages=key[0] in self.sends,
        )


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for k in [k for k in os.environ if k.startswith("KH_")]:
        monkeypatch.delenv(k)


@pytest.fixture
def stub(monkeypatch) -> StubStages:
    stages = StubStages()
    monkeypatch.setattr(processing_cmd, "make_stage_client", lambda settings: stages)
    return stages


def write(tmp_path, **sections: Any) -> str:
    data = {
        "people": {"ann": "ann@x.org"},
        "groups": {
            "eng": {"members": ["ann"], "approvers": ["ann"]},
            "ops": {"members": ["ann"], "approvers": ["ann"]},
        },
        **sections,
    }
    path = tmp_path / "kh.yaml"
    path.write_text(yaml.safe_dump(data))
    return str(path)


def policy(**kw: Any) -> dict[str, Any]:
    return {"group": "eng", "kind": "document", "sources": ["n8n:wiki"], "content_types": [PDF], **kw}


def run(capsys, *argv: str) -> tuple[int, str]:
    code = cli.main(["processing", *argv])
    return code, capsys.readouterr().out


# --- validate -------------------------------------------------------------------------------------


def test_validate_names_the_path_of_a_misspelled_option(tmp_path, stub, capsys):
    config = write(tmp_path, processing={"profiles": {"quality": {
        "extends": "native-standard",
        "recognition": {PDF: {"pipeline": "standard", "options": {"imges_scale": 2.0}}}}}})
    path = "recognition.application/pdf.options.imges_scale"
    stub.problems[("quality", PDF)] = [
        {"path": path, "code": "unknown_option",
         "message": "imges_scale is not an option; did you mean images_scale"}
    ]
    code, out = run(capsys, "validate", "--config", config)
    assert code == 1
    assert out.strip() == (
        f"processing.profiles.quality.{path}: unknown_option:"
        " imges_scale is not an option; did you mean images_scale"
    )
    assert re.fullmatch(r"\S+: [a-z_]+: .+", out.strip())


def test_validate_reads_the_file_it_is_given(tmp_path, stub, capsys):
    other = write(tmp_path, processing={"profiles": {"mine": {"extends": "native-standard"}}})
    stub.problems[("mine", PDF)] = [
        {"path": "derivation.chunker.kind", "code": "unknown_kind", "message": "no"}
    ]
    code, out = run(capsys, "validate", other, "--json")
    assert code == 1
    report = json.loads(out)
    assert report["ok"] is False
    assert report["problems"][0]["path"] == "processing.profiles.mine.derivation.chunker.kind"


def test_a_clean_file_prints_nothing_and_exits_0(tmp_path, stub, capsys):
    config = write(tmp_path, processing={"defaults": {PDF: "native-standard"}})
    assert run(capsys, "validate", "--config", config) == (0, "")


def test_a_file_the_hub_refuses_is_a_finding(tmp_path, stub, capsys):
    config = write(tmp_path, processing={"defaults": {PDF: "nope"}})
    code, out = run(capsys, "validate", "--config", config)
    assert code == 1 and out.startswith("kh.yaml: config_invalid: ") and "unknown profile" in out


def test_a_format_the_profile_was_never_meant_for_is_no_problem(tmp_path, stub, capsys):
    stub.formats = [PDF, DOCX]
    stub.problems[("mine", DOCX)] = [
        {"path": "", "code": "unsupported_combination", "message": "vlm takes no DOCX"}]
    config = write(tmp_path, processing={"profiles": {"mine": {"extends": "granite-full"}}})
    assert run(capsys, "validate", "--config", config) == (0, "")
    # but named for that type it is one
    config = write(tmp_path, processing={"profiles": {"mine": {"extends": "granite-full"}},
                                         "defaults": {DOCX: "mine"}})
    code, out = run(capsys, "validate", "--config", config)
    assert code == 1 and "unsupported_combination" in out


def test_a_profile_that_sends_pages_is_an_error_as_default_and_as_processing(tmp_path, stub, capsys):
    stub.sends.add("granite-full")
    config = write(tmp_path, processing={"defaults": {PDF: "granite-full"}},
                   policies={"p": policy(processing="granite-full")})
    code, out = run(capsys, "validate", "--config", config)
    assert code == 1
    lines = out.strip().splitlines()
    assert any(x.startswith(f"processing.defaults.{PDF}: sends_pages_needs_enhancement: ") for x in lines)
    assert any(x.startswith("policies.p.processing: sends_pages_needs_enhancement: ") for x in lines)


def test_a_profile_that_sends_pages_is_fine_as_an_enhancement_profile(tmp_path, stub, capsys):
    stub.sends.add("granite-full")
    enhancement = {"mode": "automatic", "profile": "granite-full"}
    config = write(tmp_path, policies={"p": policy(enhancement=enhancement, override_approvers="ops")})
    assert run(capsys, "validate", "--config", config) == (0, "")


def test_the_warnings_of_3_6_and_3_8_are_printed_and_do_not_fail(tmp_path, stub, monkeypatch, capsys):
    monkeypatch.setenv("KH_CONVERTER_DESCRIBE_GROUPS", "eng")
    stub.problems[("granite-full", PDF)] = [
        {"path": "", "code": "unsupported_combination", "message": "not for this type"}]
    policies = {
        "pictures": policy(processing="native-quality"),
        "asked": policy(sources=["n8n:a"], enhancement={"mode": "on_request", "profile": "granite-full"}),
        "strict": {**policy(sources=["n8n:b"], enhancement={"mode": "automatic", "profile": "granite-full"})},
        "authored": {**policy(sources=["n8n:c"], verification="required"),
                     "content_types": ["text/markdown", PDF]},
        "way-back": policy(sources=["n8n:d"], override_approvers="ops",
                           enhancement={"mode": "automatic", "profile": "granite-full"}),
    }
    config = write(tmp_path, policies=policies)
    code, out = run(capsys, "validate", "--config", config, "--json")
    assert code == 0
    found = {(p["path"], p["code"]) for p in json.loads(out)["problems"]}
    assert ("policies.pictures", "picture_descriptions_not_available") in found
    assert ("policies.asked.enhancement", "on_request_holds") in found
    assert ("policies.strict", "no_way_back_to_native") in found
    assert ("policies.strict.enhancement.profile", "enhancement_not_available") in found
    assert ("policies.authored.verification", "verification_not_for_authored_text") in found
    assert not any(path == "policies.way-back" for path, _ in found)  # an override can return
    assert {p["severity"] for p in json.loads(out)["problems"]} == {"warning"}


def test_picture_descriptions_not_flagged_for_legacy_v1_or_local_only(tmp_path, stub, monkeypatch, capsys):
    monkeypatch.setenv("KH_CONVERTER_DESCRIBE_GROUPS", "eng,loc")
    groups = {"eng": {"members": ["ann"], "approvers": ["ann"]},
              "loc": {"members": ["ann"], "approvers": ["ann"], "local_only": True}}
    config = write(tmp_path, groups=groups, policies={
        "old": policy(),
        "local": policy(group="loc", sources=["n8n:l"], processing="native-quality"),
    })
    assert run(capsys, "validate", "--config", config) == (0, "")


def test_validate_needs_the_converter(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(processing_cmd, "make_stage_client", lambda settings: None)
    code, out = run(capsys, "validate", "--config", write(tmp_path))
    assert code == 2 and out.startswith("processing: processing is off")


# --- the read commands ----------------------------------------------------------------------------


def test_profiles_lists_presets_labels_the_references_and_names_the_users(tmp_path, capsys):
    config = write(
        tmp_path,
        processing={"defaults": {PDF: "mine"}, "profiles": {"mine": {"extends": "native-quality"}}},
        policies={"p": policy(processing="native-standard")},
    )
    code, out = run(capsys, "profiles", "--config", config)
    assert code == 0
    lines = out.strip().splitlines()
    assert [x.split()[0] for x in lines] == [*processing_cmd.PRESET_NAMES, "mine"]
    assert all("reference, not a recommendation" in x for x in lines if x.startswith("reference-"))
    assert f"mine  administrator  processing.defaults.{PDF}" in out
    assert "native-standard  built-in  policies.p.processing" in out
    code, out = run(capsys, "profiles", "--config", config, "--json")
    kinds = {r["name"]: r["kind"] for r in json.loads(out)["profiles"]}
    assert kinds["reference-kh16-granite"] == "reference"


def test_show_prints_the_definition_and_refuses_an_unknown_name(tmp_path, capsys):
    config = write(tmp_path, processing={"profiles": {"mine": {"extends": "native-quality"}}})
    code, out = run(capsys, "show", "mine", "--config", config)
    assert code == 0 and '"extends": "native-quality"' in out and out.startswith("mine: administrator")
    code, out = run(capsys, "show", "granite-full", "--config", config)
    assert code == 0 and "the converter owns the definition" in out
    code, out = run(capsys, "show", "nope", "--config", config)
    assert (code, out.strip()) == (1, "processing: unknown profile 'nope'")


def test_effective_prints_the_fingerprints_and_the_problems(tmp_path, stub, capsys):
    config = write(tmp_path)
    code, out = run(capsys, "effective", "native-quality", "--type", PDF, "--config", config, "--json")
    assert code == 0
    shown = json.loads(out)
    assert shown["ok"] and re.fullmatch(r"[0-9a-f]{64}", shown["recognition_fingerprint"])
    assert shown["derived_fingerprint"] != shown["recognition_fingerprint"] and shown["sends_pages"] is False
    stub.problems[("native-quality", DOCX)] = [
        {"path": "recognition", "code": "unsupported_content_type", "message": "no"}
    ]
    code, out = run(capsys, "effective", "native-quality", "--type", DOCX, "--config", config)
    assert code == 1 and out.strip() == "profile native-quality.recognition: unsupported_content_type: no"


@pytest.mark.parametrize(
    ("content_type", "pipeline", "applicable", "not_applicable"),
    [
        (PDF, "standard", ["table_alignment", "text_agreement"], {"cross_recognition": "no_second_reading"}),
        (PDF, "vlm", ["table_alignment", "cross_recognition"], {}),
        (DOCX, "simple", ["table_text_coverage", "text_agreement"],
         {"table_alignment": "grid_from_source", "cross_recognition": "no_second_reading"}),
        (PNG, "standard", ["table_alignment", "text_agreement"], {"cross_recognition": "no_second_reading"}),
        (PNG, "vlm", ["table_alignment", "cross_recognition"], {}),
    ],
)
def test_effective_prints_the_checks_of_the_quality_version(
    tmp_path, stub, capsys, monkeypatch, content_type, pipeline, applicable, not_applicable
):
    """The two lists of 3.18 for the profile's content type and pipeline, in --json and as text."""
    config = write(tmp_path)
    resolve = stub.resolve

    async def with_pipeline(request):
        answer = await resolve(request)
        return answer.model_copy(update={"effective": {**answer.effective, "pipeline": pipeline}})

    monkeypatch.setattr(stub, "resolve", with_pipeline)
    argv = ("effective", "native-quality", "--type", content_type, "--config", config)
    code, out = run(capsys, *argv, "--json")
    assert code == 0
    checks = json.loads(out)["checks"]
    assert (checks["quality_version"], checks["pipeline"]) == (2, pipeline)
    assert checks["not_applicable"] == not_applicable
    assert set(applicable) <= set(checks["applicable"])
    assert not set(checks["applicable"]) & set(checks["not_applicable"])
    assert len(checks["applicable"]) + len(not_applicable) == 15
    code, out = run(capsys, *argv)
    assert code == 0 and f"checks of quality version 2 ({pipeline}):" in out
    assert "  applicable: " + ", ".join(checks["applicable"]) in out
    shown = ", ".join(f"{c} ({r})" for c, r in not_applicable.items()) or "none"
    assert f"  not applicable: {shown}" in out


def test_catalog_summarises_and_json_has_the_document(tmp_path, stub, capsys):
    config = write(tmp_path)
    code, out = run(capsys, "catalog", "--config", config)
    assert code == 0 and f"{PDF}: standard, vlm (not available)" in out and out.startswith("catalog a")
    code, out = run(capsys, "catalog", "--config", config, "--json")
    assert json.loads(out)["catalog"]["closed"] == {"A.url": "address"}


# --- repeating one stage: what is checked before the database ---------------------------------------


@pytest.mark.parametrize("action", ["rederive", "reassess", "reindex"])
def test_the_selection_is_exactly_one_of_all_document_group(action, tmp_path, capsys):
    config = write(tmp_path)
    for flags in ([], ["--all", "--group", "eng"], ["--document", DOC, "--all"]):
        code, out = run(capsys, action, *flags, "--config", config)
        assert (code, out.strip()) == (2, "processing: give exactly one of --all, --document or --group")
    code, out = run(capsys, action, "--document", "doc:nope", "--config", config)
    assert (code, out.strip()) == (2, "processing: --document needs doc:<uuid>")
    code, out = run(capsys, action, "--group", "eng", "--limit", "0", "--config", config)
    assert (code, out.strip()) == (2, "processing: --limit must be at least 1")


def test_all_needs_the_digest_of_a_dry_run(tmp_path, capsys):
    code, out = run(capsys, "rederive", "--all", "--config", write(tmp_path))
    assert code == 2 and out.strip() == (
        "processing: --all needs --dry-run first, then --confirm with the digest it printed")


def rows(*specs: tuple[str, str, bool, bool, bool, bool]) -> list[tuple]:
    """(policy, content type, recognition, text, active text, job waiting) -> a row of the selection."""
    return [
        (uuid.UUID(int=i + 1), p, uuid.UUID(int=100 + i), ct, *rest) for i, (p, ct, *rest) in enumerate(specs)
    ]


def test_plan_rows_counts_per_action_and_skips_with_a_reason(tmp_path):
    config = load_config(write(tmp_path, processing={"defaults": {PDF: "native-quality"}},
                               policies={"old": policy(processing="legacy-v1")}))
    data = rows(
        ("old", PDF, True, True, True, False),       # legacy-v1
        ("none", PDF, True, True, True, False),      # default native-quality
        ("none", PDF, False, False, False, False),   # nothing stored
        ("none", PDF, True, True, True, True),       # a job waits
        ("none", PDF, True, True, True, False),
    )
    derive = processing_cmd.plan_rows("rederive", data, config, None)
    assert derive.numbers() == {"action": "rederive", "start": "derive", "selected": 5, "to_queue": 2,
                                "skipped": {"already_queued": 1, "legacy_v1": 1, "no_recognition": 1}}
    assert processing_cmd.plan_rows("reassess", data, config, None).skipped == {
        "already_queued": 1, "legacy_v1": 1, "no_text": 1}
    index = processing_cmd.plan_rows("reindex", data, config, None)  # the embedding needs no profile
    assert index.skipped == {"already_queued": 1, "no_active_text": 1} and len(index.revisions) == 3
    limited = processing_cmd.plan_rows("reindex", data, config, 2)
    assert len(limited.revisions) == 2 and limited.skipped["over_limit"] == 1


def test_the_digest_follows_the_selection_and_the_action(tmp_path):
    config = load_config(write(tmp_path, processing={"defaults": {PDF: "native-quality"}}))
    a = rows(("none", PDF, True, True, True, False), ("none", PDF, True, True, True, False))
    same = processing_cmd.plan_rows("rederive", a, config, None).digest
    assert same == processing_cmd.plan_rows("rederive", list(reversed(a)), config, None).digest
    assert re.fullmatch(r"[0-9a-f]{64}", same)
    assert same != processing_cmd.plan_rows("reassess", a, config, None).digest
    assert same != processing_cmd.plan_rows("rederive", a[:1], config, None).digest
