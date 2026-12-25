"""khctl upgrade and rollback (plan 112, 3.11) against a fake docker."""

from __future__ import annotations

import os
import shutil
import tarfile
from pathlib import Path

import pytest

from tests.unit.test_khctl import KHCTL, VERSION, Env, run_without_home  # noqa: F401  (env fixture)
from tests.unit.test_khctl import env as env  # noqa: F401

pytestmark = pytest.mark.unit

NEW = "1.3.0"


@pytest.fixture
def installed(env: Env) -> Env:
    env.configured()
    (env.home / "current").symlink_to(f"releases/{VERSION}")
    (env.home / "khctl").write_text("wrapper\n")
    (env.home / "generated").mkdir()
    (env.home / "generated/compose.env").write_text("KH_BACKUP_KEEP='7'\nCOMPOSE_PROFILES=''\n")
    env.extra.update(FAKE_EXPORT_VERSION=NEW, FAKE_KHCTL_SRC=str(KHCTL))
    return env


def snapshot(home: Path) -> tuple[str, list[str], str]:
    return (
        os.readlink(home / "current"),
        sorted(p.name for p in (home / "releases").iterdir()),
        (home / "khctl").read_text(),
    )


def test_downgrade_refused(installed: Env) -> None:
    r = installed.run("upgrade", "1.0.0")
    assert r.returncode == 2
    assert (
        "upgrade: 1.0.0 is older than the installed 1.2.3; downgrades go through khctl rollback" in r.stderr
    )
    assert installed.calls() == ["compose version --short", "info --format {{.SecurityOptions}}"]


def test_not_a_version_refused(installed: Env) -> None:
    r = installed.run("upgrade", "latest")
    assert r.returncode == 2
    assert "khctl: latest is not a version" in r.stderr


def test_same_version_is_noop(installed: Env) -> None:
    r = installed.run("upgrade", VERSION)
    assert r.returncode == 0
    assert f"upgrade: {VERSION} is already installed" in r.stdout
    assert not any(c.startswith("pull") for c in installed.calls())
    assert not (installed.home / ".khctl.lock").exists()


def test_failed_export_aborts_with_its_own_message(installed: Env) -> None:
    before = snapshot(installed.home)
    r = installed.run("upgrade", NEW, FAKE_FAIL_MATCH="distribution export")
    assert r.returncode == 1
    assert "upgrade: exporting the release from" in r.stderr
    assert "PostgreSQL major" not in r.stderr
    assert snapshot(installed.home) == before
    assert not list((installed.home / "releases").glob(".new-*"))
    assert not (installed.home / ".khctl.lock").exists()


def test_invalid_config_aborts_before_change(installed: Env) -> None:
    before = snapshot(installed.home)
    r = installed.run("upgrade", NEW, FAKE_RENDER_EXIT="2")
    assert r.returncode == 2
    assert snapshot(installed.home) == before
    assert not (installed.home / "releases" / f".new-{NEW}").exists()
    assert not (installed.home / "generated.check").exists()
    assert not (installed.home / ".khctl.lock").exists()
    assert not any("pg_dump" in c for c in installed.calls())
    assert not (installed.home / ".previous").exists()


def test_postgres_major_change_refused(installed: Env) -> None:
    before = snapshot(installed.home)
    r = installed.run("upgrade", NEW, FAKE_PG_MAJOR="17")
    assert r.returncode == 2
    assert (
        "upgrade: PostgreSQL major changes from 16 to 17; this upgrade needs a dump and restore"
        " (see the release notes)" in r.stderr
    )
    assert snapshot(installed.home) == before
    assert not any("pg_dump" in c for c in installed.calls())


FP = "0123456789ab" + "c" * 52


def test_upgrade_hints_a_converter_change(installed: Env) -> None:
    hint = "khctl: the converter changes from none to 0123456789ab; run"
    r = installed.run("upgrade", NEW, FAKE_CONVERTER_FINGERPRINT=FP)
    assert r.returncode == 0, r.stderr
    assert hint in r.stdout
    assert 'run "kh reprocess" as docs/guides/runbook.md says' in r.stdout


