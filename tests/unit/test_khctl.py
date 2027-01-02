"""khctl (plan 112, 3.11) against a fake docker."""

from __future__ import annotations

import os
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

SH = shutil.which("sh")
if SH is None:  # pragma: no cover
    pytest.skip("sh is missing", allow_module_level=True)

ROOT = Path(__file__).resolve().parents[2]
KHCTL = ROOT / "src/knowledge_hub/distribution/bundle/khctl"
FAKE_DOCKER = ROOT / "tests/support/fake_docker.sh"
VERSION = "1.2.3"


class Env:
    def __init__(self, tmp_path: Path):
        self.home = tmp_path / "home"
        self.release = self.home / "releases" / VERSION
        self.release.mkdir(parents=True)
        shutil.copy(KHCTL, self.release / "khctl")
        for name in ("deployment.example.yaml", "kh.example.yaml"):
            (self.release / name).write_text("x: 1\n")
        (self.release / "VERSIONS.json").write_text('{\n "postgres_major": 16,\n "product": "1.2.3"\n}\n')
        (self.release / "compose.yaml").write_text("services:\n  knowledge-hub-local:\n    image: x\n")
        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        shutil.copy(FAKE_DOCKER, self.bin / "docker")
        self.log = tmp_path / "docker.log"
        self.log.write_text("")
        self.extra: dict[str, str] = {}

    def configured(self) -> None:
        (self.home / "config").mkdir(exist_ok=True)
        (self.home / "deployment.yaml").write_text("x: 1\n")
        (self.home / "config/kh.yaml").write_text("x: 1\n")

    def run(
        self, *args: str, uid: str = "0", hooks: bool = True, **env: str
    ) -> subprocess.CompletedProcess[str]:
        full = {
            **({"KHCTL_TEST": "1", "KHCTL_SKIP_OWNER": "1"} if hooks else {}),
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "KHCTL_HOME": str(self.home),
            "KHCTL_UID": uid,
            "KHCTL_CHOWN": "true",
            "FAKE_DOCKER_LOG": str(self.log),
            **self.extra,
            **env,
        }
        return subprocess.run(
            ["env", "-i", *[f"{k}={v}" for k, v in full.items()], SH, str(self.release / "khctl"), *args],
            capture_output=True,
            text=True,
            check=False,
        )

    def calls(self) -> list[str]:
        return self.log.read_text().splitlines()


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path)


def test_syntax() -> None:
    assert subprocess.run([SH, "-n", str(KHCTL)], check=False).returncode == 0


def test_not_root_refused(env: Env) -> None:
    r = env.run("up", uid="1000")
    assert r.returncode == 2
    assert "khctl: run as root (sudo)" in r.stderr


def test_first_run_writes_examples_and_exits_3(env: Env) -> None:
    r = env.run("setup")
    assert r.returncode == 3
    assert "wrote deployment.yaml and config/kh.yaml from the examples" in r.stderr
    assert (env.home / "deployment.yaml").is_file()
    assert (env.home / "config/kh.yaml").is_file()
    assert oct((env.home / "deployment.yaml").stat().st_mode & 0o777) == "0o600"
    assert (env.home / "current").resolve() == env.release.resolve()
    assert not any("gen-secret" in c for c in env.calls())


def test_generated_secrets_are_kept(env: Env) -> None:
    env.configured()
    (env.home / "secrets").mkdir()
    (env.home / "secrets/pg_kh_app").write_text("keepme\n")
    assert env.run("setup").returncode == 0
    first = [c for c in env.calls() if "gen-secret" in c]
    assert len(first) == 17
    assert (env.home / "secrets/kh_local_session_key").read_text() == "secret-token\n"
    assert not (env.home / "secrets/kh_oidc_client_secret").read_text()
    assert (env.home / "secrets/pg_kh_app").read_text() == "keepme\n"
    assert (env.home / "secrets/kh_cursor_key").read_text() == "secret-token\n"
    assert oct((env.home / "secrets/kh_cursor_key").stat().st_mode & 0o777) == "0o400"
    assert env.run("setup").returncode == 0
    assert [c for c in env.calls() if "gen-secret" in c] == first


def test_lost_secret_with_data_refused(env: Env) -> None:
    env.configured()
    r = env.run("setup", FAKE_DOCKER_VOLUMES="knowledge-hub_pgdata")
    assert r.returncode == 2
    assert (
        "khctl: secret pg_superuser_password is missing but volume knowledge-hub_pgdata holds data"
        in r.stderr
    )
    assert not any("gen-secret" in c for c in env.calls())


def test_lost_local_session_key_does_not_block_setup(env: Env) -> None:
    env.configured()
    assert env.run("setup").returncode == 0
    (env.home / "secrets/kh_local_session_key").unlink()
    env.log.write_text("")
    r = env.run("setup", FAKE_DOCKER_VOLUMES="knowledge-hub_pgdata knowledge-hub_garage-meta")
    assert r.returncode == 0, r.stderr
    assert (env.home / "secrets/kh_local_session_key").read_text() == "secret-token\n"
    # a lost session key only signs users out; every other generated secret still blocks
    (env.home / "secrets/kh_cursor_key").unlink()
    r = env.run("setup", FAKE_DOCKER_VOLUMES="knowledge-hub_pgdata")
    assert r.returncode == 2 and "secret kh_cursor_key is missing" in r.stderr


def test_missing_external_secret_named(env: Env) -> None:
    env.configured()
    r = env.run("setup", FAKE_REQUIRED_SECRETS="kh_oidc_client_secret hub.oidc")
    assert r.returncode == 2
    assert "khctl: secrets/kh_oidc_client_secret is missing or empty (needed by hub.oidc)" in r.stderr


def test_setup_removes_the_gate_when_picture_descriptions_are_off(env: Env) -> None:
    env.configured()
    assert env.run("setup").returncode == 0
    assert any("--profile vlm rm -sf kh-vlm-gate" in c for c in env.calls())
    env.log.write_text("")
    assert env.run("setup", FAKE_COMPOSE_PROFILES="vlm").returncode == 0
    assert all("rm -sf kh-vlm-gate" not in c for c in env.calls())


