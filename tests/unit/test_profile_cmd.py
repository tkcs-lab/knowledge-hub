"""kh profile set: the guarantees of the command that the panel runs to save a profile (plan 163, p33b)."""

from __future__ import annotations

import json
import os
from typing import Any

import pytest
import yaml

from knowledge_hub import cli
from knowledge_hub.admin import profile_cmd
from knowledge_hub.processing.contract_v2 import InfoV2, ResolvedV2

pytestmark = pytest.mark.unit

PDF = "application/pdf"
GOOD = json.dumps({"extends": "native-standard", "recognition": {PDF: {"pipeline": "standard",
                                                                        "options": {"images_scale": 2.0}}}})


class Stages:
    def __init__(self) -> None:
        self.problems: list[dict[str, str]] = []
        self.asked: list[str] = []

    async def info(self) -> InfoV2:
        return InfoV2(contract=2, stages=["recognize", "derive"], formats=[PDF], versions={}, models=[],
                      catalog_hash="a" * 64, limits={})

    async def resolve(self, request: dict[str, Any]) -> ResolvedV2:
        self.asked.append(request["profile"])
        if self.problems and request["profile"] == "quality":
            return ResolvedV2(ok=False, errors=self.problems)
        return ResolvedV2(ok=True, effective={}, recognition_input={"p": 1}, derived_input={"t": 1},
                          sends_pages=False)


@pytest.fixture(autouse=True)
def env(monkeypatch):
    for k in [k for k in os.environ if k.startswith("KH_")]:
        monkeypatch.delenv(k)


@pytest.fixture
def stages(monkeypatch) -> Stages:
    s = Stages()
    monkeypatch.setattr(profile_cmd, "make_stage_client", lambda settings: s)
    return s


def config(tmp_path) -> str:
    data = {
        "admins": ["ann@x.org"],
        "people": {"ann": "ann@x.org"},
        "groups": {"eng": {"members": ["ann"], "approvers": ["ann"]}},
        "processing": {"profiles": {"other": {"extends": "native-standard"}}},
    }
    path = tmp_path / "kh.yaml"
    path.write_text("# my file\n" + yaml.safe_dump(data))
    return str(path)


def run(capsys, path, name, text, *extra, by="ann@x.org"):
    code = cli.main(["profile", "set", f"--config={path}", f"--by={by}", *extra, "--", name, text])
    return code, capsys.readouterr().out


def digest(out: str) -> str:
    line = next(x for x in out.splitlines() if x.startswith('{"digest"'))
    return json.loads(line)["digest"]


def test_preview_then_write_only_that_profile(tmp_path, stages, capsys):
    path = config(tmp_path)
    before = open(path).read()
    code, out = run(capsys, path, "quality", GOOD, "--dry-run")
    assert code == 0
    assert open(path).read() == before
    code, out2 = run(capsys, path, "quality", GOOD, f"--confirm={digest(out)}")
    assert code == 0, out2
    got = yaml.safe_load(open(path).read())
    assert got["processing"]["profiles"]["quality"]["extends"] == "native-standard"
    assert got["processing"]["profiles"]["other"] == {"extends": "native-standard"}
    assert {k: v for k, v in got.items() if k != "processing"} == {
        k: v for k, v in yaml.safe_load(before).items() if k != "processing"
    }
    assert open(path).read().startswith("# my file")


def test_a_write_needs_the_digest(tmp_path, stages, capsys):
    path = config(tmp_path)
    before = open(path).read()
    code, out = run(capsys, path, "quality", GOOD)
    assert code == 2
    assert "preview again" in out
    assert open(path).read() == before


def test_a_digest_of_another_text_writes_nothing(tmp_path, stages, capsys):
    path = config(tmp_path)
    before = open(path).read()
    _, out = run(capsys, path, "quality", GOOD, "--dry-run")
    other = json.dumps({"extends": "native-quality"})
    code, _ = run(capsys, path, "quality", other, f"--confirm={digest(out)}")
    assert code == 2
    assert open(path).read() == before