def test_upgrade_hint_with_a_null_installed_fingerprint(installed: Env) -> None:
    (installed.home / "releases" / VERSION / "VERSIONS.json").write_text(
        '{\n "converter_fingerprint": null,\n "postgres_major": 16,\n "product": "x"\n}\n'
    )
    r = installed.run("upgrade", NEW, FAKE_CONVERTER_FINGERPRINT=FP)
    assert r.returncode == 0, r.stderr
    assert "khctl: the converter changes from none to 0123456789ab; run" in r.stdout


def test_upgrade_without_a_converter_change_prints_no_hint(installed: Env) -> None:
    (installed.home / "releases" / VERSION / "VERSIONS.json").write_text(
        f'{{\n "converter_fingerprint": "{FP}",\n "postgres_major": 16,\n "product": "x"\n}}\n'
    )
    r = installed.run("upgrade", NEW, FAKE_CONVERTER_FINGERPRINT=FP)
    assert r.returncode == 0, r.stderr
    assert "the converter changes" not in r.stdout
    assert (
        "the converter changes" not in installed.run("upgrade", "1.4.0", FAKE_EXPORT_VERSION="1.4.0").stdout
    )


def test_pre_upgrade_backup_before_switch(installed: Env) -> None:
    r = installed.run("upgrade", NEW)
    assert r.returncode == 0, r.stderr
    calls = installed.calls()
    pull = calls.index(f"current-at-pull releases/{VERSION}")  # the image pull of the upgrade
    dump = calls.index(f"current-at-dump releases/{VERSION}")
    compose_pull = calls.index(f"current-at-compose-pull releases/{NEW}")  # setup of the new release
    assert pull < dump < compose_pull


def test_current_switched_and_setup_run(installed: Env) -> None:
    r = installed.run("upgrade", NEW)
    assert r.returncode == 0, r.stderr
    assert os.readlink(installed.home / "current") == f"releases/{NEW}"
    assert (installed.home / "releases" / NEW / "khctl").is_file()
    assert (installed.home / "khctl").read_text().startswith("#!/bin/sh")
    version, archive = (installed.home / ".previous").read_text().splitlines()
    assert version == VERSION
    assert Path(archive).is_file()
    assert archive.endswith("-pre-upgrade.tar.gz")
    assert f"kh-{VERSION}-" in archive
    calls = installed.calls()
    assert any("--profile tools pull" in c for c in calls)
    assert any("distribution bootstrap" in c for c in calls)
    assert not (installed.home / ".khctl.lock").exists()
    assert not (installed.home / "releases" / f".new-{NEW}").exists()


def test_upgrade_of_an_install_without_the_local_secret_succeeds(installed: Env) -> None:
    secrets = installed.home / "secrets"
    secrets.mkdir()
    for name in (  # the secrets of a release before the local instance
        *("pg_superuser_password", "pg_kh_migrator", "pg_kh_app", "pg_kh_indexer", "pg_kh_review"),
        *("garage_rpc_secret", "garage_admin_token", "kh_s3_access_key", "kh_s3_secret_key"),
        *("kh_cursor_key", "kh_session_key", "kh_panel_session_key", "kh_metrics_token", "kh_convert_token"),
    ):
        (secrets / name).write_text("old\n")
    r = installed.run("upgrade", NEW, FAKE_DOCKER_VOLUMES="knowledge-hub_pgdata knowledge-hub_garage-meta")
    assert r.returncode == 0, r.stderr
    assert (secrets / "kh_local_session_key").read_text() == "secret-token\n"
    assert (secrets / "kh_cursor_key").read_text() == "old\n"
    assert os.readlink(installed.home / "current") == f"releases/{NEW}"


def test_rollback_requires_yes(installed: Env) -> None:
    r = installed.run("rollback")
    assert r.returncode == 2
    assert "repeat with --yes" in r.stderr


def test_rollback_without_previous(installed: Env) -> None:
    r = installed.run("rollback", "--yes")
    assert r.returncode == 2
    assert "khctl: nothing to roll back" in r.stderr
    assert not (installed.home / ".khctl.lock").exists()