@pytest.mark.parametrize("image", ["", "kh-convert:1"])
def test_removing_the_enhancement_services_needs_no_configured_converter_image(env: Env, image: str) -> None:
    env.configured()
    assert env.run("setup", FAKE_CONVERTER_IMAGE=image).returncode == 0
    calls = env.calls()
    at = next(i for i, c in enumerate(calls) if "--profile enhancement rm -sf kh-convert-enhance" in c)
    placeholder = [c for c in calls if c.startswith("converter-image ")]
    if image:
        assert placeholder == []
    else:
        assert calls[at + 1] == "converter-image kh-converter-not-configured" and len(placeholder) == 1


def test_setup_pull_policy(env: Env) -> None:
    env.configured()
    assert env.run("setup", FAKE_COMPOSE_PROFILES="managed-ollama").returncode == 0
    pulls = [c for c in env.calls() if "--profile tools --profile managed-tools pull" in c]
    assert pulls and all("--policy" not in c for c in pulls)
    env.log.write_text("")
    r = env.run("setup", KHCTL_IMAGE="knowledge-hub:ci", FAKE_COMPOSE_PROFILES="managed-ollama")
    assert r.returncode == 0
    pulls = [c for c in env.calls() if "--profile tools --profile managed-tools pull" in c]
    assert pulls and all("pull --policy missing" in c for c in pulls)
    env.log.write_text("")
    assert env.run("setup", KHCTL_IMAGE="knowledge-hub:ci").returncode == 0
    pulls = [c for c in env.calls() if "--profile tools pull" in c]
    assert pulls and all("pull --policy missing" in c for c in pulls)


def test_setup_pulls_the_converter_image_when_enabled(env: Env) -> None:
    env.configured()
    assert env.run("setup", FAKE_COMPOSE_PROFILES="convert").returncode == 0
    assert any("--profile tools --profile convert pull" in c for c in env.calls())
    env.log.write_text("")
    assert env.run("setup", FAKE_COMPOSE_PROFILES="managed-ollama,convert").returncode == 0
    assert any("--profile tools --profile managed-tools --profile convert pull" in c for c in env.calls())
    env.log.write_text("")
    assert env.run("setup", FAKE_COMPOSE_PROFILES="managed-ollama").returncode == 0
    assert all("--profile convert" not in c for c in env.calls())


def test_setup_order(env: Env) -> None:
    env.configured()
    assert env.run("setup", FAKE_COMPOSE_PROFILES="managed-ollama,directory").returncode == 0
    calls = env.calls()
    wanted = [
        "--profile tools --profile managed-tools pull",
        "stop ollama",
        "--profile managed-tools run --rm ollama-pull",
        "up -d --wait postgres garage ollama",
        "distribution bootstrap",
        "distribution setup --only postgres",
        "knowledge-hub-directory directory sync --once",
        "distribution setup",
        "up -d --wait --remove-orphans",
        # one pipeline (`compose ps | init_run status`): its two processes log in either order
        ("ps --all --format json", "distribution status"),
    ]
    pos = -1
    for step in wanted:
        fragments = step if isinstance(step, tuple) else (step,)
        ends = []
        for fragment in fragments:
            found = [i for i, c in enumerate(calls) if i > pos and fragment in c and c.startswith("compose")]
            assert found, f"{fragment!r} missing after position {pos}: {calls}"
            ends.append(found[0])
        pos = max(ends)
    assert any("distribution render" in c for c in calls[:pos])


def test_setup_external_starts_no_ollama(env: Env) -> None:
    env.configured()
    assert env.run("setup").returncode == 0
    calls = env.calls()
    joined = "\n".join(calls)
    for absent in ("ollama-pull", "stop ollama", "postgres garage ollama"):
        assert absent not in joined
    assert any("--profile managed-ollama rm -sf ollama" in c for c in calls)
    check = [i for i, c in enumerate(calls) if "run --rm -T kh-embed-check distribution embed-check" in c]
    up = [i for i, c in enumerate(calls) if "up -d --wait postgres garage" in c]
    assert check and up and check[0] < up[0]
    assert all("--pull" not in calls[i] for i in check)


def test_setup_external_pull_only_when_configured(env: Env) -> None:
    env.configured()
    assert env.run("setup", FAKE_OLLAMA_PULL="true").returncode == 0
    assert any("kh-embed-check distribution embed-check --pull" in c for c in env.calls())


def test_setup_external_fails_before_anything_starts(env: Env) -> None:
    env.configured()
    r = env.run("setup", FAKE_FAIL_MATCH="kh-embed-check")
    assert r.returncode == 1
    assert "khctl: the external embedding service is not ready; see the line above" in r.stderr
    assert not any(" up " in c for c in env.calls())


def test_status_external_passes_the_check_result(env: Env) -> None:
    env.configured()
    assert env.run("status").returncode == 0
    calls = env.calls()
    assert any("-e KH_EMBED_CHECK_RESULT=" in c and "kh-init distribution status" in c for c in calls)


def test_status_managed_runs_no_embed_check(env: Env) -> None:
    env.configured()
    assert env.run("status", FAKE_COMPOSE_PROFILES="managed-ollama").returncode == 0
    assert not any("kh-embed-check" in c or "KH_EMBED_CHECK_RESULT" in c for c in env.calls())


def test_setup_fails_when_status_fails(env: Env) -> None:
    env.configured()
    r = env.run("setup", FAKE_STATUS_EXIT="1")
    assert r.returncode == 1
    assert "khctl: setup finished but the status is not ok; see the lines above" in r.stderr


def test_lock_refuses_second_run(env: Env) -> None:
    env.configured()
    (env.home / ".khctl.lock").mkdir()
    (env.home / ".khctl.lock/pid").write_text("4242\n")
    r = env.run("up")
    assert r.returncode == 2
    assert "another khctl run holds" in r.stderr
    assert "(pid 4242)" in r.stderr
    assert (env.home / ".khctl.lock").is_dir()
    assert env.run("setup").returncode == 2


def test_lock_released_after_run(env: Env) -> None:
    env.configured()
    assert env.run("up").returncode == 0
    assert not (env.home / ".khctl.lock").exists()


def test_reset_needs_yes(env: Env) -> None:
    env.configured()
    r = env.run("reset")
    assert r.returncode == 2
    assert "khctl: reset deletes every volume; repeat with --yes" in r.stderr
    assert not any("down" in c for c in env.calls())
    assert env.run("reset", "--yes").returncode == 0
    assert any(c.endswith("down -v --remove-orphans") for c in env.calls())


