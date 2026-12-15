"""scripts/release_tag.sh against a fake docker that keeps tags in a state file (plan 121)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "release_tag.sh"
REPO = "ghcr.io/x/convert"
TAG = "fp-abc"
D1 = "sha256:" + "1" * 64
D2 = "sha256:" + "2" * 64

FAKE_DOCKER = r"""#!/bin/sh
state="$FAKE_STATE"
echo "$*" >>"$state.calls"
[ "$1 $2" = "buildx imagetools" ] || exit 64
case "$3" in
  inspect)
    [ -z "${FAKE_INSPECT_ERROR:-}" ] || { echo "$FAKE_INSPECT_ERROR" >&2; exit 1; }
    ref="$4"
    d="$(sed -n "s|^$ref ||p" "$state" | tail -n 1)"
    [ -n "$d" ] || { echo "ERROR: $ref: not found" >&2; exit 1; }
    printf '{"digest": "%s"}\n' "$d"
    ;;
  create)
    [ "$4" = "--prefer-index=false" ] && [ "$5" = "-t" ] || exit 65
    printf '%s %s\n' "$6" "${7#*@}" >>"$state"
    ;;
  *) exit 66 ;;
esac
"""


@pytest.fixture
def env(tmp_path: Path) -> dict[str, str]:
    bindir = tmp_path / "bin"
    bindir.mkdir()
    docker = bindir / "docker"
    docker.write_text(FAKE_DOCKER)
    docker.chmod(0o755)
    state = tmp_path / "state"
    state.write_text("")
    return {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "FAKE_STATE": str(state)}


def run(env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["bash", str(SCRIPT), *args], env=env, capture_output=True, text=True)


def calls(env: dict[str, str]) -> list[str]:
    path = Path(env["FAKE_STATE"] + ".calls")
    return path.read_text().splitlines() if path.exists() else []


def test_a_new_tag_is_created(env):
    r = run(env, REPO, TAG, D1, "immutable")
    assert r.returncode == 0, r.stderr
    assert f"{REPO}:{TAG} -> {D1}" in r.stdout
    assert f"{REPO}:{TAG} {D1}" in Path(env["FAKE_STATE"]).read_text()
    assert any(" create " in f" {c} " for c in calls(env))


def test_the_same_digest_exits_0_without_create(env):
    Path(env["FAKE_STATE"]).write_text(f"{REPO}:{TAG} {D1}\n")
    r = run(env, REPO, TAG, D1, "immutable")
    assert r.returncode == 0, r.stderr
    assert "already points at" in r.stdout
    assert not any(" create " in f" {c} " for c in calls(env))


def test_immutable_refuses_a_different_digest(env):
    Path(env["FAKE_STATE"]).write_text(f"{REPO}:{TAG} {D1}\n")
    r = run(env, REPO, TAG, D2, "immutable")
    assert r.returncode == 1
    assert "refusing to move it" in r.stderr
    assert not any(" create " in f" {c} " for c in calls(env))


def test_movable_moves_it(env):
    Path(env["FAKE_STATE"]).write_text(f"{REPO}:{TAG} {D1}\n")
    r = run(env, REPO, TAG, D2, "movable")
    assert r.returncode == 0, r.stderr
    assert f"{REPO}:{TAG} -> {D2}" in r.stdout


def test_another_inspect_error_exits_1(env):
    r = run({**env, "FAKE_INSPECT_ERROR": "ERROR: unauthorized"}, REPO, TAG, D1, "immutable")
    assert r.returncode == 1
    assert "unauthorized" in r.stderr
    assert not any(" create " in f" {c} " for c in calls(env))


def test_an_error_that_merely_contains_not_found_is_not_a_missing_tag(env):
    err = "ERROR: failed to authorize: credential helper not found in PATH"
    r = run({**env, "FAKE_INSPECT_ERROR": err}, REPO, TAG, D1, "immutable")
    assert r.returncode == 1
    assert "credential helper" in r.stderr
    assert not any(" create " in f" {c} " for c in calls(env))


def test_not_found_of_another_ref_is_not_a_missing_tag(env):
    err = "ERROR: ghcr.io/x/other:fp-abc: not found"
    r = run({**env, "FAKE_INSPECT_ERROR": err}, REPO, TAG, D1, "immutable")
    assert r.returncode == 1
    assert not any(" create " in f" {c} " for c in calls(env))


@pytest.mark.parametrize("err", ["ERROR: manifest unknown", "ERROR: name unknown: repository"])
def test_registry_codes_are_a_missing_tag(env, err):
    r = run({**env, "FAKE_INSPECT_ERROR": err}, REPO, TAG, D1, "immutable")
    assert r.returncode == 1  # the fake keeps failing after create: only the match is under test
    assert any(" create " in f" {c} " for c in calls(env))


@pytest.mark.parametrize(
    "args",
    [
        (REPO, TAG, D1, "sometimes"),
        (REPO, TAG, "sha256:abc", "immutable"),
        (REPO, TAG, D1),
    ],
)
def test_bad_usage_exits_2(env, args):
    r = run(env, *args)
    assert r.returncode == 2
    assert calls(env) == []