def test_rollback_restores_archive(installed: Env) -> None:
    assert installed.run("upgrade", NEW).returncode == 0
    archive = (installed.home / ".previous").read_text().splitlines()[1]
    installed.log.write_text("")
    r = installed.run("rollback", "--yes")
    assert r.returncode == 0, r.stderr
    assert os.readlink(installed.home / "current") == f"releases/{VERSION}"
    calls = installed.calls()
    assert any("pg_restore" in c for c in calls)
    assert any("distribution restore-objects" in c for c in calls)
    assert (installed.home / "backups/kh.yaml.before-restore").is_file()
    assert Path(archive).is_file()
    assert not (installed.home / ".previous").exists()
    assert (installed.home / ".previous.used").is_file()
    assert installed.run("rollback", "--yes").returncode == 2
    assert not (installed.home / ".khctl.lock").exists()


def test_upgrade_and_rollback_find_a_home_that_is_not_opt(installed: Env) -> None:
    assert run_without_home(installed, "upgrade", NEW).returncode == 0
    assert os.readlink(installed.home / "current") == f"releases/{NEW}"
    assert (installed.home / ".previous").is_file()
    r = run_without_home(installed, "rollback", "--yes", script=installed.home / "current/khctl")
    assert r.returncode == 0, r.stderr
    assert os.readlink(installed.home / "current") == f"releases/{VERSION}"
    assert (installed.home / ".previous.used").is_file()


def test_rollback_swaps_in_the_reference_file_when_the_previous_release_rejects_it(installed: Env) -> None:
    assert installed.run("upgrade", NEW).returncode == 0
    (installed.home / "deployment.yaml").write_text("new: key\n")
    r = installed.run("rollback", "--yes", FAKE_RENDER_FAIL_IMAGE=f"ghcr.io/tkcs-lab/knowledge-hub:{VERSION}")
    assert r.returncode == 0, r.stderr
    assert "deployment.yaml.before-rollback" in r.stdout
    assert (installed.home / "deployment.yaml").read_text() == "x: 1\n"
    assert (installed.home / "deployment.yaml.before-rollback").read_text() == "new: key\n"
    assert os.readlink(installed.home / "current") == f"releases/{VERSION}"


def test_rollback_puts_the_current_file_back_when_the_second_render_fails(installed: Env) -> None:
    assert installed.run("upgrade", NEW).returncode == 0
    (installed.home / "deployment.yaml").write_text("new: key\n")
    image = f"ghcr.io/tkcs-lab/knowledge-hub:{VERSION}"
    r = installed.run("rollback", "--yes", FAKE_RENDER_FAIL_IMAGE=image, FAKE_RENDER_RESTORED_EXIT="1")
    assert r.returncode == 1, r.stderr
    assert "not a configuration error" in r.stderr
    assert "rejects the pre-upgrade" not in r.stderr
    assert (installed.home / "deployment.yaml").read_text() == "new: key\n"
    assert not (installed.home / "deployment.yaml.before-rollback").exists()
    assert os.readlink(installed.home / "current") != f"releases/{VERSION}"


def test_rollback_says_the_pre_upgrade_file_is_rejected_on_exit_2(installed: Env) -> None:
    assert installed.run("upgrade", NEW).returncode == 0
    (installed.home / "deployment.yaml").write_text("new: key\n")
    image = f"ghcr.io/tkcs-lab/knowledge-hub:{VERSION}"
    r = installed.run("rollback", "--yes", FAKE_RENDER_FAIL_IMAGE=image, FAKE_RENDER_RESTORED_EXIT="2")
    assert r.returncode == 2
    assert "rejects the pre-upgrade deployment.yaml too" in r.stderr
    assert (installed.home / "deployment.yaml").read_text() == "new: key\n"
    assert not (installed.home / "deployment.yaml.before-rollback").exists()


def test_rollback_keeps_an_accepted_file(installed: Env) -> None:
    assert installed.run("upgrade", NEW).returncode == 0
    (installed.home / "deployment.yaml").write_text("new: key\n")
    assert installed.run("rollback", "--yes").returncode == 0
    assert (installed.home / "deployment.yaml").read_text() == "new: key\n"
    assert not (installed.home / "deployment.yaml.before-rollback").exists()


def test_external_upgrade_checks_the_embedding_before_the_switch(installed: Env) -> None:
    r = installed.run("upgrade", NEW, FAKE_FAIL_MATCH="kh-embed-check")
    assert r.returncode == 1
    assert "upgrade: the external embedding service is not ready" in r.stderr
    assert os.readlink(installed.home / "current") == f"releases/{VERSION}"
    assert not (installed.home / ".previous").exists()
    assert not any("pg_dump" in c for c in installed.calls())