def test_down_never_removes_volumes(env: Env) -> None:
    env.configured()
    assert env.run("down").returncode == 0
    downs = [c for c in env.calls() if " down " in c or c.endswith(" down")]
    assert downs
    assert all(" -v" not in c and "--volumes" not in c for c in downs)
    assert env.run("restart").returncode == 0
    assert all(" -v" not in c for c in env.calls() if " down" in c)


def test_no_secret_on_command_line(env: Env) -> None:
    env.configured()
    assert env.run("setup").returncode == 0
    for line in env.calls():
        assert "secret-password" not in line
        assert "secret-token" not in line
        assert "secret-hex32" not in line


def test_release_image_from_directory(env: Env) -> None:
    env.configured()
    assert env.run("setup").returncode == 0
    gen = [c for c in env.calls() if "gen-secret" in c]
    assert gen[0].startswith(
        f"run --rm --network none ghcr.io/tkcs-lab/knowledge-hub:{VERSION} distribution gen-secret"
    )


def test_khctl_image_replaces_release_image(env: Env) -> None:
    env.configured()
    r = env.run("config", "check", KHCTL_IMAGE="example/hub:ci")
    assert r.returncode == 0
    assert "config: ok" in r.stdout
    assert "khctl: using image example/hub:ci from KHCTL_IMAGE" in r.stderr
    render = [c for c in env.calls() if "distribution render" in c][0]
    assert "example/hub:ci" in render and "--image example/hub:ci" in render
    assert not (env.home / "generated").exists()


def test_version_key_reads_versions_json(tmp_path: Path) -> None:
    text = KHCTL.read_text()
    start = text.index("version_key() {")
    body = text[start : text.index("\n}\n", start) + 3]
    versions = tmp_path / "VERSIONS.json"
    versions.write_text('{\n "embed_dim": 1024,\n "postgres_major": 16,\n "product": "1.2.3"\n}\n')
    for key, want in (("embed_dim", "1024"), ("postgres_major", "16"), ("product", "1.2.3")):
        out = subprocess.run(
            [SH, "-c", f'{body}\nversion_key "$1" "$2"', "sh", str(versions), key],
            capture_output=True,
            text=True,
            check=True,
        )
        assert out.stdout.strip() == want


def _ready(env: Env, profiles: str = "") -> None:
    env.configured()
    generated = env.home / "generated"
    generated.mkdir()
    (generated / "compose.env").write_text(f"KH_BACKUP_KEEP='2'\nCOMPOSE_PROFILES='{profiles}'\n")
    env.extra.update(FAKE_COMPOSE_PROFILES=profiles, FAKE_BACKUP_KEEP="2")
    (env.home / "current").symlink_to(f"releases/{VERSION}")


def test_backup_restarts_writers_after_failure(env: Env) -> None:
    _ready(env, "panel")
    r = env.run("backup", FAKE_PG_DUMP_EXIT="3")
    assert r.returncode != 0
    calls = env.calls()
    stop = next(i for i, c in enumerate(calls) if " stop knowledge-hub " in c)
    restart = "up -d --no-recreate knowledge-hub knowledge-hub-panel "
    start = next(i for i, c in enumerate(calls) if restart in c)
    assert stop < start
    assert not any("distribution backup" in c for c in calls)
    assert not list((env.home / "backups").glob(".work-*"))
    assert not (env.home / ".khctl.lock").exists()


def test_backup_writes_archive_and_restarts_writers(env: Env) -> None:
    _ready(env)
    (env.home / "backups").mkdir()
    r = env.run("backup")
    assert r.returncode == 0, r.stderr
    [archive] = (env.home / "backups").glob("kh-1.2.3-*Z.tar.gz")
    assert oct(archive.stat().st_mode & 0o777) == "0o600"
    with tarfile.open(archive) as tar:
        names = {n.lstrip("./") for n in tar.getnames()}
    assert {"db.dump", "reference/deployment.yaml"} <= names
    assert env.calls()[-1].endswith("up -d --no-recreate knowledge-hub knowledge-hub-jobs")
    assert f"backup: backups/{archive.name}" in r.stdout


def test_restore_needs_yes(env: Env) -> None:
    _ready(env)
    r = env.run("restore", "x.tar.gz")
    assert r.returncode == 2
    assert "khctl: restore replaces every document, record and key; repeat with --yes" in r.stderr
    assert not any("stop" in c for c in env.calls())


def test_restore_order(env: Env, tmp_path: Path) -> None:
    _ready(env)
    work = tmp_path / "w"
    (work / "config").mkdir(parents=True)
    (work / "db.dump").write_text("dump")
    (work / "config/kh.yaml").write_text("restored: 1\n")
    archive = tmp_path / "a.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(work, arcname=".")
    r = env.run("restore", str(archive), "--yes")
    assert r.returncode == 0, r.stderr
    calls = env.calls()
    order = ["distribution verify", " stop ", "up -d --wait postgres garage", "distribution restore-prepare",
             "pg_restore --exit-on-error --single-transaction", "distribution restore-objects",
             "distribution bootstrap"]
    idx = [next(i for i, c in enumerate(calls) if o in c) for o in order]
    assert idx == sorted(idx)
    assert (env.home / "config/kh.yaml").read_text() == "restored: 1\n"
    assert (env.home / "backups/kh.yaml.before-restore").read_text() == "x: 1\n"


def _archive(tmp_path: Path) -> Path:
    work = tmp_path / "w"
    (work / "config").mkdir(parents=True)
    (work / "db.dump").write_text("dump")
    (work / "config/kh.yaml").write_text("restored: 1\n")
    archive = tmp_path / "a.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(work, arcname=".")
    return archive


def test_restore_replaces_symlinked_config(env: Env, tmp_path: Path) -> None:
    _ready(env)
    victim = tmp_path / "victim"
    victim.write_text("keep\n")
    cfg = env.home / "config/kh.yaml"
    cfg.unlink()
    cfg.symlink_to(victim)
    r = env.run("restore", str(_archive(tmp_path)), "--yes")
    assert r.returncode == 0, r.stderr
    assert victim.read_text() == "keep\n"
    assert not cfg.is_symlink()
    assert cfg.read_text() == "restored: 1\n"


