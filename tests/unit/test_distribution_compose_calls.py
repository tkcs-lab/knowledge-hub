"""Every compose call of khctl and the CI scripts is valid for each render (plan 163, fix-8 IR01).

A named profile whose service has an empty image, or an env file that was not rendered, makes compose refuse
the whole project. So the real renderer writes the install directory and the real ``docker compose config``
checks each call, with the converter and the enhancement off, with the converter on, and with both on.
Skipped only where the docker CLI (with compose) is absent.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from knowledge_hub.config import parse_config
from knowledge_hub.distribution.config import load_deployment
from knowledge_hub.distribution.render import render

from tests.unit.test_distribution_render import ENH_BASE, EXTERNAL, enh_kh

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
BUNDLE = ROOT / "src" / "knowledge_hub" / "distribution" / "bundle"


def _docker_compose() -> bool:
    if not shutil.which("docker"):
        return False
    r = subprocess.run(["docker", "compose", "version"], capture_output=True, text=True)
    return r.returncode == 0


needs_docker = pytest.mark.skipif(not _docker_compose(), reason="the docker CLI with compose is absent")

CONVERTER = "converter: {image: 'kh-convert:1.0.0'}\n"
SCENARIOS = {
    "converter off, enhancement off": ("", None),
    "converter off, external embedding": (EXTERNAL, None),
    "converter on, enhancement off": (CONVERTER, None),
    "converter on, enhancement on": (ENH_BASE.replace("enabled: true\n  enhancement", "image: 'kh-convert:1.0.0'\n  enhancement"), enh_kh()),
}  # fmt: skip


def _install(tmp: Path, deployment: str, kh_cfg) -> Path:
    files = render(load_deployment("version: 1\n" + deployment), kh_cfg or parse_config({}))
    (tmp / "current").mkdir(parents=True)
    (tmp / "current" / "compose.yaml").write_text((BUNDLE / "compose.yaml").read_text())
    (tmp / "generated").mkdir()
    for name, text in files.items():
        (tmp / "generated" / name).write_text(text)
    (tmp / "secrets").mkdir()
    for name in yaml.safe_load((BUNDLE / "compose.yaml").read_text())["secrets"]:
        (tmp / "secrets" / name).write_text("x\n")
    (tmp / "config").mkdir()
    return tmp


def _khctl_compose(text: str) -> str:
    """The body of khctl's compose() shell function: the -f files it adds."""
    return text.split("compose() {", 1)[1].split("\n}\n", 1)[0]


def _calls() -> set[tuple[tuple[str, ...], tuple[str, ...]]]:
    """(profiles, named services) of each ``compose`` call of khctl, with $cp read as --profile convert."""
    services = set(yaml.safe_load((BUNDLE / "compose.yaml").read_text())["services"])
    text = (BUNDLE / "khctl").read_text().replace("$cp", "--profile convert")
    out = set()
    for m in re.finditer(r"(?<![\w-])compose((?: --profile [a-z-]+)*) ([a-z][a-z-]*)([^;&|\n]*)", text):
        profiles = tuple(re.findall(r"--profile ([a-z-]+)", m.group(1)))
        named = tuple(w for w in re.findall(r"[a-z][a-z-]*", m.group(3)) if w in services)
        out.add((profiles, named))
    return out


def test_calls_are_found():
    calls = _calls()
    assert ((), ()) in calls or any(not p for p, _ in calls)
    assert (("vlm",), ("kh-vlm-gate",)) in calls
    assert (("local",), ("knowledge-hub-local",)) in calls
    assert any("managed-tools" in p and "convert" in p for p, _ in calls)
    assert any(n == ("kh-init",) for _, n in calls)
    # the enhancement profile is never named (compose rejects it while off); its services only in `exec`,
    # which khctl guards with profile_on enhancement
    for profiles, _named in calls:
        assert "enhancement" not in profiles


def _config(home: Path, profiles, named, *, override: bool = True) -> subprocess.CompletedProcess:
    cmd = ["docker", "compose", "--env-file", str(home / "generated" / "compose.env")]
    for x in ("networks", "enhancement"):
        f = home / "generated" / f"compose.{x}.yaml"
        if override and f.is_file():
            cmd += ["-f", str(f)]
    cmd += ["--project-directory", str(home), "-f", str(home / "current" / "compose.yaml")]
    for p in profiles:
        cmd += ["--profile", p]
    cmd += ["config", "--quiet", *named]
    return subprocess.run(cmd, capture_output=True, text=True, env={"PATH": "/usr/bin:/bin:/usr/local/bin"})


@needs_docker
@pytest.mark.parametrize("scenario", SCENARIOS)
def test_every_khctl_compose_call_is_valid(scenario, tmp_path):
    deployment, kh_cfg = SCENARIOS[scenario]
    home = _install(tmp_path, deployment, kh_cfg)
    on = re.search(r"COMPOSE_PROFILES='([^']*)'", (home / "generated" / "compose.env").read_text()).group(1).split(",")
    failures = []
    for profiles, named in sorted(_calls()):
        # khctl adds --profile convert only when that profile is on; never call a profile the render left off
        if "convert" in profiles and "convert" not in on:
            continue
        if "enhancement" not in on and set(named) & {"kh-convert-enhance", "kh-docvlm-gate"}:
            continue  # cmd_enhancement and run_status reach them only under profile_on enhancement
        r = _config(home, profiles, named)
        if r.returncode:
            failures.append((profiles, named, r.stderr.strip()[:300]))
    plain = _config(home, (), ())
    assert plain.returncode == 0, plain.stderr
    assert not failures, failures


@needs_docker
def test_the_check_can_fail(tmp_path):
    """Naming the enhancement profile while the converter image is empty is refused: the check sees it."""
    home = _install(tmp_path, "", None)
    bad = _config(home, ("enhancement",), ())
    assert bad.returncode != 0
    assert "neither an image nor a build context" in bad.stderr or "enhancement" in bad.stderr


def test_scripts_add_the_render_overrides_they_need():
    """A CI script that calls compose with no -f of the render's overrides does so only for a render without them."""
    for name in ("ci_distribution.sh", "ci_distribution_external.sh", "ci_distribution_upgrade.sh",
                 "ci_distribution_upgrade_0131.sh", "ci_distribution_upgrade_local.sh"):  # fmt: skip
        text = (ROOT / "scripts" / name).read_text()
        assert "enhancement" not in text.replace("no enhancement", ""), name