def test_upgrade_of_an_install_with_volumes_creates_the_gate_token(installed: Env) -> None:
    secrets = installed.home / "secrets"
    secrets.mkdir()
    for line in ("pg_superuser_password", "pg_kh_migrator", "pg_kh_app", "pg_kh_indexer", "pg_kh_review"):
        (secrets / line).write_text("x\n")
    for name in (
        *("garage_rpc_secret", "garage_admin_token", "kh_s3_access_key", "kh_s3_secret_key"),
        *("kh_cursor_key", "kh_session_key", "kh_panel_session_key", "kh_metrics_token", "kh_convert_token"),
    ):
        (secrets / name).write_text("x\n")
    assert not (secrets / "kh_vlm_gate_token").exists()
    r = installed.run("upgrade", NEW, FAKE_DOCKER_VOLUMES="knowledge-hub_pgdata knowledge-hub_garage-meta")
    assert r.returncode == 0, r.stderr
    assert "is missing but volume" not in r.stderr
    assert (secrets / "kh_vlm_gate_token").read_text() == "secret-token\n"
    assert (secrets / "kh_vlm_api_key").read_text() == ""


def test_khctl_stays_short() -> None:
    assert len(KHCTL.read_text().splitlines()) <= 670


def test_rollback_keeps_the_file_when_the_render_fails_for_another_reason(installed: Env) -> None:
    assert installed.run("upgrade", NEW).returncode == 0
    (installed.home / "deployment.yaml").write_text("new: key\n")
    r = installed.run("rollback", "--yes", FAKE_RENDER_EXIT="1")
    assert r.returncode == 1
    assert "not a configuration error" in r.stderr
    assert "invalid" in r.stderr  # the render error stays visible
    assert (installed.home / "deployment.yaml").read_text() == "new: key\n"
    assert not (installed.home / "deployment.yaml.before-rollback").exists()
    assert os.readlink(installed.home / "current") != f"releases/{VERSION}"


# --- external networks (plan 131, 3.3) ---

NETS = {"FAKE_HUB_NETWORKS": "kh-mon", "FAKE_NETWORKS": "kh-mon:true"}
BOTH = "compose.networks.yaml --env-file"
NO_CHANGE = (" stop ", " down", "pg_dump", "pg_restore", "distribution restore")


def test_upgrade_with_an_unusable_network_changes_nothing(installed: Env) -> None:
    before = snapshot(installed.home)
    r = installed.run("upgrade", NEW, FAKE_HUB_NETWORKS="kh-mon", FAKE_NETWORKS="kh-mon:false")
    assert r.returncode == 2
    assert "khctl: external network kh-mon is not internal" in r.stderr
    assert snapshot(installed.home) == before
    assert not (installed.home / ".previous").exists()
    assert not any(o in c for c in installed.calls() for o in NO_CHANGE)
    assert not any("network rm" in c for c in installed.calls())
    assert not (installed.home / "generated.check").exists()


def test_upgrade_and_rollback_between_releases_that_know_the_networks_carry_both_files(
    installed: Env,
) -> None:
    assert installed.run("upgrade", NEW, **NETS).returncode == 0
    after_upgrade = [c for c in installed.calls() if c.startswith("compose --project-directory")]
    assert any("--profile tools pull" in c for c in after_upgrade)
    assert all(BOTH in c for c in after_upgrade[-5:])
    installed.log.write_text("")
    r = installed.run("rollback", "--yes", **NETS)
    assert r.returncode == 0, r.stderr
    assert os.readlink(installed.home / "current") == f"releases/{VERSION}"
    calls = [c for c in installed.calls() if c.startswith("compose --project-directory")]
    assert any("pg_restore" in c for c in calls)
    assert all(BOTH in c for c in calls[-5:])
    assert "has no hub.networks" not in r.stderr + r.stdout