def test_restore_replaces_symlinked_before_restore(env: Env, tmp_path: Path) -> None:
    _ready(env)
    victim = tmp_path / "victim"
    victim.write_text("keep\n")
    (env.home / "backups").mkdir()
    link = env.home / "backups/kh.yaml.before-restore"
    link.symlink_to(victim)
    r = env.run("restore", str(_archive(tmp_path)), "--yes")
    assert r.returncode == 0, r.stderr
    assert victim.read_text() == "keep\n"
    assert not link.is_symlink()
    assert link.read_text() == "x: 1\n"


def test_setup_refuses_symlinked_example_target(env: Env, tmp_path: Path) -> None:
    (env.home / "config").mkdir()
    victim = tmp_path / "victim"
    (env.home / "config/kh.yaml").symlink_to(victim)  # dangling
    (env.home / "deployment.yaml").write_text("x: 1\n")
    r = env.run("setup")
    assert r.returncode == 2
    assert "is a symlink" in r.stderr
    assert not victim.exists()


def test_backup_retention_keeps_pre_upgrade(env: Env) -> None:
    _ready(env)
    backups = env.home / "backups"
    backups.mkdir()
    names = [f"kh-1.2.3-2026010{d}T000000Z.tar.gz" for d in range(1, 5)]
    pre = "kh-1.0.0-20250101T000000Z-pre-upgrade.tar.gz"
    for n in [*names, pre]:
        (backups / n).write_text("x")
    assert env.run("backup").returncode == 0
    left = sorted(p.name for p in backups.iterdir())
    assert pre in left
    assert names[0] not in left and names[1] not in left and names[2] not in left
    assert names[3] in left
    assert len([n for n in left if n != pre]) == 2


def test_restore_stages_outside_config(env: Env, tmp_path: Path) -> None:
    _ready(env)
    victim = tmp_path / "victim"
    victim.write_text("keep\n")
    cfg_dir = env.home / "config"
    cfg = cfg_dir / "kh.yaml"
    cfg.unlink()
    cfg.symlink_to(victim)
    (cfg_dir / "kh.yaml.tmp.1").symlink_to(victim)  # a planted predictable name is never used
    seen = tmp_path / "seen"
    real_mv = shutil.which("mv")
    shim = env.bin / "mv"
    shim.write_text(f'#!/bin/sh\nls -A "{cfg_dir}" >>"{seen}"\nexec "{real_mv}" "$@"\n')
    shim.chmod(0o755)
    r = env.run("restore", str(_archive(tmp_path)), "--yes")
    assert r.returncode == 0, r.stderr
    assert victim.read_text() == "keep\n"
    assert cfg.read_text() == "restored: 1\n"
    assert sorted(p.name for p in cfg_dir.iterdir()) == ["kh.yaml", "kh.yaml.tmp.1"]
    assert set(seen.read_text().split()) <= {"kh.yaml", "kh.yaml.tmp.1"}  # while running: no staging file
    assert not list((env.home / "backups").glob(".stage.*"))
    assert oct((env.home / "backups").stat().st_mode & 0o777) == "0o700"


def test_restore_without_regular_config_says_so(env: Env, tmp_path: Path) -> None:
    _ready(env)
    cfg = env.home / "config/kh.yaml"
    cfg.unlink()
    cfg.symlink_to(tmp_path / "elsewhere")
    (tmp_path / "elsewhere").write_text("x\n")
    r = env.run("restore", str(_archive(tmp_path)), "--yes")
    assert r.returncode == 0, r.stderr
    assert "khctl: config/kh.yaml is not a regular file; no before-restore copy kept" in r.stderr
    assert not (env.home / "backups/kh.yaml.before-restore").exists()


def test_restore_refuses_archive_with_symlink(env: Env, tmp_path: Path) -> None:
    _ready(env)
    archive = _archive(tmp_path)
    work = tmp_path / "w"
    (work / "link").symlink_to("/etc/passwd")
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(work, arcname=".")
    r = env.run("restore", str(archive), "--yes")
    assert r.returncode == 1
    assert "holds a member that is not a regular file or directory" in r.stderr
    assert not any("pg_restore" in c or " stop " in c for c in env.calls())


def test_restore_refuses_archive_with_fifo(env: Env, tmp_path: Path) -> None:
    _ready(env)
    archive = _archive(tmp_path)
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(tmp_path / "w", arcname=".")
        info = tarfile.TarInfo("pipe")
        info.type = tarfile.FIFOTYPE
        tar.addfile(info)
    r = env.run("restore", str(archive), "--yes")
    assert r.returncode == 1
    assert "not a regular file or directory" in r.stderr


def test_backup_hands_the_dump_to_the_hub_user(env: Env, tmp_path: Path) -> None:
    _ready(env)
    chown_log = tmp_path / "chown.log"
    chown = tmp_path / "chown.sh"
    chown.write_text(f'#!/bin/sh\necho "$*" >>{chown_log}\n')
    chown.chmod(0o755)
    r = env.run("backup", KHCTL_CHOWN=str(chown))
    assert r.returncode == 0, r.stderr
    lines = chown_log.read_text().splitlines()
    assert any(line.startswith("10001:10001") and line.endswith("/db.dump") for line in lines)


def test_restore_restarts_writers_on_early_failure(env: Env, tmp_path: Path) -> None:
    _ready(env)
    r = env.run("restore", str(_archive(tmp_path)), "--yes", FAKE_FAIL_MATCH="up -d --wait postgres garage")
    assert r.returncode != 0
    assert env.calls()[-1].endswith("up -d --no-recreate knowledge-hub knowledge-hub-jobs")


def test_restore_leaves_writers_stopped_after_the_database_is_touched(env: Env, tmp_path: Path) -> None:
    _ready(env)
    r = env.run("restore", str(_archive(tmp_path)), "--yes", FAKE_FAIL_MATCH="pg_restore")
    assert r.returncode != 0
    assert not any("up -d --no-recreate" in c for c in env.calls())


def _split_mount(env: Env) -> None:
    shim = env.bin / "stat"
    body = 'case "$*" in *"{}/config") echo 999 ;; *) exec /usr/bin/stat "$@" ;; esac'
    shim.write_text("#!/bin/sh\n" + body.format(env.home) + "\n")
    shim.chmod(0o755)


