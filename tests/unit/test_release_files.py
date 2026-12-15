"""The release workflow (plan 121): the live file once it holds the new design, else the plan copy."""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
LIVE = ROOT / ".github" / "workflows" / "release.yml"
PLAN_COPY = ROOT / "docs" / "plans" / "121" / "release.yml"
WORKFLOW = LIVE if "scripts/release_metadata.py" in LIVE.read_text() else PLAN_COPY

pytestmark = pytest.mark.unit

JOBS = {"validate", "converter-resolve", "converter", "converter-candidate", "hub", "product-test", "publish"}
WRITERS = {"converter", "converter-candidate", "hub", "publish"}


@pytest.fixture(scope="module")
def text() -> str:
    return WORKFLOW.read_text()


@pytest.fixture(scope="module")
def wf(text: str) -> dict:
    return yaml.safe_load(text)


def _triggers(wf: dict) -> dict:
    # YAML 1.1 parses the bare key `on` as boolean True.
    return wf["on"] if "on" in wf else wf[True]


def _steps(wf: dict):
    for name, job in wf["jobs"].items():
        for step in job["steps"]:
            yield name, step


def test_dispatch_has_only_dry_run_input(wf):
    dispatch = _triggers(wf)["workflow_dispatch"]
    assert list(dispatch["inputs"]) == ["dry_run"]
    assert dispatch["inputs"]["dry_run"]["type"] == "boolean"
    assert dispatch["inputs"]["dry_run"]["default"] is True


def test_top_level_permissions(wf):
    assert wf["permissions"] == {"contents": "read"}


def test_concurrency_serializes_runs(wf):
    assert wf["concurrency"]["group"] == "release"
    assert wf["concurrency"]["cancel-in-progress"] is False


def test_job_set(wf):
    assert set(wf["jobs"]) == JOBS


def test_job_names_start_with_release(wf):
    for key, job in wf["jobs"].items():
        assert str(job["name"]).startswith("release-"), key


def test_only_publish_has_an_environment(wf):
    with_env = {k for k, j in wf["jobs"].items() if "environment" in j}
    assert with_env == {"publish"}
    assert wf["jobs"]["publish"]["environment"] == "release"


def test_packages_write_jobs(wf):
    writers = {k for k, j in wf["jobs"].items() if j.get("permissions", {}).get("packages") == "write"}
    assert writers == WRITERS


def test_release_token_only_in_publish(wf):
    for name, job in wf["jobs"].items():
        assert ("TLD_RELEASE_TOKEN" in yaml.safe_dump(job)) == (name == "publish"), name


def test_publishing_jobs_need_a_real_run(wf):
    for name in ("publish", "converter-candidate"):
        assert "inputs.dry_run == false" in str(wf["jobs"][name]["if"]), name


def test_every_push_step_is_guarded(wf):
    pushes = [(j, s) for j, s in _steps(wf) if "push=true" in str((s.get("with") or {}).get("outputs", ""))]
    assert {j for j, _ in pushes} == {"converter", "hub"}
    for job, step in pushes:
        assert "inputs.dry_run == false" in str(step.get("if")), (job, step.get("name"))


def test_fp_tag_only_in_resolve_and_publish(wf):
    for name, job in wf["jobs"].items():
        assert ("fp-" in yaml.safe_dump(job)) == (name in {"converter-resolve", "publish"}), name


def test_pushed_digests_are_the_tested_manifests(wf):
    pushes = [s for _, s in _steps(wf) if "push=true" in str((s.get("with") or {}).get("outputs", ""))]
    for step in pushes:
        assert step["with"]["provenance"] is False, step.get("name")
        assert step["with"]["sbom"] is False, step.get("name")


def test_publish_ends_with_the_draft_release_published(wf):
    steps = wf["jobs"]["publish"]["steps"]
    assert "draft=false" in steps[-1]["run"]
    creators = [s for s in steps if "gh release create" in s.get("run", "")]
    assert len(creators) == 1
    assert "--draft" in creators[0]["run"]


def test_movable_tag_only_for_the_hub_image(text):
    movable = [line for line in text.splitlines() if "release_tag.sh" in line and "movable" in line]
    assert len(movable) == 1
    assert '"$HUB"' in movable[0]


def test_converter_matrix_matches_components(wf):
    components = json.loads((ROOT / "src/knowledge_hub/distribution/components.json").read_text())
    arches = {p.split("/", 1)[1] for p in components["converter"]["platforms"]}
    matrix = wf["jobs"]["converter"]["strategy"]["matrix"]["include"]
    assert {m["arch"] for m in matrix} == arches
    assert len(matrix) == len(arches)


def test_every_run_step_is_strict(wf):
    runs = [step["run"] for _, step in _steps(wf) if "run" in step]
    assert runs
    for run in runs:
        assert run.lstrip().startswith("set -euo pipefail"), run


def test_actions_are_official_v4_or_pinned(wf):
    uses = [step["uses"] for _, step in _steps(wf) if "uses" in step]
    assert uses
    for ref in uses:
        assert re.fullmatch(r"actions/[a-z-]+@v4", ref) or re.fullmatch(
            r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", ref
        ), ref


def test_no_skip_checks_or_latest(text):
    assert "skip_checks" not in text
    assert ":latest" not in text


def test_called_scripts_exist_and_subcommands_are_known(text):
    spec = importlib.util.spec_from_file_location(
        "release_metadata", ROOT / "scripts" / "release_metadata.py"
    )
    assert spec is not None and spec.loader is not None
    rm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rm)
    parser_text = (ROOT / "scripts" / "release_metadata.py").read_text()
    subcommands = set(re.findall(r"scripts/release_metadata\.py ([a-z-]+)", text))
    assert subcommands
    for sub in subcommands:
        assert f'add_parser("{sub}"' in parser_text, sub
    for script in set(re.findall(r"scripts/[\w./-]+\.(?:py|sh)", text)):
        assert (ROOT / script).is_file(), script
    for script in ("release_tag.sh", "ci_distribution.sh"):
        assert f"scripts/{script}" in text


def test_release_workflow_stops_on_gh_errors_other_than_404(text):
    probes = [line for line in text.splitlines() if "gh api" in line and "releases/tags/v" in line]
    assert len(probes) == 2
    assert all("2>/dev/null" not in line for line in probes)
    assert all('2>"$err"' in line for line in probes)
    assert text.count('grep -q "HTTP 404"') >= 3


def test_verify_index_reads_the_index_by_its_digest(text):
    lines = text.splitlines()
    raws = [i for i, line in enumerate(lines) if "imagetools inspect --raw" in line]
    assert len(raws) == 3
    for i in raws:
        assert '@$digest"' in lines[i], lines[i]
        before = "\n".join(lines[max(0, i - 3) : i])
        assert "--format '{{json .Manifest}}'" in before


def test_resolve_not_found_match_is_anchored(text):
    assert 'grep -Eq "(: not found$|manifest unknown|name unknown)" "$RUNNER_TEMP/inspect.err"' in text


def test_publish_rechecks_the_tag_after_tagging(text):
    tail = text[text.index("Tag the source commit") : text.index("Publish the GitHub release last")]
    assert tail.count("git/ref/tags/v$VERSION") == 2
    assert "after tagging, expected $SHA" in tail