def test_rollback_with_an_unusable_network_stops_before_current_moves(installed: Env) -> None:
    assert installed.run("upgrade", NEW, **NETS).returncode == 0
    installed.log.write_text("")
    r = installed.run("rollback", "--yes", FAKE_HUB_NETWORKS="kh-mon", FAKE_NETWORKS="")
    assert r.returncode == 2
    assert "khctl: external network kh-mon does not exist" in r.stderr
    assert os.readlink(installed.home / "current") == f"releases/{NEW}"
    assert (installed.home / ".previous").is_file()
    assert not any(o in c for c in installed.calls() for o in NO_CHANGE)
    assert not (installed.home / "generated.check").exists()
    assert not (installed.home / ".khctl.lock").exists()


def test_rollback_puts_the_current_file_back_when_the_restored_one_fails_the_preflight(
    installed: Env,
) -> None:
    assert installed.run("upgrade", NEW).returncode == 0
    (installed.home / "deployment.yaml").write_text("new: key\n")
    r = installed.run(
        "rollback",
        "--yes",
        FAKE_RENDER_FAIL_IMAGE=f"ghcr.io/tkcs-lab/knowledge-hub:{VERSION}",
        FAKE_HUB_NETWORKS="kh-mon",
        FAKE_NETWORKS="",
    )
    assert r.returncode == 2
    assert "khctl: external network kh-mon does not exist" in r.stderr
    assert (installed.home / "deployment.yaml").read_text() == "new: key\n"
    assert not (installed.home / "deployment.yaml.before-rollback").exists()
    assert os.readlink(installed.home / "current") == f"releases/{NEW}"


def test_rollback_to_a_release_that_refuses_the_key_says_the_hub_is_detached(installed: Env) -> None:
    assert installed.run("upgrade", NEW, **NETS).returncode == 0
    assert (installed.home / "generated/networks.txt").is_file()
    (installed.home / "deployment.yaml").write_text("new: key\n")
    r = installed.run("rollback", "--yes", FAKE_RENDER_FAIL_IMAGE=f"ghcr.io/tkcs-lab/knowledge-hub:{VERSION}")
    assert r.returncode == 0, r.stderr
    assert (
        f"khctl: release {VERSION} has no hub.networks; the hub is no longer attached to external networks"
        in r.stdout
    )
    assert (installed.home / "deployment.yaml").read_text() == "x: 1\n"
    assert not (installed.home / "generated/networks.txt").exists()


# --- the bridge from 0.11.0 and 0.12.0 (issue 136) ---

AFFECTED = ["0.11.0", "0.12.0"]
FIXED = "0.12.1"
REPO = "ghcr.io/tkcs-lab/knowledge-hub"


def install_release(installed: Env, version: str, image: str | None = None) -> Env:
    """Make ``installed`` an install of ``version`` and point ``installed.release`` at the khctl of FIXED."""
    old = installed.home / "releases" / version
    installed.release.rename(old)
    (installed.home / "current").unlink()
    (installed.home / "current").symlink_to(f"releases/{version}")
    (old / "VERSIONS.json").write_text(
        f'{{\n "hub_image": "{image or f"{REPO}:{version}"}",\n'
        f' "postgres_major": 16,\n "product": "{version}"\n}}\n'
    )
    local = "" if version == "0.11.0" else "  knowledge-hub-local:\n    image: x\n"
    (old / "compose.yaml").write_text(f"services:\n  knowledge-hub:\n    image: x\n{local}")
    new = installed.home / "releases" / FIXED
    new.mkdir()
    shutil.copy(KHCTL, new / "khctl")
    installed.release = new
    installed.extra["FAKE_EXPORT_VERSION"] = FIXED
    return installed


@pytest.fixture(params=AFFECTED)
def affected(installed: Env, request: pytest.FixtureRequest) -> tuple[Env, str]:
    return install_release(installed, request.param), request.param