def test_restore_checks_the_filesystem_before_stopping_anything(env: Env, tmp_path: Path) -> None:
    _ready(env)
    _split_mount(env)
    r = env.run("restore", str(_archive(tmp_path)), "--yes")
    assert r.returncode == 1
    assert "different filesystems" in r.stderr
    assert not any(" stop " in c or "pg_restore" in c for c in env.calls())


def test_setup_checks_the_filesystem_first(env: Env) -> None:
    _split_mount(env)
    r = env.run("setup")
    assert r.returncode == 1
    assert "different filesystems" in r.stderr
    assert not any("pull" in c or "distribution" in c for c in env.calls())


def test_restore_takes_the_work_directory_back_and_refuses_a_planted_source(env: Env, tmp_path: Path) -> None:
    _ready(env)
    victim = tmp_path / "victim"
    victim.write_text("host secret\n")
    shim = tmp_path / "chown.sh"
    plant = 'rm -f "$3/config/kh.yaml"; ln -s {} "$3/config/kh.yaml"'
    body = 'if [ "$1" = -R ] && [ "$2" = 0:0 ] && [ -d "$3/config" ]; then ' + plant + "; fi"
    shim.write_text("#!/bin/sh\n" + body.format(victim) + "\n")
    shim.chmod(0o755)
    r = env.run("restore", str(_archive(tmp_path)), "--yes", KHCTL_CHOWN=str(shim))
    assert r.returncode == 1
    assert "config/kh.yaml in the archive is not a regular file" in r.stderr
    assert (env.home / "config/kh.yaml").read_text() == "x: 1\n"


@pytest.mark.skipif(os.geteuid() != 0, reason="without the test hooks khctl needs the real root")
def test_skip_owner_is_ignored_without_khctl_test(env: Env) -> None:
    env.configured()
    env.home.chmod(0o777)
    r = env.run("config", "check", hooks=False, KHCTL_SKIP_OWNER="1")
    assert r.returncode == 2
    assert f"khctl: {env.home} must be owned by root and not writable by others" in r.stderr


@pytest.mark.skipif(os.geteuid() != 0, reason="the real chown needs root")
def test_test_hooks_are_ignored_without_khctl_test(env: Env, tmp_path: Path) -> None:
    _ready(env)
    log = tmp_path / "chown.log"
    shim = tmp_path / "chown.sh"
    shim.write_text(f'#!/bin/sh\necho "$*" >>{log}\n')
    shim.chmod(0o755)
    # a `find` that reports nothing lets the real owner check pass under the world-writable temp directory
    (env.bin / "find").write_text("#!/bin/sh\nexit 0\n")
    (env.bin / "find").chmod(0o755)
    r = env.run("backup", hooks=False, KHCTL_CHOWN=str(shim))
    assert r.returncode == 0, r.stderr
    assert not log.exists()


def test_home_must_be_absolute(env: Env) -> None:
    r = env.run("config", "check", KHCTL_HOME="relative/home")
    assert r.returncode == 2
    assert "khctl: KHCTL_HOME must be an absolute path, not relative/home" in r.stderr


@pytest.mark.skipif(os.geteuid() != 0, reason="without the test hooks khctl needs the real root")
def test_owner_walk_follows_the_physical_path_of_a_symlinked_home(env: Env, tmp_path: Path) -> None:
    real = tmp_path / "loose" / "real"
    real.mkdir(parents=True)
    link = tmp_path / "link"
    link.symlink_to(real)
    walked = tmp_path / "walked.log"
    (env.bin / "find").write_text(f'#!/bin/sh\necho "$2" >>{walked}\nexit 0\n')
    (env.bin / "find").chmod(0o755)
    env.run("config", "check", hooks=False, KHCTL_HOME=str(link))
    paths = walked.read_text().splitlines()
    assert str(real.resolve().parent) in paths and str(link) not in paths


def test_created_home_ignores_a_permissive_umask(env: Env, tmp_path: Path) -> None:
    home = tmp_path / "new" / "home"
    full = {
        "KHCTL_TEST": "1",
        "KHCTL_SKIP_OWNER": "1",
        "PATH": f"{env.bin}:/usr/bin:/bin",
        "KHCTL_HOME": str(home),
        "KHCTL_UID": "0",
        "KHCTL_CHOWN": "true",
        "FAKE_DOCKER_LOG": str(env.log),
    }
    subprocess.run(
        ["env", "-i", *[f"{k}={v}" for k, v in full.items()], SH, "-c", 'umask 0; exec "$@"', "sh", SH,
         str(env.release / "khctl"), "down"],
        capture_output=True,
        text=True,
        check=False,
    )  # fmt: skip
    assert home.is_dir()
    for d in (home, home.parent):
        assert d.stat().st_mode & 0o022 == 0, d


def run_without_home(
    env: Env, *args: str, script: Path | None = None, **extra: str
) -> subprocess.CompletedProcess[str]:
    """Runs khctl with test hooks but WITHOUT KHCTL_HOME (Env.run always sets it)."""
    full = {
        "KHCTL_TEST": "1",
        "KHCTL_SKIP_OWNER": "1",
        "PATH": f"{env.bin}:/usr/bin:/bin",
        "KHCTL_UID": "0",
        "KHCTL_CHOWN": "true",
        "FAKE_DOCKER_LOG": str(env.log),
        **env.extra,
        **extra,
    }
    target = str(script or env.release / "khctl")
    return subprocess.run(
        ["env", "-i", *[f"{k}={v}" for k, v in full.items()], SH, target, *args],
        capture_output=True,
        text=True,
        check=False,
    )


def test_home_defaults_to_the_directory_that_holds_releases(env: Env) -> None:
    r = run_without_home(env, "config", "check")
    assert r.returncode == 2
    assert f"khctl: {env.home}/deployment.yaml or {env.home}/config/kh.yaml is missing" in r.stderr
    env.configured()
    r = run_without_home(env, "config", "check")
    assert r.returncode == 0, r.stderr
    assert "config: ok" in r.stdout


def test_khctl_home_wins_over_the_default(env: Env, tmp_path: Path) -> None:
    other = tmp_path / "other"
    r = run_without_home(env, "config", "check", KHCTL_HOME=str(other))
    assert r.returncode == 2
    assert f"khctl: {other}/deployment.yaml or" in r.stderr