def test_a_file_changed_after_the_preview_writes_nothing(tmp_path, stages, capsys):
    path = config(tmp_path)
    _, out = run(capsys, path, "quality", GOOD, "--dry-run")
    with open(path, "a") as fh:
        fh.write("# edited\n")
    changed = open(path).read()
    code, _ = run(capsys, path, "quality", GOOD, f"--confirm={digest(out)}")
    assert code == 2
    assert open(path).read() == changed


def test_a_problem_of_the_converter_saves_nothing_and_names_the_path(tmp_path, stages, capsys):
    path = config(tmp_path)
    before = open(path).read()
    stages.problems = [{"path": "recognition.application/pdf.options.imges_scale", "code": "unknown_option",
                        "message": "not an option"}]
    code, out = run(capsys, path, "quality", GOOD, "--dry-run")
    assert code == 1
    assert "processing.profiles.quality.recognition.application/pdf.options.imges_scale:" in out
    assert "unknown_option" in out
    assert "digest" not in out
    assert open(path).read() == before


def test_the_digest_is_not_printed_on_problems_so_no_write_can_follow(tmp_path, stages, capsys):
    path = config(tmp_path)
    stages.problems = [{"path": "x", "code": "unknown_option", "message": "m"}]
    code, _ = run(capsys, path, "quality", GOOD, f"--confirm={'0' * 64}")
    assert code == 1


@pytest.mark.parametrize(
    "body",
    [
        {"extends": "native-standard", "policies": {}},
        {"extends": "native-standard", "admins": ["evil@x.org"]},
        {"extends": "native-standard", "converter": {"url": "http://evil.test"}},
        {"recognition": {PDF: {"options": {"url": "http://evil.test"}}}},
        {"recognition": {PDF: {"options": {"headers": {"X": "y"}}}}},
        {"recognition": {PDF: {"options": {"artifacts_path": "/etc"}}}},
        {"recognition": {PDF: {"options": {"command": "sh"}}}},
        {"recognition": {PDF: {"options": {"enable_remote_services": True}}}},
        {"recognition": {PDF: {"options": {"endpoint": "http://evil.test"}}}},
    ],
)
def test_a_profile_cannot_add_an_address_header_path_command_or_switch(tmp_path, stages, capsys, body):
    path = config(tmp_path)
    before = open(path).read()
    code, out = run(capsys, path, "quality", json.dumps(body), "--dry-run")
    assert code == 2
    assert "digest" not in out
    assert open(path).read() == before
    assert stages.asked == []  # refused before the converter was asked


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("Quality", GOOD),
        ("native-standard", GOOD),  # a built-in name
        ("quality", ""),
        ("quality", "x" * (profile_cmd.MAX_TEXT + 1)),
        ("quality", "{\n\"extends\": \"native-standard\"}"),  # a control character
        ("quality", "[1]"),
        ("quality", "{}"),
        ("quality", '{"extends": NaN}'),
        ("quality", "not json"),
    ],
)
def test_the_name_and_the_text_are_checked(tmp_path, stages, capsys, name, text):
    path = config(tmp_path)
    code, _ = run(capsys, path, name, text, "--dry-run")
    assert code == 2


def test_only_an_administrator_may_save(tmp_path, stages, capsys):
    path = config(tmp_path)
    code, out = run(capsys, path, "quality", GOOD, "--dry-run", by="bob@x.org")
    assert code == 2
    assert "not an administrator" in out


def test_a_warning_does_not_refuse(tmp_path, stages, capsys):
    path = config(tmp_path)
    code, _ = run(capsys, path, "quality", GOOD, "--dry-run")
    assert code == 0


def test_the_same_profile_again_changes_nothing(tmp_path, stages, capsys):
    path = config(tmp_path)
    _, out = run(capsys, path, "quality", GOOD, "--dry-run")
    run(capsys, path, "quality", GOOD, f"--confirm={digest(out)}")
    code, out = run(capsys, path, "quality", GOOD, "--dry-run")
    assert (code, out.strip()) == (0, "nothing to change")


def test_no_apply_is_refused(tmp_path, stages, capsys):
    path = config(tmp_path)
    code, _ = run(capsys, path, "quality", GOOD, "--no-apply", "--dry-run")
    assert code == 2