@pytest.mark.parametrize("override", ["", "localhost/kh:ci"])
def test_target_khctl_upgrades_an_affected_release(affected: tuple[Env, str], override: str) -> None:
    env, cur = affected
    versions_file = (env.home / "releases" / cur / "VERSIONS.json").read_text()
    r = env.run("upgrade", FIXED, **({"KHCTL_IMAGE": override} if override else {}))
    assert r.returncode == 0, r.stderr
    target = override or f"{REPO}:{FIXED}"
    assert f"upgrade: the pre-upgrade backup of {cur} is written by {target}" in r.stdout
    calls = env.calls()
    renders = [c for c in calls if "distribution render" in c]
    assert f" {REPO}:{cur} distribution render" in renders[1]
    assert "--image" not in renders[1]
    [stop] = [c for c in calls if " stop knowledge-hub " in c]
    assert ("knowledge-hub-local" in stop) == (cur == "0.12.0")
    [call] = [c for c in calls if "distribution backup --dir" in c]
    stamp = call.split("--dir /work/")[1].split()[0]
    assert call.endswith(f"--source-versions /work/{stamp}/source-versions.json")
    version, archive = (env.home / ".previous").read_text().splitlines()
    assert version == cur
    assert Path(archive).name.startswith(f"kh-{cur}-")
    assert archive.endswith("-pre-upgrade.tar.gz")
    with tarfile.open(archive) as tar:
        member = tar.extractfile("./source-versions.json")
        assert member is not None
        assert member.read().decode() == versions_file
    assert os.readlink(env.home / "current") == f"releases/{FIXED}"


def _logged(env: Env, name: str) -> list[str]:
    return [c.removeprefix(name).strip() for c in env.calls() if c.startswith(name)]


def test_only_the_backup_step_runs_in_the_target_image(affected: tuple[Env, str]) -> None:
    env, _ = affected
    assert env.run("upgrade", FIXED).returncode == 0
    assert _logged(env, "kh-image-at-backup") == [f"{REPO}:{FIXED}"]
    assert _logged(env, "kh-image-at-dump") == [""]


def test_a_normal_upgrade_backs_up_with_the_installed_image(installed: Env) -> None:
    assert installed.run("upgrade", NEW).returncode == 0
    assert _logged(installed, "kh-image-at-backup") == [""]
    assert _logged(installed, "kh-image-at-dump") == [""]
    assert not any("--source-versions" in c for c in installed.calls())


def test_failed_bridge_backup_keeps_the_installed_release(affected: tuple[Env, str]) -> None:
    env, cur = affected
    r = env.run("upgrade", FIXED, FAKE_FAIL_MATCH="distribution backup", FAKE_LOG_RESTART="1")
    assert r.returncode == 1
    assert os.readlink(env.home / "current") == f"releases/{cur}"
    assert not (env.home / ".previous").exists()
    compose_calls = [c for c in env.calls() if c.startswith("compose ")]
    assert compose_calls[-1].endswith("up -d --no-recreate knowledge-hub knowledge-hub-jobs")
    assert _logged(env, "kh-image-at-restart") == [""]
    assert not list((env.home / "backups").glob(".partial-*"))
    assert not list((env.home / "backups").glob(".work-*"))
    assert not (env.home / ".khctl.lock").exists()


@pytest.mark.parametrize(
    ("version", "image", "message"),
    [
        ("0.10.1", None, "the khctl of {new} upgrades only 0.11.0 and 0.12.0, and only to {new}"),
        ("0.11.0", "localhost/kh:other", "does not describe the published release 0.11.0"),
    ],
)
def test_target_khctl_refuses_other_installations(
    installed: Env, version: str, image: str | None, message: str
) -> None:
    env = install_release(installed, version, image)
    r = env.run("upgrade", FIXED)
    assert r.returncode == 2, r.stderr
    assert message.format(new=FIXED) in r.stderr
    assert not any(c.startswith("pull") for c in env.calls())
    assert os.readlink(env.home / "current") == f"releases/{version}"


def test_rollback_after_the_bridge(affected: tuple[Env, str]) -> None:
    env, cur = affected
    assert env.run("upgrade", FIXED).returncode == 0
    env.log.write_text("")
    r = env.run("rollback", "--yes")
    assert r.returncode == 0, r.stderr
    assert os.readlink(env.home / "current") == f"releases/{cur}"
    assert any("pg_restore" in c for c in env.calls())


@pytest.mark.parametrize("version", ["0.10.1", "0.11.0"])
def test_target_khctl_refuses_a_third_version(installed: Env, version: str) -> None:
    env = install_release(installed, version)
    r = env.run("upgrade", "0.13.0", FAKE_EXPORT_VERSION="0.13.0")
    assert r.returncode == 2, r.stderr
    assert f"upgrade: run {env.home}/khctl upgrade 0.13.0" in r.stderr
    assert not any(c.startswith("pull") or "distribution render" in c for c in env.calls())
    assert os.readlink(env.home / "current") == f"releases/{version}"