def test_home_falls_back_to_opt_outside_releases(env: Env, tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    shutil.copy(KHCTL, plain / "khctl")
    r = run_without_home(env, "config", "check", script=plain / "khctl")
    assert r.returncode == 2
    assert "khctl: /opt/knowledge-hub/deployment.yaml or" in r.stderr


def test_setup_refuses_a_second_install(env: Env) -> None:
    r = env.run("setup", FAKE_PS_WORKDIRS="/srv/other/current")
    assert r.returncode == 2
    assert "another install of project knowledge-hub runs from /srv/other/current;" in r.stderr
    assert "one install per host" in r.stderr
    assert not (env.home / "deployment.yaml").exists()
    own = f"{env.home}\n{env.home}/current\n"
    assert env.run("setup", FAKE_PS_WORKDIRS=own).returncode == 3


def test_home_must_be_root_owned_and_not_writable_by_others(env: Env, tmp_path: Path) -> None:
    env.configured()
    env.home.chmod(0o777)
    # the REAL check: the hooks stay on for the root check, only the owner check is not skipped
    r = env.run("config", "check", KHCTL_SKIP_OWNER="")
    assert r.returncode == 2
    assert f"khctl: {env.home} must be owned by root and not writable by others" in r.stderr


@pytest.mark.skipif(os.geteuid() != 0, reason="a root-owned install needs root to create")
def test_root_owned_home_passes_and_a_writable_parent_is_refused(env: Env, tmp_path: Path) -> None:
    env.configured()
    for d in (tmp_path, env.home, env.home / "config"):
        os.chown(d, 0, 0)
    for d in (env.home, env.home / "config"):
        d.chmod(0o755)
    # tmp_path and its parents may be writable by others in a sandbox: make the chain strict first
    chain = [tmp_path, *tmp_path.parents]
    if any(d.stat().st_uid != 0 or d.stat().st_mode & 0o022 for d in chain):
        pytest.skip("a parent of the temporary directory is not root-owned or is writable by others")
    r = env.run("config", "check", KHCTL_SKIP_OWNER="")
    assert r.returncode == 0, r.stderr
    tmp_path.chmod(0o777)
    try:
        r = env.run("config", "check", KHCTL_SKIP_OWNER="")
        assert r.returncode == 2
        assert f"khctl: {env.home} must be owned by root and not writable by others" in r.stderr
    finally:
        tmp_path.chmod(0o755)


@pytest.mark.skipif(os.geteuid() != 0, reason="a non-root owner needs root to set")
def test_home_owned_by_another_user_is_refused(env: Env) -> None:
    env.configured()
    os.chown(env.home, 1000, 1000)
    r = env.run("config", "check", KHCTL_SKIP_OWNER="")
    assert r.returncode == 2
    assert f"khctl: {env.home} must be owned by root and not writable by others" in r.stderr


@pytest.mark.skipif(os.geteuid() == 0, reason="as root every directory the test creates is root-owned")
def test_user_owned_install_directory_and_parent_are_refused_without_root(env: Env) -> None:
    env.configured()
    env.home.chmod(0o755)  # strict mode, but owned by the user that runs the test, not by root
    for home in (env.home, env.home / "config"):
        r = env.run("config", "check", KHCTL_SKIP_OWNER="", KHCTL_HOME=str(home))
        assert r.returncode == 2
        assert f"khctl: {home} must be owned by root and not writable by others" in r.stderr


def test_one_install_check_matches_the_path_literally(env: Env, tmp_path: Path) -> None:
    # the "." in the home path must not match the other install's "home" directory
    r = env.run("setup", KHCTL_HOME=str(tmp_path / "h.me"), FAKE_PS_WORKDIRS=str(env.home))
    assert r.returncode == 2
    assert f"another install of project knowledge-hub runs from {env.home};" in r.stderr


def test_local_service_starts_only_when_enabled(env: Env) -> None:
    # scenario: Local service starts only when enabled. The profile comes from the rendered compose.env.
    for profiles, local in (("local", True), ("panel", False)):
        env.log.write_text("")
        env.configured()
        assert env.run("setup", FAKE_COMPOSE_PROFILES=profiles).returncode == 0
        assert (env.home / "generated/local.env").is_file()
        assert (env.home / "secrets/kh_local_session_key").is_file()  # generated either way
        assert any("up -d --wait --remove-orphans" in c for c in env.calls())
        env.log.write_text("")
        assert env.run("backup", FAKE_COMPOSE_PROFILES=profiles).returncode == 0
        stops = [c for c in env.calls() if " stop knowledge-hub " in c]
        restarts = [c for c in env.calls() if "up -d --no-recreate knowledge-hub " in c]
        assert stops and restarts
        assert all("knowledge-hub-local" in c for c in stops)  # stop names every service, running or not
        assert all(("knowledge-hub-local" in c) is local for c in restarts), profiles


@pytest.mark.parametrize("command", ["setup", "up", "restart", "down"])
def test_a_disabled_local_service_is_removed_where_it_runs(env: Env, command: str) -> None:
    # local.enabled: false turns the profile off, and neither --remove-orphans nor down stops its service
    _ready(env, "panel")
    assert env.run(command, FAKE_COMPOSE_PROFILES="panel").returncode == 0
    assert any("--profile local rm -sf knowledge-hub-local" in c for c in env.calls()), command


@pytest.mark.parametrize("command", ["setup", "up", "restart", "down"])
def test_an_enabled_local_service_is_not_removed(env: Env, command: str) -> None:
    _ready(env, "panel,local")
    assert env.run(command, FAKE_COMPOSE_PROFILES="panel,local").returncode == 0
    assert all("rm -sf knowledge-hub-local" not in c for c in env.calls()), command


def test_setup_passes_declassify_through(env: Env) -> None:
    env.configured()
    assert env.run("setup", "--declassify", "hr", "--declassify", "board").returncode == 0
    steps = [c for c in env.calls() if "distribution setup" in c]
    assert len(steps) == 2
    assert all(c.endswith("--declassify hr --declassify board") for c in steps), steps
    env.log.write_text("")
    assert env.run("setup").returncode == 0
    assert all("--declassify" not in c for c in env.calls())


def test_setup_refuses_a_bad_declassify_argument(env: Env) -> None:
    env.configured()
    for args in (("--declassify",), ("--declassify", "a b"), ("--declassify", "x;y"), ("--bogus",)):
        r = env.run("setup", *args)
        assert r.returncode == 2, args
        assert ("usage: khctl setup" in r.stderr or "not a group name" in r.stderr)
    assert not any("gen-secret" in c for c in env.calls())


# --- external networks (plan 131, 3.3) ---

NETS = {"FAKE_HUB_NETWORKS": "kh-mon"}
NOT_STOPPING = (" stop ", " down", " pull", " up ", " rm ")


def _networks_ready(env: Env, tmp_path: Path) -> list[str]:
    """An installed home whose generated/ already carries the networks files; returns the restore args."""
    _ready(env, "panel")
    (env.home / "generated/compose.networks.yaml").write_text("services: {}\n")
    (env.home / "generated/networks.txt").write_text("kh-mon\n")
    return [str(_archive(tmp_path)), "--yes"]


@pytest.mark.parametrize("command", ["setup", "up", "restart", "backup", "restore"])
@pytest.mark.parametrize(
    ("known", "message"),
    [
        (
            "",
            "khctl: external network kh-mon does not exist; "
            "create it with: docker network create --internal kh-mon",
        ),
        (
            "kh-mon:false",
            "khctl: external network kh-mon is not internal; "
            "hub.networks needs a network created with --internal",
        ),
        (
            "kh-mon:true:knowledge-hub",
            "khctl: network kh-mon belongs to the knowledge-hub project; use a network you own",
        ),
    ],
)
def test_unusable_network_fails_before_anything_stops(
    env: Env, tmp_path: Path, command: str, known: str, message: str
) -> None:
    args = _networks_ready(env, tmp_path) if command == "restore" else []
    if command != "restore":
        _ready(env, "panel")
    r = env.run(command, *args, FAKE_NETWORKS=known, **NETS)
    assert r.returncode == 2, r.stderr
    assert message in r.stderr
    calls = env.calls()
    assert any(c.startswith("network inspect") and c.endswith(" kh-mon") for c in calls)
    assert not any(o in c for c in calls if c.startswith("compose") for o in NOT_STOPPING)
    assert not any("network rm" in c for c in calls)
    assert not (env.home / ".khctl.lock").exists()
    assert not (env.home / "generated.check").exists()


@pytest.mark.parametrize(
    ("known", "report", "message"),
    [
        ("kh-mon:false:x|true|y", "", "is not internal"),
        ("kh-mon:true", "other-net", "is not internal"),
        ("kh-mon:true:knowledge-hub", "", "belongs to the knowledge-hub project"),
    ],
)
def test_network_checks_are_tied_to_the_asked_name(env: Env, known: str, report: str, message: str) -> None:
    _ready(env, "panel")
    r = env.run("up", FAKE_NETWORKS=known, FAKE_NETWORK_REPORT_NAME=report, **NETS)
    assert r.returncode == 2, r.stderr
    assert message in r.stderr


@pytest.mark.parametrize("command", ["up", "restart", "backup"])
def test_usable_network_passes_and_compose_carries_both_files(env: Env, tmp_path: Path, command: str) -> None:
    _ready(env, "panel")
    r = env.run(command, FAKE_NETWORKS="kh-mon:true", **NETS)
    assert r.returncode == 0, r.stderr
    both = f"-f {env.home}/current/compose.yaml -f {env.home}/generated/compose.networks.yaml --env-file"
    # restart's down still uses the old generated/, which here has no networks file
    compose = [c for c in env.calls() if c.startswith("compose --project-directory") and " down " not in c]
    assert compose
    assert all(both in c for c in compose)


def test_restart_downs_with_the_old_files_then_ups_with_the_new(env: Env) -> None:
    _ready(env)
    (env.home / "generated/compose.networks.yaml").write_text("services: {}\n")
    r = env.run("restart", FAKE_NETWORKS="kh-mon:true", **NETS)
    assert r.returncode == 0, r.stderr
    calls = env.calls()
    inspect = next(i for i, c in enumerate(calls) if c.startswith("network inspect"))
    down = next(i for i, c in enumerate(calls) if c.endswith(" down --remove-orphans"))
    up = next(i for i, c in enumerate(calls) if c.endswith(" up -d --wait --remove-orphans"))
    assert inspect < down < up
    assert "compose.networks.yaml" in calls[down]


def test_without_networks_the_compose_argv_is_unchanged(env: Env) -> None:
    _ready(env)
    assert env.run("up").returncode == 0
    compose = [c for c in env.calls() if c.startswith("compose --project-directory")]
    assert compose
    expected = (
        f"compose --project-directory {env.home} -f {env.home}/current/compose.yaml"
        f" --env-file {env.home}/generated/compose.env"
    )
    assert all(c.startswith(expected) for c in compose)
    assert not any("compose.networks.yaml" in c or c.startswith("network") for c in env.calls())


def test_down_and_reset_skip_the_preflight_and_never_remove_a_network(env: Env) -> None:
    _ready(env)
    (env.home / "generated/compose.networks.yaml").write_text("services: {}\n")
    (env.home / "generated/networks.txt").write_text("kh-mon\n")
    assert env.run("down").returncode == 0
    assert env.run("reset", "--yes").returncode == 0
    calls = env.calls()
    assert not any(c.startswith("network") for c in calls)
    assert all("compose.networks.yaml" in c for c in calls if " down" in c)


@pytest.mark.parametrize("command", ["restart", "backup"])
def test_local_service_comes_back_with_the_networks_file(env: Env, command: str) -> None:
    # the local instance (plan 128) runs under the same compose files as the hub with external networks
    _ready(env, "panel,local")
    r = env.run(command, FAKE_NETWORKS="kh-mon:true", **NETS)
    assert r.returncode == 0, r.stderr
    calls = env.calls()
    both = f"-f {env.home}/current/compose.yaml -f {env.home}/generated/compose.networks.yaml --env-file"
    if command == "backup":
        back = [c for c in calls if "up -d --no-recreate knowledge-hub " in c]
        assert back and all("knowledge-hub-local" in c and both in c for c in back)
    else:
        assert any(c.endswith(" up -d --wait --remove-orphans") and both in c for c in calls)
    assert any(c.startswith("network inspect") and c.endswith(" kh-mon") for c in calls)


# --- the enhancement route (plan 163, 3.10) ---------------------------------------------------------------

WRAPPER = """#!/bin/sh
# the fake docker, and what the hub and the gate would print for the two calls of the enhancement check
real="$(dirname "$0")/docker-real"
"$real" "$@" || exit $?
case " $* " in
  *" exec -T knowledge-hub kh enhancement check --state "*) printf '%s\\n' "${FAKE_ENH_STATE:-}" ;;
  *" exec -T kh-docvlm-gate python -m knowledge_hub.docvlm_gate.check_upstream "*)
    printf '%s\\n' "${FAKE_UPSTREAM_CODE:-}" ;;
esac
"""


def _enhancement(
    env: Env, router: str = "none", upstream: str | None = None, profiles: str = "enhancement"
) -> None:
    _ready(env, profiles)
    shutil.move(env.bin / "docker", env.bin / "docker-real")
    (env.bin / "docker").write_text(WRAPPER)
    (env.bin / "docker").chmod(0o755)
    shown = "null" if upstream is None else f'"{upstream}"'
    (env.home / "generated/enhancement-route.json").write_text(
        f'{{\n  "endpoint": "https://model.internal:8443/v1/chat/completions",\n  "router": "{router}",\n'
        f'  "upstream": {shown}\n}}\n'
    )


def _state_flag(env: Env) -> list[str]:
    return [c for c in env.calls() if "kh-init distribution status" in c]


def test_status_without_the_enhancement_profile_asks_nobody_and_says_off(env: Env) -> None:
    _enhancement(env, profiles="managed-ollama")
    assert env.run("status").returncode == 0
    (call,) = _state_flag(env)
    assert "-e KH_ENHANCEMENT_STATE=off" in call
    assert not any("kh enhancement" in c for c in env.calls())


@pytest.mark.parametrize(
    ("answer", "expected"),
    [("enhancement: ready", "ready"), ("enhancement: probe needed", "probe needed"),
     ("enhancement: waiting", "waiting"), ("enhancement: off", "off"),
     ("", "waiting"), ("ready", "waiting")],  # another text reaches `status`, which calls it unknown
)
def test_status_passes_the_state_that_the_hub_reports(env: Env, answer: str, expected: str) -> None:
    _enhancement(env, profiles="managed-ollama,enhancement")
    assert env.run("status", FAKE_ENH_STATE=answer).returncode == 0
    assert any("exec -T knowledge-hub kh enhancement check --state" in c for c in env.calls())
    (call,) = _state_flag(env)
    assert f"-e KH_ENHANCEMENT_STATE={expected} " in call


def test_status_passes_the_state_with_an_external_embedding_check_too(env: Env) -> None:
    _enhancement(env)
    assert env.run("status", FAKE_ENH_STATE="enhancement: ready").returncode == 0
    (call,) = _state_flag(env)
    assert "-e KH_EMBED_CHECK_RESULT=" in call and "-e KH_ENHANCEMENT_STATE=ready " in call


def test_enhancement_check_runs_the_hub_command_and_no_gate_check_without_a_router(env: Env) -> None:
    _enhancement(env)
    r = env.run("enhancement", "check", "--by", "boss@example.org")
    assert r.returncode == 0, r.stderr
    calls = [c for c in env.calls() if "exec" in c]
    assert len(calls) == 1
    assert calls[0].endswith("exec -T knowledge-hub kh enhancement check --by boss@example.org")
    assert "check_upstream" not in " ".join(env.calls()) and "--upstream-code" not in calls[0]


def test_enhancement_check_with_a_router_checks_the_second_hop_first_in_the_gate(env: Env) -> None:
    upstream = "https://model.internal:8443/v1/chat/completions"
    _enhancement(env, router="bifrost", upstream=upstream)
    r = env.run("enhancement", "check", "--by", "boss@example.org", FAKE_UPSTREAM_CODE="tls_unverified")
    assert r.returncode == 0, r.stderr
    calls = [c for c in env.calls() if "exec" in c]
    assert len(calls) == 2
    assert calls[0].endswith(
        f"exec -T kh-docvlm-gate python -m knowledge_hub.docvlm_gate.check_upstream --endpoint {upstream}"
        " --ca-file /etc/kh-docvlm/upstream-ca.pem"
    )
    assert calls[1].endswith(
        "exec -T knowledge-hub kh enhancement check --by boss@example.org --upstream-code tls_unverified"
    )


@pytest.mark.parametrize("printed", ["", "Traceback (most recent call last)", "ok; rm -rf /", "UPPER"])
def test_a_second_hop_check_that_printed_no_code_is_a_failed_check(env: Env, printed: str) -> None:
    _enhancement(env, router="bifrost", upstream="https://model.internal:8443/v1/chat/completions")
    assert env.run("enhancement", "check", "--by", "a@b.c", FAKE_UPSTREAM_CODE=printed).returncode == 0
    assert env.calls()[-1].endswith("--upstream-code check_failed")


def test_enhancement_check_returns_the_exit_status_of_the_hub_command(env: Env) -> None:
    _enhancement(env)
    r = env.run("enhancement", "check", "--by", "a@b.c", FAKE_FAIL_MATCH="kh enhancement check")
    assert r.returncode == 1


def test_enhancement_check_needs_the_profile_and_a_known_subcommand(env: Env) -> None:
    _enhancement(env, profiles="managed-ollama")
    r = env.run("enhancement", "check", "--by", "a@b.c")
    assert r.returncode == 2 and "needs converter.enhancement" in r.stderr
    assert not any("exec" in c for c in env.calls())
    _enhancement_on = env.home / "generated/compose.env"
    _enhancement_on.write_text("COMPOSE_PROFILES='enhancement'\n")
    r = env.run("enhancement", "wipe")
    assert r.returncode == 2 and "usage: khctl enhancement check" in r.stderr
    assert env.run("enhancement").returncode == 2


def test_enhancement_check_with_a_router_without_a_second_hop_sends_no_code(env: Env) -> None:
    # the hub then stores the second hop as not checked, and the route stays closed
    _enhancement(env, router="bifrost", upstream=None)
    assert env.run("enhancement", "check", "--by", "a@b.c").returncode == 0
    assert not any("check_upstream" in c or "--upstream-code" in c for c in env.calls())
